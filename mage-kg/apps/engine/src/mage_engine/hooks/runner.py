"""Core `mage hook` dispatch, rules, receipts wiring, and fail-open error logging."""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TextIO, cast

from mage_infra.mcp.names import MODEL_TOOL_NAMES

from mage_engine.hooks.adapters import (
    HookEvent,
    HookHost,
    HookInput,
    HookOutcome,
    parse_hook_input,
    serialize_hook_outcome,
)
from mage_engine.hooks.receipts import (
    SessionReceipt,
    read_receipt,
    receipt_file_path,
    update_receipt,
)
from mage_engine.hooks.state import (
    ActiveDraftSummary,
    DraftResolution,
    HookProfile,
    PartRealization,
    RepoHookState,
    current_git_branch,
    effective_draft_status,
    find_repo_root,
    is_acp_session,
    is_code_target,
    is_directory_modeled,
    is_directory_with_code,
    is_mage_internal_path,
    load_repo_state,
    match_draft_workspace_path,
    matches_scope_targets,
    matching_parts,
    normalize_repo_path,
    resolve_active_draft,
    resolve_data_dir,
    resolve_profile,
)
from mage_engine.runtime.discovery import read_discovery

_MODEL_TOOL_SET: frozenset[str] = frozenset(MODEL_TOOL_NAMES)
_DRAFT_TOOL_SET: frozenset[str] = frozenset(
    {
        "draft_open",
        "draft_check",
        "draft_diff",
        "draft_approve",
        "draft_reconcile",
    }
)
_QUERY_NAV_TOOLS: frozenset[str] = frozenset(
    {
        "views",
        "view",
        "search",
        "findings",
        "inspect_model",
        "inspect_code",
        "touches",
        "trace",
        "model",
    }
)
_EDIT_TOOLS: frozenset[str] = frozenset(
    {
        "Edit",
        "Write",
        "MultiEdit",
        "edit_file",
        "write_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
    }
)
_READ_TOOLS: frozenset[str] = frozenset(
    {
        "Read",
        "Grep",
        "Glob",
        "view_file",
        "read_file",
        "grep_search",
        "find_by_name",
        "list_dir",
        "view_file_outline",
        "view_code_item",
    }
)
_PATH_INPUT_KEYS: tuple[str, ...] = (
    "file_path",
    "path",
    "Path",
    "AbsolutePath",
    "TargetFile",
    "File",
    "target_file",
    "SearchPath",
    "SearchDirectory",
    "DirectoryPath",
    "file",
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: requests carry the engine bearer token."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


_STOP_CONFORMANCE_TIMEOUT_S = 0.5
_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
_MAX_STOP_FINDINGS = 10


@dataclass(frozen=True)
class _StopFinding:
    code: str
    part: str | None
    path: str
    message: str
    affected_requirements: tuple[str, ...] = ()
    affected_cases: tuple[str, ...] = ()
    affected_specs: tuple[str, ...] = ()


@dataclass(frozen=True)
class _StopConformanceResult:
    summary_status: str
    drifted_parts: tuple[str, ...] = ()
    findings: tuple[_StopFinding, ...] = ()
    skipped_reason: str | None = None


def run_hook_stdio(
    event: HookEvent,
    host: HookHost,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Read stdin JSON, execute the hook fail-open, write host JSON to stdout, and return 0."""
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    env = os.environ if environ is None else environ
    data_dir: Path | None = None
    try:
        data_dir = resolve_data_dir(env)
        raw_stdin = in_stream.read()
        outcome = run_hook(event, host, raw_stdin, env=env)
        payload = serialize_hook_outcome(event, host, outcome)
    except Exception as exc:
        if data_dir is not None:
            _log_hook_exception(data_dir, event=event, host=host, exc=exc)
        payload = {}
    out_stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    out_stream.flush()
    return 0


def run_hook(
    event: HookEvent,
    host: HookHost,
    raw_stdin: str,
    *,
    env: Mapping[str, str] | None = None,
) -> HookOutcome:
    """Execute one hook event safely (ACP bypass, profile check, fail-open with log)."""
    environ = os.environ if env is None else env
    data_dir: Path | None = None
    try:
        data_dir = resolve_data_dir(environ)
        parsed = parse_hook_input(event, host, raw_stdin)
        if parsed.malformed:
            return HookOutcome(decision="allow")
        if is_acp_session(parsed.cwd, data_dir, environ):
            return HookOutcome(decision="allow")
        profile = resolve_profile(environ)
        if profile == "off":
            return HookOutcome(decision="allow")
        return _dispatch(parsed, profile=profile, data_dir=data_dir, environ=environ)
    except Exception as exc:
        if data_dir is not None:
            _log_hook_exception(data_dir, event=event, host=host, exc=exc)
        return HookOutcome(decision="allow")


def _dispatch(
    hook_input: HookInput,
    *,
    profile: HookProfile,
    data_dir: Path,
    environ: Mapping[str, str],
) -> HookOutcome:
    repo_root = find_repo_root(hook_input.cwd, data_dir)

    if hook_input.event == "pre-edit":
        return _handle_pre_edit(
            hook_input,
            profile=profile,
            data_dir=data_dir,
            repo_root=repo_root,
            environ=environ,
        )

    if repo_root is None:
        return HookOutcome(decision="allow")

    state = load_repo_state(
        repo_root,
        on_draft_error=lambda msg: _log_hook_message(data_dir, msg),
    )
    sessions_dir = data_dir / "sessions"

    if hook_input.event == "session-start":
        return _handle_session_start(
            hook_input,
            state=state,
            sessions_dir=sessions_dir,
            environ=environ,
        )
    if hook_input.event == "pre-read":
        return _handle_pre_read(
            hook_input,
            profile=profile,
            state=state,
            sessions_dir=sessions_dir,
            data_dir=data_dir,
        )
    if hook_input.event == "post-tool":
        return _handle_post_tool(
            hook_input, state=state, sessions_dir=sessions_dir, data_dir=data_dir
        )
    return _handle_stop(
        hook_input,
        profile=profile,
        state=state,
        sessions_dir=sessions_dir,
        data_dir=data_dir,
        environ=environ,
    )


def _handle_session_start(
    hook_input: HookInput,
    *,
    state: RepoHookState,
    sessions_dir: Path,
    environ: Mapping[str, str],
) -> HookOutcome:
    sections: list[str] = []
    if state.meta_version_id is not None:
        sections.append(_session_start_banner(state))

    if state.active_drafts:
        rpath = receipt_file_path(
            sessions_dir, host=hook_input.host, conversation_id=hook_input.conversation_id
        )
        existing = read_receipt(rpath)
        branch_name = current_git_branch(state.repo_root)
        resolution = resolve_active_draft(
            state.active_drafts,
            environ=environ,
            receipt=existing,
            branch_name=branch_name,
        )
        draft_banner = _draft_session_banner(resolution)
        if draft_banner:
            sections.append(draft_banner)

    if not sections:
        return HookOutcome(decision="allow")
    return HookOutcome(decision="allow", context="\n\n".join(sections))


def _handle_pre_read(
    hook_input: HookInput,
    *,
    profile: HookProfile,
    state: RepoHookState,
    sessions_dir: Path,
    data_dir: Path,
) -> HookOutcome:
    if hook_input.tool_name not in _READ_TOOLS:
        return HookOutcome(decision="allow")
    if state.meta_version_id is None or not state.realizations_available:
        return HookOutcome(decision="allow")

    raw_target = _extract_target_path(hook_input.tool_input)
    is_dir_target = False
    if raw_target is None:
        if hook_input.tool_name not in {"Grep", "Glob", "grep_search", "find_by_name", "list_dir"}:
            return HookOutcome(decision="allow")
        rel_path = normalize_repo_path(".", cwd=hook_input.cwd, repo_root=state.repo_root)
        is_dir_target = True
    else:
        rel_path = normalize_repo_path(raw_target, cwd=hook_input.cwd, repo_root=state.repo_root)
        if rel_path is not None:
            resolved = (hook_input.cwd / raw_target).resolve()
            is_dir_target = resolved.is_dir() or rel_path == "."

    if rel_path is None:
        return HookOutcome(decision="allow")

    if is_dir_target:
        if not is_directory_with_code(rel_path, state):
            return HookOutcome(decision="allow")
        parts: tuple[PartRealization, ...] = ()
        has_modeled_target = is_directory_modeled(rel_path, state)
    else:
        parts = _match_parts_logged(rel_path, state, data_dir=data_dir)
        is_code = bool(parts) or (rel_path in state.manifest_code_files)
        if not is_code:
            return HookOutcome(decision="allow")
        has_modeled_target = bool(parts)

    def mutate(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
        if (
            profile == "strict"
            and has_modeled_target
            and not receipt.model_map_consulted
            and not receipt.read_gated_once
        ):
            updated = receipt.with_read_gated_once().with_map_nudged()
            return updated, HookOutcome(
                decision="deny",
                reason=_strict_read_deny_reason(rel_path, parts),
            )

        messages: list[str] = []
        updated = receipt
        if not updated.model_map_consulted and not updated.map_nudged_once:
            messages.append(_map_nudge_message())
            updated = updated.with_map_nudged()
        if (
            parts
            and not _is_inspected(rel_path, parts, updated)
            and rel_path not in updated.nudged_files
        ):
            messages.append(_file_nudge_message(rel_path, parts))
            updated = updated.with_nudged_file(rel_path)
        context = "\n".join(messages) if messages else None
        return updated, HookOutcome(decision="allow", context=context)

    return update_receipt(
        sessions_dir,
        host=hook_input.host,
        conversation_id=hook_input.conversation_id,
        repo_root=state.repo_root,
        mutate=mutate,
    )


def _handle_pre_edit(
    hook_input: HookInput,
    *,
    profile: HookProfile,
    data_dir: Path,
    repo_root: Path | None,
    environ: Mapping[str, str],
) -> HookOutcome:
    if _match_draft_mcp_tool(hook_input.tool_name) == "draft_approve":
        return _handle_draft_approve_ask(
            hook_input,
            data_dir=data_dir,
            repo_root=repo_root,
            environ=environ,
        )

    if hook_input.tool_name not in _EDIT_TOOLS:
        return HookOutcome(decision="allow")

    raw_target = _extract_target_path(hook_input.tool_input)
    abs_target: Path | None = None
    if raw_target is not None:
        raw_path = Path(raw_target)
        abs_target = raw_path if raw_path.is_absolute() else hook_input.cwd / raw_path
        if is_mage_internal_path(abs_target, repo_root=repo_root, data_dir=data_dir):
            rel_display = (
                normalize_repo_path(raw_target, cwd=hook_input.cwd, repo_root=repo_root)
                if repo_root is not None
                else None
            ) or raw_target
            return HookOutcome(decision="deny", reason=_store_guard_reason(rel_display))

    if repo_root is None or raw_target is None or abs_target is None:
        return HookOutcome(decision="allow")

    state = load_repo_state(
        repo_root,
        on_draft_error=lambda msg: _log_hook_message(data_dir, msg),
    )

    ws_match = match_draft_workspace_path(
        abs_target, data_dir=data_dir, active_drafts=state.active_drafts
    )
    if ws_match is not None:
        matched_draft, _rel_ws = ws_match
        if matched_draft.status == "approved":
            return HookOutcome(
                decision="allow",
                context=_approved_workspace_edit_warning(matched_draft),
            )
        return HookOutcome(decision="allow")

    rel_path = normalize_repo_path(raw_target, cwd=hook_input.cwd, repo_root=repo_root)
    if rel_path is None or rel_path == ".":
        return HookOutcome(decision="allow")

    sessions_dir = data_dir / "sessions"
    rpath = receipt_file_path(
        sessions_dir, host=hook_input.host, conversation_id=hook_input.conversation_id
    )
    existing = read_receipt(rpath)
    branch_name = current_git_branch(state.repo_root)
    resolution = resolve_active_draft(
        state.active_drafts,
        environ=environ,
        receipt=existing,
        branch_name=branch_name,
    )

    if resolution.bound is None and resolution.active:
        return _pre_edit_unbound_drafts(
            hook_input,
            rel_path=rel_path,
            profile=profile,
            state=state,
            active_drafts=resolution.active,
            data_dir=data_dir,
        )

    if resolution.bound is not None:
        return _pre_edit_bound_draft(
            rel_path=rel_path,
            profile=profile,
            state=state,
            draft=resolution.bound,
            data_dir=data_dir,
        )

    if rel_path.endswith(".sysml"):
        return HookOutcome(decision="allow", context=_raw_sysml_edit_warning())

    return _brownfield_pre_edit(
        hook_input, rel_path=rel_path, profile=profile, state=state, data_dir=data_dir
    )


def _pre_edit_unbound_drafts(
    hook_input: HookInput,
    *,
    rel_path: str,
    profile: HookProfile,
    state: RepoHookState,
    active_drafts: Sequence[ActiveDraftSummary],
    data_dir: Path,
) -> HookOutcome:
    if rel_path.endswith(".sysml"):
        return HookOutcome(
            decision="allow",
            context=_raw_sysml_edit_warning(active_drafts=active_drafts),
        )
    if is_code_target(rel_path, state, active_drafts):
        blocking = [
            draft
            for draft in active_drafts
            if effective_draft_status(draft, repo_root=state.repo_root, data_dir=data_dir)
            == "drafting"
            and (
                draft.planned_scope.is_empty
                or _matches_draft_scope(rel_path, draft, data_dir=data_dir)
            )
        ]
        if blocking:
            if profile in ("guided", "strict"):
                return HookOutcome(
                    decision="deny",
                    reason=_unbound_drafting_deny_reason(rel_path, blocking),
                )
            return HookOutcome(
                decision="allow",
                context=_unbound_drafting_advisory_warning(rel_path, blocking),
            )
    return _brownfield_pre_edit(
        hook_input, rel_path=rel_path, profile=profile, state=state, data_dir=data_dir
    )


def _pre_edit_bound_draft(
    *,
    rel_path: str,
    profile: HookProfile,
    state: RepoHookState,
    draft: ActiveDraftSummary,
    data_dir: Path,
) -> HookOutcome:
    if rel_path.endswith(".sysml"):
        return HookOutcome(decision="allow", context=_raw_sysml_edit_warning(bound_draft=draft))
    if effective_draft_status(draft, repo_root=state.repo_root, data_dir=data_dir) == "drafting":
        if is_code_target(rel_path, state, (draft,)):
            if profile in ("guided", "strict"):
                return HookOutcome(
                    decision="deny",
                    reason=_bound_drafting_deny_reason(rel_path, draft),
                )
            return HookOutcome(
                decision="allow",
                context=_bound_drafting_advisory_warning(rel_path, draft),
            )
        return HookOutcome(decision="allow")

    if _matches_draft_scope(rel_path, draft, data_dir=data_dir):
        if state.is_stale and state.meta_code_version and state.index_version_label:
            return HookOutcome(
                decision="allow",
                context=_stale_model_warning(state.meta_code_version, state.index_version_label),
            )
        return HookOutcome(decision="allow")

    if is_code_target(rel_path, state, (draft,)):
        if profile == "strict":
            return HookOutcome(
                decision="deny",
                reason=_approved_out_of_scope_deny_reason(rel_path, draft),
            )
        return HookOutcome(
            decision="allow",
            context=_approved_out_of_scope_warning(rel_path, draft),
        )
    return HookOutcome(decision="allow")


def _matches_draft_scope(rel_path: str, draft: ActiveDraftSummary, *, data_dir: Path) -> bool:
    return matches_scope_targets(
        rel_path,
        draft.planned_scope.all_targets,
        on_pattern_error=lambda pat, exc: _log_hook_message(
            data_dir, f"invalid draft scope pattern {pat!r}: {exc}"
        ),
    )


def _non_empty_tool_arg(tool_input: Mapping[str, object], key: str) -> str | None:
    raw = tool_input.get(key)
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def _handle_draft_approve_ask(
    hook_input: HookInput,
    *,
    data_dir: Path,
    repo_root: Path | None,
    environ: Mapping[str, str],
) -> HookOutcome:
    draft_id = _non_empty_tool_arg(hook_input.tool_input, "draft_id")
    title_hint = _non_empty_tool_arg(hook_input.tool_input, "title")

    matched_draft: ActiveDraftSummary | None = None
    if repo_root is not None:
        state = load_repo_state(
            repo_root,
            on_draft_error=lambda msg: _log_hook_message(data_dir, msg),
        )
        if draft_id is not None:
            matched_draft = next(
                (draft for draft in state.active_drafts if draft.draft_id == draft_id),
                None,
            )
        else:
            rpath = receipt_file_path(
                data_dir / "sessions",
                host=hook_input.host,
                conversation_id=hook_input.conversation_id,
            )
            resolution = resolve_active_draft(
                state.active_drafts,
                environ=environ,
                receipt=read_receipt(rpath),
                branch_name=current_git_branch(repo_root),
            )
            matched_draft = resolution.bound

    return HookOutcome(
        decision="ask",
        reason=_draft_approve_ask_reason(
            draft=matched_draft, draft_id=draft_id, title_hint=title_hint
        ),
    )


def _brownfield_pre_edit(
    hook_input: HookInput,
    *,
    rel_path: str,
    profile: HookProfile,
    state: RepoHookState,
    data_dir: Path,
) -> HookOutcome:
    if state.meta_version_id is None:
        return HookOutcome(decision="allow")

    if not state.realizations_available:
        if state.is_stale and state.meta_code_version and state.index_version_label:
            return HookOutcome(
                decision="allow",
                context=_stale_model_warning(state.meta_code_version, state.index_version_label),
            )
        return HookOutcome(decision="allow")

    parts = _match_parts_logged(rel_path, state, data_dir=data_dir)
    if not parts:
        return HookOutcome(decision="allow")

    sessions_dir = data_dir / "sessions"

    def mutate(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
        inspected = _is_inspected(rel_path, parts, receipt)
        if (
            profile in ("guided", "strict")
            and not inspected
            and rel_path not in receipt.denied_once_files
        ):
            return (
                receipt.with_denied_once_file(rel_path),
                HookOutcome(
                    decision="deny",
                    reason=_read_before_write_deny_reason(rel_path, parts),
                ),
            )

        warnings: list[str] = []
        if not inspected:
            warnings.append(_uninspected_advisory_warning(rel_path, parts))
        if state.is_stale and state.meta_code_version and state.index_version_label:
            warnings.append(
                _stale_model_warning(state.meta_code_version, state.index_version_label)
            )
        context = "\n".join(warnings) if warnings else None
        return receipt, HookOutcome(decision="allow", context=context)

    return update_receipt(
        sessions_dir,
        host=hook_input.host,
        conversation_id=hook_input.conversation_id,
        repo_root=state.repo_root,
        mutate=mutate,
    )


def _handle_post_tool(
    hook_input: HookInput,
    *,
    state: RepoHookState,
    sessions_dir: Path,
    data_dir: Path,
) -> HookOutcome:
    if hook_input.tool_error is not None:
        return HookOutcome(decision="allow")

    draft_tool = _match_draft_mcp_tool(hook_input.tool_name)
    if draft_tool is not None:
        draft_id, resp_status = _extract_draft_call_fields(
            hook_input.tool_input, hook_input.tool_response
        )
        if draft_tool == "draft_reconcile":
            abandon = hook_input.tool_input.get("abandon") is True
            should_clear = (
                abandon
                or resp_status in ("reconciled", "abandoned")
                or (resp_status not in ("drafting", "approved"))
            )
            target_id = None if should_clear else draft_id

            def mutate_reconcile(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
                return receipt.with_active_draft_id(target_id), HookOutcome(decision="allow")

            return update_receipt(
                sessions_dir,
                host=hook_input.host,
                conversation_id=hook_input.conversation_id,
                repo_root=state.repo_root,
                mutate=mutate_reconcile,
            )

        if draft_id is not None:

            def mutate_draft(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
                return receipt.with_active_draft_id(draft_id), HookOutcome(decision="allow")

            return update_receipt(
                sessions_dir,
                host=hook_input.host,
                conversation_id=hook_input.conversation_id,
                repo_root=state.repo_root,
                mutate=mutate_draft,
            )
        return HookOutcome(decision="allow")

    mcp_tool = _match_model_mcp_tool(hook_input.tool_name)
    if mcp_tool is not None:
        if mcp_tool not in _QUERY_NAV_TOOLS:
            return HookOutcome(decision="allow")
        files, parts = _extract_mcp_targets(
            mcp_tool, hook_input.tool_input, repo_root=state.repo_root
        )

        def mutate_query(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
            updated = receipt.with_model_map_consulted()
            for file_path in files:
                updated = updated.with_inspected_file(file_path)
            for part_name in parts:
                updated = updated.with_inspected_part(part_name)
            return updated, HookOutcome(decision="allow")

        return update_receipt(
            sessions_dir,
            host=hook_input.host,
            conversation_id=hook_input.conversation_id,
            repo_root=state.repo_root,
            mutate=mutate_query,
        )

    if hook_input.tool_name not in _EDIT_TOOLS:
        return HookOutcome(decision="allow")

    raw_target = _extract_target_path(hook_input.tool_input)
    if raw_target is None:
        return HookOutcome(decision="allow")

    raw_path = Path(raw_target)
    abs_target = raw_path if raw_path.is_absolute() else hook_input.cwd / raw_path

    ws_match = match_draft_workspace_path(
        abs_target, data_dir=data_dir, active_drafts=state.active_drafts
    )
    if ws_match is not None:
        matched_draft, _rel_ws = ws_match
        return HookOutcome(
            decision="allow",
            context=_draft_workspace_post_edit_reminder(matched_draft),
        )

    if is_mage_internal_path(abs_target, repo_root=state.repo_root, data_dir=data_dir):
        return HookOutcome(decision="allow")

    rel_path = normalize_repo_path(raw_target, cwd=hook_input.cwd, repo_root=state.repo_root)
    if rel_path is None or rel_path == ".":
        return HookOutcome(decision="allow")

    parts = (
        _match_parts_logged(rel_path, state, data_dir=data_dir)
        if state.realizations_available
        else ()
    )
    reminder = _post_edit_reminder(rel_path, parts) if parts else None

    def mutate_edit(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
        return receipt.with_edited_file(rel_path), HookOutcome(decision="allow", context=reminder)

    return update_receipt(
        sessions_dir,
        host=hook_input.host,
        conversation_id=hook_input.conversation_id,
        repo_root=state.repo_root,
        mutate=mutate_edit,
    )


def _handle_stop(
    hook_input: HookInput,
    *,
    profile: HookProfile,
    state: RepoHookState,
    sessions_dir: Path,
    data_dir: Path,
    environ: Mapping[str, str],
) -> HookOutcome:
    if hook_input.stop_active:
        return HookOutcome(decision="allow")

    rpath = receipt_file_path(
        sessions_dir, host=hook_input.host, conversation_id=hook_input.conversation_id
    )
    existing = read_receipt(rpath)
    if existing is not None and existing.stop_prompted:
        return HookOutcome(decision="allow")

    branch_name = current_git_branch(state.repo_root) if state.active_drafts else None
    resolution = resolve_active_draft(
        state.active_drafts,
        environ=environ,
        receipt=existing,
        branch_name=branch_name,
    )

    if resolution.bound is not None:
        draft = resolution.bound
        effective_status = effective_draft_status(
            draft, repo_root=state.repo_root, data_dir=data_dir
        )
        if draft.status == "drafting":
            summary = _stop_drafting_summary(draft)

            def mutate_drafting(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
                if receipt.stop_prompted:
                    return receipt, HookOutcome(decision="allow")
                return receipt.with_stop_prompted(), HookOutcome(
                    decision="continue", reason=summary
                )

            return update_receipt(
                sessions_dir,
                host=hook_input.host,
                conversation_id=hook_input.conversation_id,
                repo_root=state.repo_root,
                mutate=mutate_drafting,
            )

        edited_files = existing.edited_files if existing is not None else ()
        conformance: _StopConformanceResult | None = None
        if state.meta_version_id is not None:
            query_paths = edited_files or draft.planned_scope.all_targets
            if query_paths:
                conformance = _query_stop_conformance(
                    data_dir=data_dir,
                    repo_root=state.repo_root,
                    paths=query_paths,
                    timeout_s=_STOP_CONFORMANCE_TIMEOUT_S,
                )

        violated = conformance is not None and conformance.summary_status == "violated"
        invalidated_draft = effective_status != draft.status
        engine_answered = conformance is not None and conformance.skipped_reason is None
        should_prompt = (
            violated
            or bool(edited_files)
            or invalidated_draft
            or (engine_answered and not draft.planned_scope.is_empty)
        )
        if not should_prompt:
            if conformance is not None and conformance.skipped_reason:
                _log_hook_message(data_dir, f"stop conformance: {conformance.skipped_reason}")
                return HookOutcome(decision="allow", context=conformance.skipped_reason)
            return HookOutcome(decision="allow")

        if conformance is not None and conformance.skipped_reason:
            _log_hook_message(data_dir, f"stop conformance: {conformance.skipped_reason}")

        reason = _stop_approved_reason(
            draft,
            state,
            edited_files=edited_files,
            conformance=conformance,
            invalidated_draft=invalidated_draft,
            strict=(profile == "strict"),
            data_dir=data_dir,
        )

        def mutate_approved(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
            if receipt.stop_prompted:
                return receipt, HookOutcome(decision="allow")
            return receipt.with_stop_prompted(), HookOutcome(decision="continue", reason=reason)

        return update_receipt(
            sessions_dir,
            host=hook_input.host,
            conversation_id=hook_input.conversation_id,
            repo_root=state.repo_root,
            mutate=mutate_approved,
        )

    if state.meta_version_id is None or not state.realizations_available:
        return HookOutcome(decision="allow")

    if existing is None or not existing.edited_files:
        return HookOutcome(decision="allow")

    affected: dict[str, PartRealization] = {}
    for edited in existing.edited_files:
        for part in _match_parts_logged(edited, state, data_dir=data_dir):
            affected[part.name] = part
    if not affected:
        return HookOutcome(decision="allow")
    ordered = [affected[name] for name in sorted(affected)]

    conformance = _query_stop_conformance(
        data_dir=data_dir,
        repo_root=state.repo_root,
        paths=existing.edited_files,
        timeout_s=_STOP_CONFORMANCE_TIMEOUT_S,
    )
    if conformance.summary_status != "violated":
        if conformance.skipped_reason:
            _log_hook_message(data_dir, f"stop conformance: {conformance.skipped_reason}")
        return HookOutcome(decision="allow", context=conformance.skipped_reason)

    reason = _stop_conformance_reason(conformance, ordered, state, strict=(profile == "strict"))

    def mutate(receipt: SessionReceipt) -> tuple[SessionReceipt, HookOutcome]:
        if receipt.stop_prompted or not receipt.edited_files:
            return receipt, HookOutcome(decision="allow")
        return (
            receipt.with_stop_prompted(),
            HookOutcome(decision="continue", reason=reason),
        )

    return update_receipt(
        sessions_dir,
        host=hook_input.host,
        conversation_id=hook_input.conversation_id,
        repo_root=state.repo_root,
        mutate=mutate,
    )


def _query_stop_conformance(
    *,
    data_dir: Path,
    repo_root: Path,
    paths: Sequence[str],
    timeout_s: float,
) -> _StopConformanceResult:
    """Query the running engine's conformance endpoint without ever starting a cold daemon."""
    discovery = read_discovery(data_dir / "engine.json")
    if discovery is None:
        return _StopConformanceResult(
            summary_status="incomplete", skipped_reason="skipped (engine not running)"
        )

    deadline = time.monotonic() + timeout_s
    headers = {"Authorization": f"Bearer {discovery.token}"}

    repos_raw, err = _http_json(
        f"{discovery.url}/api/repositories",
        headers=headers,
        deadline=deadline,
    )
    if err is not None:
        return _StopConformanceResult(summary_status="incomplete", skipped_reason=err)
    if not isinstance(repos_raw, list):
        return _StopConformanceResult(
            summary_status="incomplete", skipped_reason="skipped (engine not running)"
        )

    repo_id = _match_repository_id(cast("list[object]", repos_raw), repo_root)
    if repo_id is None:
        return _StopConformanceResult(
            summary_status="incomplete", skipped_reason="skipped (repository not registered)"
        )

    valid_paths = [p for p in paths if _is_valid_relative_posix_path(p)]
    body_obj: dict[str, object] = {"paths": valid_paths} if valid_paths else {}
    payload_bytes = json.dumps(body_obj).encode("utf-8")
    encoded_repo_id = urllib.parse.quote(repo_id, safe="")
    report_raw, err = _http_json(
        f"{discovery.url}/api/repositories/{encoded_repo_id}/conformance",
        headers={**headers, "Content-Type": "application/json"},
        body=payload_bytes,
        method="POST",
        deadline=deadline,
    )
    if err is not None:
        return _StopConformanceResult(summary_status="incomplete", skipped_reason=err)
    if not isinstance(report_raw, dict):
        return _StopConformanceResult(
            summary_status="incomplete", skipped_reason="skipped (conformance unavailable)"
        )
    return _parse_stop_conformance(cast("dict[str, object]", report_raw))


def _http_json(
    url: str,
    *,
    headers: Mapping[str, str],
    deadline: float,
    body: bytes | None = None,
    method: str = "GET",
) -> tuple[object | None, str | None]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, "skipped (engine not running)"
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with _HTTP_OPENER.open(request, timeout=remaining) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return None, "skipped (conformance unavailable)"
    except TimeoutError, urllib.error.URLError, OSError:
        return None, "skipped (engine not running)"
    try:
        return json.loads(raw), None
    except ValueError:
        return None, "skipped (conformance unavailable)"


def _is_valid_relative_posix_path(raw: str) -> bool:
    """Return True if `raw` matches `CheckConformanceIn`'s relative POSIX path rules."""
    if (
        not raw
        or raw != raw.strip()
        or len(raw) > 1024
        or "\x00" in raw
        or "\\" in raw
        or raw.startswith("/")
        or raw.endswith("/")
        or "//" in raw
    ):
        return False
    posix = PurePosixPath(raw)
    return (
        bool(posix.parts)
        and not posix.is_absolute()
        and ".." not in posix.parts
        and "." not in posix.parts
    )


def _match_repository_id(entries: Sequence[object], repo_root: Path) -> str | None:
    resolved_target = _safe_abs(repo_root)
    for item in entries:
        if not isinstance(item, dict):
            continue
        entry = cast("dict[str, object]", item)
        repo_id = entry.get("id")
        raw_path = entry.get("path")
        if (
            isinstance(repo_id, str)
            and repo_id
            and isinstance(raw_path, str)
            and raw_path
            and _safe_abs(Path(raw_path)) == resolved_target
        ):
            return repo_id
    return None


def _safe_abs(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _parse_stop_conformance(data: Mapping[str, object]) -> _StopConformanceResult:
    summary = data.get("summary_status")
    if summary not in ("clean", "violated", "incomplete"):
        return _StopConformanceResult(
            summary_status="incomplete", skipped_reason="skipped (conformance unavailable)"
        )
    drifted_raw = data.get("drifted_parts")
    drifted = (
        tuple(p for p in cast("list[object]", drifted_raw) if isinstance(p, str))
        if isinstance(drifted_raw, list)
        else ()
    )
    findings_raw = data.get("findings")
    findings: list[_StopFinding] = []
    if isinstance(findings_raw, list):
        for item in cast("list[object]", findings_raw):
            if not isinstance(item, dict):
                continue
            fmap = cast("dict[str, object]", item)
            code = fmap.get("code")
            path = fmap.get("path")
            message = fmap.get("message")
            part = fmap.get("part")
            if isinstance(code, str) and isinstance(path, str) and isinstance(message, str):
                findings.append(
                    _StopFinding(
                        code=code,
                        part=part if isinstance(part, str) else None,
                        path=path,
                        message=message,
                        affected_requirements=_tuple_of_strs(fmap.get("affected_requirements")),
                        affected_cases=_tuple_of_strs(fmap.get("affected_cases")),
                        affected_specs=_tuple_of_strs(fmap.get("affected_specs")),
                    )
                )
    return _StopConformanceResult(
        summary_status=str(summary),
        drifted_parts=drifted,
        findings=tuple(findings),
    )


def _tuple_of_strs(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in cast("list[object]", value) if isinstance(item, str))


def _match_model_mcp_tool(tool_name: str) -> str | None:
    if "__" not in tool_name:
        return None
    suffix = tool_name.rsplit("__", 1)[-1]
    return suffix if suffix in _MODEL_TOOL_SET else None


def _match_draft_mcp_tool(tool_name: str) -> str | None:
    if "__" not in tool_name:
        return None
    suffix = tool_name.rsplit("__", 1)[-1]
    return suffix if suffix in _DRAFT_TOOL_SET else None


def _extract_draft_call_fields(
    tool_input: Mapping[str, object], tool_response: object
) -> tuple[str | None, str | None]:
    raw_id = tool_input.get("draft_id")
    draft_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None
    status: str | None = None

    for candidate in _iter_response_dicts(tool_response):
        if draft_id is None:
            resp_id = candidate.get("draft_id")
            if isinstance(resp_id, str) and resp_id.strip():
                draft_id = resp_id.strip()
        if status is None:
            resp_status = candidate.get("status")
            if isinstance(resp_status, str) and resp_status.strip():
                status = resp_status.strip()
    return draft_id, status


def _iter_response_dicts(tool_response: object) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    if tool_response is None:
        return found
    if isinstance(tool_response, str):
        stripped = tool_response.strip()
        if stripped.startswith("{"):
            try:
                loaded: object = json.loads(stripped)
            except json.JSONDecodeError:
                loaded = None
            if isinstance(loaded, dict):
                found.append(cast("dict[str, object]", loaded))
        return found
    if isinstance(tool_response, list):
        for item in cast("list[object]", tool_response):
            found.extend(_iter_response_dicts(item))
        return found
    if isinstance(tool_response, dict):
        resp_map = cast("dict[str, object]", tool_response)
        found.append(resp_map)
        structured = resp_map.get("structuredContent")
        if isinstance(structured, dict):
            found.append(cast("dict[str, object]", structured))
        content = resp_map.get("content")
        if isinstance(content, list):
            for block in cast("list[object]", content):
                if isinstance(block, dict):
                    text = cast("dict[str, object]", block).get("text")
                    if isinstance(text, str):
                        found.extend(_iter_response_dicts(text))
    return found


def _extract_mcp_targets(
    tool_name: str,
    tool_input: Mapping[str, object],
    *,
    repo_root: Path,
) -> tuple[list[str], list[str]]:
    files: list[str] = []
    parts: list[str] = []

    if tool_name == "inspect_code":
        raw = tool_input.get("target")
        if isinstance(raw, str) and raw.strip():
            file_part = raw.strip().split("#", 1)[0]
            _record_file_target(file_part, files=files, repo_root=repo_root)
    elif tool_name == "inspect_model":
        raw = tool_input.get("element")
        if isinstance(raw, str) and raw.strip():
            cleaned = raw.strip().lstrip("~")
            if cleaned.startswith("spec:"):
                cleaned = cleaned.removeprefix("spec:")
            if cleaned:
                parts.append(cleaned)
    elif tool_name == "touches":
        raw_paths = tool_input.get("paths")
        if isinstance(raw_paths, list):
            for entry in cast("list[object]", raw_paths):
                if isinstance(entry, str) and entry.strip():
                    _record_file_target(entry.strip(), files=files, repo_root=repo_root)
        raw_symbols = tool_input.get("symbols")
        if isinstance(raw_symbols, list):
            for entry in cast("list[object]", raw_symbols):
                if isinstance(entry, str) and entry.strip() and "#" in entry:
                    file_part = entry.strip().split("#", 1)[0]
                    _record_file_target(file_part, files=files, repo_root=repo_root)
    elif tool_name == "trace":
        raw = tool_input.get("start")
        if isinstance(raw, str) and raw.strip():
            start = raw.strip()
            if "#" in start:
                file_part = start.split("#", 1)[0]
                _record_file_target(file_part, files=files, repo_root=repo_root)
            elif "::" in start:
                parts.append(start)
            elif "/" in start or "." in start:
                _record_file_target(start, files=files, repo_root=repo_root)
            else:
                parts.append(start)
    elif tool_name == "model":
        raw = tool_input.get("file")
        if isinstance(raw, str) and raw.strip():
            _record_file_target(raw.strip(), files=files, repo_root=repo_root)

    return files, parts


def _record_file_target(raw_file: str, *, files: list[str], repo_root: Path) -> None:
    if not raw_file:
        return
    # MCP file arguments are repository-relative, whereas hook_input.cwd follows Bash cd.
    normalized = normalize_repo_path(raw_file, cwd=repo_root, repo_root=repo_root)
    files.append(normalized if normalized is not None else raw_file)


def _extract_target_path(tool_input: Mapping[str, object]) -> str | None:
    for key in _PATH_INPUT_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _is_inspected(rel_path: str, parts: Sequence[PartRealization], receipt: SessionReceipt) -> bool:
    if rel_path in receipt.inspected_files:
        return True
    if not parts:
        return False
    return all(_part_is_inspected(part.name, receipt.inspected_parts) for part in parts)


def _part_is_inspected(part_name: str, inspected_parts: Sequence[str]) -> bool:
    return any(
        entry == part_name or part_name.endswith(f"::{entry}") or entry.startswith(f"{part_name}::")
        for entry in inspected_parts
    )


def _match_parts_logged(
    rel_path: str, state: RepoHookState, *, data_dir: Path
) -> tuple[PartRealization, ...]:
    return matching_parts(
        rel_path,
        state.parts,
        on_pattern_error=lambda pat, exc: _log_hook_message(
            data_dir, f"invalid realization pattern {pat!r}: {exc}"
        ),
    )


def _log_hook_exception(
    data_dir: Path, *, event: HookEvent, host: HookHost, exc: Exception
) -> None:
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    _log_hook_message(data_dir, f"mage hook {event} --host {host} failed open:\n{tb}")


def _log_hook_message(data_dir: Path, message: str) -> None:
    try:
        logs_dir = data_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with (logs_dir / "hooks.log").open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message.rstrip()}\n")
    except OSError:
        pass


# --- User-facing messages (never emit internal derivation vocabulary) ---


def _session_start_banner(state: RepoHookState) -> str:
    if state.is_index_unavailable:
        standing = "index unavailable"
    elif state.is_stale:
        standing = "stale (code changed since published model)"
    else:
        standing = "up to date"

    lines = [
        f"MAGE model active (version: {state.meta_version_id}, code standing: {standing}).",
    ]
    if state.realizations_available:
        violated_count = sum(len(part.violated_verdicts) for part in state.parts.values())
        lines.append(
            f"Modeled parts: {len(state.parts)}; violated specification verdicts: {violated_count}."
        )
    else:
        lines.append(
            "Modeled parts: unavailable (realizations missing or version mismatch); "
            "violated specification verdicts: unavailable."
        )
    lines.append(
        "Model-Map-First: start with `views`, `search`, or `inspect_model` "
        "before raw file exploration."
    )
    if state.is_stale:
        lines.append(
            "Warning: the published model is older than the indexed code; "
            "run `derive` to refresh if needed."
        )
    elif not state.realizations_available:
        lines.append(
            "Note: part ownership is unavailable for this version; run `derive` to regenerate."
        )
    return "\n".join(lines)


def _map_nudge_message() -> str:
    return "Model-Map-First: consult `views`, `search`, or `inspect_model` before raw file reading."


def _strict_read_deny_reason(rel_path: str, parts: Sequence[PartRealization]) -> str:
    if parts:
        return (
            f"Model-Map-First (strict): `{rel_path}` belongs to {_format_parts_summary(parts)}.\n"
            f'Consult `views`, `search`, `inspect_model`, or `inspect_code(target="{rel_path}")` '
            "before raw file reading."
        )
    return (
        "Model-Map-First (strict): consult `views`, `search`, or `inspect_model` "
        "before raw file reading or searching in modeled code."
    )


def _file_nudge_message(rel_path: str, parts: Sequence[PartRealization]) -> str:
    return (
        f"Modeled file `{rel_path}` belongs to {_format_parts_summary(parts)}.\n"
        f'Call `inspect_code(target="{rel_path}")` to review ties, requirements, '
        "and verdicts before modifying code."
    )


def _store_guard_reason(rel_path: str) -> str:
    return (
        f"Blocked edit to MAGE internal store path `{rel_path}` under `.mage/`. "
        "Use MAGE draft tools (`draft_open`) or `derive` / `model` rather than editing "
        "`.mage/` files by hand."
    )


def _read_before_write_deny_reason(rel_path: str, parts: Sequence[PartRealization]) -> str:
    return (
        f"Modeled file `{rel_path}` ({_format_parts_summary(parts)}) has not been inspected yet.\n"
        f'Run `inspect_code(target="{rel_path}")` or `touches(paths=["{rel_path}"])` first, '
        "then retry your edit."
    )


def _uninspected_advisory_warning(rel_path: str, parts: Sequence[PartRealization]) -> str:
    return (
        f"Advisory: editing modeled file `{rel_path}` ({_format_parts_summary(parts)}) "
        "without prior `inspect_code` or `touches` inspection."
    )


def _stale_model_warning(meta_code_version: str, index_version_label: str) -> str:
    return (
        f"Warning: the published model (code version {meta_code_version}) is stale relative to "
        f"the current index ({index_version_label})."
    )


def _post_edit_reminder(rel_path: str, parts: Sequence[PartRealization]) -> str:
    part_names = ", ".join(part.name for part in parts)
    cases = _unique_cases(parts)
    if cases:
        return f"Edited `{rel_path}` ({part_names}); verify cited cases: {', '.join(cases)}."
    return (
        f"Edited `{rel_path}` ({part_names}); no cited verification cases recorded—"
        "check model impact before finishing."
    )


def _modified_parts_lines(parts: Sequence[PartRealization], state: RepoHookState) -> list[str]:
    lines: list[str] = []
    for part in parts:
        cases = ", ".join(part.verification_cases) if part.verification_cases else "none"
        verdicts = ", ".join(part.violated_verdicts) if part.violated_verdicts else "none"
        lines.append(
            f"- {part.name}: {part.requirements_count} requirements; "
            f"verification cases: {cases}; violated verdicts: {verdicts}"
        )
    if state.is_index_unavailable:
        lines.append("Note: repository index is unavailable, so staleness could not be checked.")
    elif state.is_stale:
        lines.append(
            "Note: published model is stale relative to the indexed code; "
            "consider updating via `derive`."
        )
    return lines


def _stop_conformance_reason(
    conformance: _StopConformanceResult,
    parts: Sequence[PartRealization],
    state: RepoHookState,
    *,
    strict: bool,
) -> str:
    header = (
        "Conformance check blocked stop (violations found):"
        if strict
        else "Conformance check found violations (Model Impact Summary requested):"
    )
    lines = [header]
    if conformance.drifted_parts:
        lines.append(f"Drifted parts: {', '.join(conformance.drifted_parts)}")
    for finding in conformance.findings[:_MAX_STOP_FINDINGS]:
        part_label = f" ({finding.part})" if finding.part else ""
        lines.append(f"- [{finding.code}] {finding.path}{part_label}: {finding.message}")
        impacts: list[str] = []
        if finding.affected_requirements:
            impacts.append(f"requirements: {', '.join(finding.affected_requirements)}")
        if finding.affected_cases:
            impacts.append(f"cases: {', '.join(finding.affected_cases)}")
        if finding.affected_specs:
            impacts.append(f"specs: {', '.join(finding.affected_specs)}")
        if impacts:
            lines.append(f"  affected {'; '.join(impacts)}")
    if len(conformance.findings) > _MAX_STOP_FINDINGS:
        remaining = len(conformance.findings) - _MAX_STOP_FINDINGS
        lines.append(
            f"- ... and {remaining} more findings (run `check_conformance` for full details)."
        )
    lines.append("Modified modeled parts:")
    lines.extend(_modified_parts_lines(parts, state))
    lines.append(
        "Resolve the conformance violations above or explicitly explain them before finishing."
        if strict
        else "Please provide a concise Model Impact Summary addressing these conformance "
        "violations, affected parts, requirements, and verification checks."
    )
    return "\n".join(lines)


def _format_parts_summary(parts: Sequence[PartRealization]) -> str:
    descriptions: list[str] = []
    for part in parts:
        verdicts = (
            f"violated verdicts: {', '.join(part.violated_verdicts)}"
            if part.violated_verdicts
            else "0 violated verdicts"
        )
        descriptions.append(f"{part.name} ({part.requirements_count} requirements, {verdicts})")
    return "; ".join(descriptions)


def _unique_cases(parts: Sequence[PartRealization]) -> list[str]:
    seen: list[str] = []
    for part in parts:
        for case in part.verification_cases:
            if case not in seen:
                seen.append(case)
    return seen


def _draft_session_banner(resolution: DraftResolution) -> str:
    if resolution.bound is not None:
        draft = resolution.bound
        lines = [
            f'Active design draft: `{draft.draft_id}` ("{draft.title}", status: {draft.status}).'
        ]
        if draft.status == "drafting":
            lines.append(
                "Code edits are locked until the draft passes `draft_check` and "
                "human `draft_approve`."
            )
        else:
            targets = draft.planned_scope.all_targets
            scope_text = ", ".join(targets) if targets else "none"
            lines.append(
                f"Approved planned targets: {scope_text}. "
                "Implement within approved scope, then run `draft_reconcile`."
            )
        return "\n".join(lines)

    lines = ["Active design drafts (none bound to this session):"]
    for draft in resolution.active:
        branch_label = draft.branch_name or "none"
        lines.append(
            f'- `{draft.draft_id}` ("{draft.title}", status: {draft.status}, '
            f"branch: {branch_label})"
        )
    lines.append(
        "Bind a draft with `MAGE_DRAFT_ID` or by running `draft_open`, "
        "`draft_check`, or `draft_diff`."
    )
    return "\n".join(lines)


def _draft_approve_ask_reason(
    *,
    draft: ActiveDraftSummary | None,
    draft_id: str | None,
    title_hint: str | None,
) -> str:
    label_id = draft.draft_id if draft is not None else (draft_id or "unknown")
    label_title = draft.title if draft is not None else (title_hint or "untitled draft")
    lines = [f'Human confirmation required to approve design draft `{label_id}` ("{label_title}").']
    if draft is not None:
        lines.append(f"Snapshot tree SHA-256: {draft.tree_sha256}")
        if draft.last_check is None:
            lines.append("Validation status: not checked yet.")
        else:
            lines.append(
                f"Validation status: valid={draft.last_check.valid}, "
                f"problems={draft.last_check.problems_count}, "
                f"tlc_violated={draft.last_check.tlc_violated}, "
                f"tlc_unchecked={draft.last_check.tlc_unchecked}."
            )
        lines.append(_format_scope_line(draft))
    lines.append("Approve only after reviewing `draft_diff` and verification results.")
    return "\n".join(lines)


def _format_scope_line(draft: ActiveDraftSummary) -> str:
    scope = draft.planned_scope
    added = ", ".join(scope.added_targets) or "none"
    modified = ", ".join(scope.modified_targets) or "none"
    removed = ", ".join(scope.removed_targets) or "none"
    return f"Planned scope — add: {added}; adjust: {modified}; remove: {removed}."


def _raw_sysml_edit_warning(
    *,
    bound_draft: ActiveDraftSummary | None = None,
    active_drafts: Sequence[ActiveDraftSummary] = (),
) -> str:
    if bound_draft is not None:
        if bound_draft.status == "approved":
            return (
                f"Note: edit model files inside draft `{bound_draft.draft_id}`'s workspace "
                "rather than raw repository SysML files (note: editing draft files invalidates "
                "`approved_tree_sha` and requires re-running `draft_check` and `draft_approve`)."
            )
        return (
            f"Note: edit model files inside draft `{bound_draft.draft_id}`'s workspace "
            "and run `draft_check` rather than editing raw repository SysML files."
        )
    if active_drafts:
        ids = ", ".join(d.draft_id for d in active_drafts)
        return (
            f"Note: active design drafts exist ({ids}); edit inside a draft workspace "
            "or open a draft with `draft_open` rather than editing raw repository SysML files."
        )
    return (
        "Advisory: consider opening a design draft with `draft_open` before "
        "editing raw SysML files."
    )


def _approved_workspace_edit_warning(draft: ActiveDraftSummary) -> str:
    return (
        f"Warning: editing workspace files for approved draft `{draft.draft_id}` invalidates "
        "`approved_tree_sha`. Re-run `draft_check` and `draft_approve` before `draft_reconcile`."
    )


def _draft_workspace_post_edit_reminder(draft: ActiveDraftSummary) -> str:
    if draft.status == "approved":
        return (
            f"Edited approved draft `{draft.draft_id}` workspace file; `approved_tree_sha` is now "
            "invalidated—re-run `draft_check` and `draft_approve` before `draft_reconcile`."
        )
    return (
        f"Edited draft `{draft.draft_id}` workspace file; run `draft_check` to validate "
        "SysML and TLA+ before approval."
    )


def _bound_drafting_deny_reason(rel_path: str, draft: ActiveDraftSummary) -> str:
    return (
        f"Blocked code edit to `{rel_path}` while design draft `{draft.draft_id}` "
        f'("{draft.title}") is still `drafting`.\n'
        "Finish model changes in the draft workspace, run `draft_check`, and obtain human "
        "confirmation via `draft_approve` before modifying code."
    )


def _bound_drafting_advisory_warning(rel_path: str, draft: ActiveDraftSummary) -> str:
    return (
        f'Advisory: editing `{rel_path}` while design draft `{draft.draft_id}` ("{draft.title}") '
        "is still `drafting`. Run `draft_check` and `draft_approve` before finalizing code."
    )


def _unbound_drafting_deny_reason(rel_path: str, blocking: Sequence[ActiveDraftSummary]) -> str:
    ids = ", ".join(d.draft_id for d in blocking)
    return (
        f"Blocked code edit to `{rel_path}` because unbound active `drafting` draft(s) ({ids}) "
        "cover this target or have no checked scope yet.\n"
        "Bind the intended draft (`MAGE_DRAFT_ID` or draft tools), run `draft_check`, and obtain "
        "approval via `draft_approve` before modifying code."
    )


def _unbound_drafting_advisory_warning(
    rel_path: str, blocking: Sequence[ActiveDraftSummary]
) -> str:
    ids = ", ".join(d.draft_id for d in blocking)
    return (
        f"Advisory: editing `{rel_path}` while unbound active `drafting` draft(s) ({ids}) "
        "have not been approved yet."
    )


def _approved_out_of_scope_deny_reason(rel_path: str, draft: ActiveDraftSummary) -> str:
    return (
        f"Blocked code edit to `{rel_path}` outside approved draft `{draft.draft_id}` scope.\n"
        f"{_format_scope_line(draft)}\n"
        "Amend the draft workspace, re-run `draft_check`, and re-approve with `draft_approve` "
        "before editing out-of-scope code."
    )


def _approved_out_of_scope_warning(rel_path: str, draft: ActiveDraftSummary) -> str:
    return (
        f"Warning: `{rel_path}` is outside approved draft `{draft.draft_id}` scope. "
        f"{_format_scope_line(draft)} Amend and re-approve if intentional."
    )


def _stop_drafting_summary(draft: ActiveDraftSummary) -> str:
    lines = [
        f'Design draft `{draft.draft_id}` ("{draft.title}") is in `drafting` status '
        "(summary for human review):",
        _format_scope_line(draft),
    ]
    if draft.last_check is None:
        lines.append("Validation status: not checked yet (run `draft_check`).")
    else:
        fresh = (
            "current"
            if draft.last_check.tree_sha256 == draft.tree_sha256
            else "stale (draft edited after last check)"
        )
        lines.append(
            f"Validation status ({fresh}): valid={draft.last_check.valid}, "
            f"problems={draft.last_check.problems_count}, "
            f"tlc_violated={draft.last_check.tlc_violated}, "
            f"tlc_unchecked={draft.last_check.tlc_unchecked}."
        )
    lines.append(
        "Review changes with `draft_diff`, validate with `draft_check`, and request human "
        "confirmation via `draft_approve` before coding."
    )
    return "\n".join(lines)


def _stop_approved_reason(
    draft: ActiveDraftSummary,
    state: RepoHookState,
    *,
    edited_files: Sequence[str],
    conformance: _StopConformanceResult | None,
    invalidated_draft: bool,
    strict: bool,
    data_dir: Path,
) -> str:
    header = f'Approved draft `{draft.draft_id}` ("{draft.title}") closure check ' + (
        "blocked stop:" if strict else "summary:"
    )
    lines = [header]
    if invalidated_draft:
        lines.append(
            "Warning: draft workspace was modified after approval (`approved_tree_sha` mismatch); "
            "re-run `draft_check` and `draft_approve` before `draft_reconcile`."
        )

    lines.extend(_closure_lines(draft, state, edited_files=edited_files, data_dir=data_dir))

    if conformance is not None:
        if conformance.skipped_reason:
            lines.append(f"Live conformance: {conformance.skipped_reason}.")
        elif conformance.summary_status == "violated":
            lines.append("Live conformance violations:")
            for finding in conformance.findings[:_MAX_STOP_FINDINGS]:
                part_label = f" ({finding.part})" if finding.part else ""
                lines.append(f"- [{finding.code}] {finding.path}{part_label}: {finding.message}")
        else:
            lines.append(f"Live conformance: {conformance.summary_status}.")

    lines.append(
        "Complete any remaining planned changes and run `draft_reconcile` (or report remaining "
        "planned work if deferred) before finishing."
    )
    return "\n".join(lines)


def _closure_lines(
    draft: ActiveDraftSummary,
    state: RepoHookState,
    *,
    edited_files: Sequence[str],
    data_dir: Path,
) -> list[str]:
    scope = draft.planned_scope
    lines: list[str] = []

    def _fmt_entries(entries: Sequence[str], kind: str) -> str:
        if not entries:
            return "none"
        rendered: list[str] = []
        for target in entries:
            is_glob = any(ch in target for ch in "*?[")
            touched = any(
                matches_scope_targets(
                    edited,
                    (target,),
                    on_pattern_error=lambda pat, exc: _log_hook_message(
                        data_dir, f"invalid draft scope pattern {pat!r}: {exc}"
                    ),
                )
                for edited in edited_files
            )
            exists_on_disk = (not is_glob) and (state.repo_root / target).exists()
            if kind == "add":
                marker = "present/edited" if (touched or exists_on_disk) else "pending"
            elif kind == "remove":
                marker = (
                    "removed"
                    if (not is_glob and not exists_on_disk)
                    else ("edited" if touched else "still on disk")
                )
            else:
                marker = "edited" if touched else "untouched"
            rendered.append(f"{target} ({marker})")
        return ", ".join(rendered)

    lines.append(f"- Add targets: {_fmt_entries(scope.added_targets, 'add')}")
    lines.append(f"- Adjust targets: {_fmt_entries(scope.modified_targets, 'adjust')}")
    lines.append(f"- Remove targets: {_fmt_entries(scope.removed_targets, 'remove')}")
    if edited_files:
        out_of_scope = [
            f for f in edited_files if not _matches_draft_scope(f, draft, data_dir=data_dir)
        ]
        if out_of_scope:
            lines.append(f"- Edits outside planned scope: {', '.join(out_of_scope)}")
    return lines
