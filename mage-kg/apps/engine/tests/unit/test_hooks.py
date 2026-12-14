"""Unit tests for the `mage hook` runtime (`mage_engine.hooks`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from mage_engine.hooks.adapters import (
    HookHost,
    HookInput,
    HookOutcome,
    parse_hook_input,
    serialize_hook_outcome,
)
from mage_engine.hooks.receipts import read_receipt, receipt_file_path, update_receipt
from mage_engine.hooks.runner import run_hook, run_hook_stdio
from mage_engine.hooks.state import HookProfile, resolve_data_dir, resolve_profile

# Must stay in sync with `_INSIDE` in `packages/infra/tests/unit/test_skills_packaging.py`.
_INSIDE = re.compile(
    r"\b(turn|grader|direct|packet|phase|receipt|ACP|module|class)\b",
    re.IGNORECASE,
)


_SAME_AS_META = object()


def _setup_repo(
    tmp_path: Path,
    *,
    version_id: str = "ver-1",
    realizations_version_id: str | object | None = _SAME_AS_META,
    code_version: str = "cv-1",
    index_version_label: str | None = "cv-1",
    with_realizations: bool = True,
    with_meta: bool = True,
    with_manifest: bool = True,
    parts: dict[str, Any] | None = None,
    manifest_entries: dict[str, Any] | None = None,
) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    mage_dir = repo / ".mage"
    index_dir = mage_dir / "index"
    index_dir.mkdir(parents=True)
    resolved_realizations_vid = (
        version_id if realizations_version_id is _SAME_AS_META else realizations_version_id
    )
    if with_meta:
        (mage_dir / "meta.json").write_text(
            json.dumps(
                {
                    "id": version_id,
                    "run_id": "run-1",
                    "pass_name": "views",
                    "code_version": code_version,
                    "published_at": "2026-12-07T00:00:00Z",
                }
            ),
            encoding="utf-8",
        )
    if with_realizations:
        default_parts = {
            "Shop::Payments": {
                "patterns": ["src/payments/**/*.py"],
                "requirements_count": 3,
                "verification_cases": ["VerifyChargeOrder", "VerifyRefund"],
                "violated_verdicts": ["Payments::InvoiceRace"],
            },
            "Shop::Billing": {
                "patterns": ["src/billing/*.py"],
                "requirements_count": 1,
                "verification_cases": [],
                "violated_verdicts": [],
            },
        }
        (mage_dir / "realizations.json").write_text(
            json.dumps(
                {
                    "version_id": resolved_realizations_vid,
                    "parts": parts if parts is not None else default_parts,
                }
            ),
            encoding="utf-8",
        )
    if index_version_label is not None:
        (index_dir / "index.json").write_text(
            json.dumps(
                {
                    "version_label": index_version_label,
                    "kept": ["src/payments/charge.py", "src/billing/invoice.py", "README.md"],
                }
            ),
            encoding="utf-8",
        )
    if with_manifest:
        entries = (
            manifest_entries
            if manifest_entries is not None
            else {
                "src/payments/charge.py": {"ast_hash": "h1"},
                "src/billing/invoice.py": {"ast_hash": "h2"},
                "src/unmodeled.py": {"ast_hash": "h3"},
            }
        )
        (index_dir / "manifest.json").write_text(json.dumps(entries), encoding="utf-8")

    (repo / "src" / "payments").mkdir(parents=True)
    (repo / "src" / "payments" / "charge.py").write_text("def charge(): pass\n", encoding="utf-8")
    (repo / "src" / "billing").mkdir(parents=True)
    (repo / "src" / "billing" / "invoice.py").write_text("def bill(): pass\n", encoding="utf-8")
    (repo / "src" / "unmodeled.py").write_text("def helper(): pass\n", encoding="utf-8")
    (repo / "README.md").write_text("# Shop\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "notes.md").write_text("notes\n", encoding="utf-8")

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return repo, data_dir


def _assert_no_inside_words(text: str | None) -> None:
    if text:
        found = _INSIDE.findall(text)
        assert found == [], f"internal vocabulary leaked in hook output: {found} in {text!r}"


# --- Profile & Data dir resolution --------------------------------------------------------------


def test_resolve_profile_precedence_and_fallback() -> None:
    assert resolve_profile({}) == "guided"
    assert resolve_profile({"CLAUDE_PLUGIN_OPTION_HOOK_PROFILE": "advisory"}) == "advisory"
    assert (
        resolve_profile(
            {
                "MAGE_HOOK_PROFILE": "off",
                "CLAUDE_PLUGIN_OPTION_HOOK_PROFILE": "advisory",
            }
        )
        == "off"
    )
    assert resolve_profile({"MAGE_HOOK_PROFILE": "  ADVISORY "}) == "advisory"
    assert resolve_profile({"MAGE_HOOK_PROFILE": "strict"}) == "strict"
    assert resolve_profile({"CLAUDE_PLUGIN_OPTION_HOOK_PROFILE": "STRICT"}) == "strict"
    assert resolve_profile({"MAGE_HOOK_PROFILE": "unknown-mode"}) == "guided"
    assert resolve_profile({"MAGE_HOOK_PROFILE": ""}) == "guided"


def test_resolve_data_dir_defaults_to_prod_dot_mage_unless_overridden(tmp_path: Path) -> None:
    assert resolve_data_dir({}) == Path.home() / ".mage"
    assert resolve_data_dir({"MAGE_DATA_DIR": ""}) == Path.home() / ".mage"
    custom = tmp_path / "custom-mage"
    assert resolve_data_dir({"MAGE_DATA_DIR": str(custom)}) == custom.absolute()


# --- Host adapters ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "host", "outcome", "expected"),
    [
        (
            "session-start",
            "claude",
            HookOutcome(decision="allow", context="banner text"),
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "banner text",
                }
            },
        ),
        (
            "session-start",
            "agy",
            HookOutcome(decision="allow", context="banner text"),
            {"injectSteps": [{"systemMessage": {"systemMessage": "banner text"}}]},
        ),
        (
            "pre-edit",
            "claude",
            HookOutcome(decision="allow", context="warn"),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": "warn",
                }
            },
        ),
        (
            "pre-edit",
            "agy",
            HookOutcome(decision="allow", context="warn"),
            {},
        ),
        (
            "pre-read",
            "claude",
            HookOutcome(decision="allow", context="nudge"),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": "nudge",
                }
            },
        ),
        (
            "pre-read",
            "agy",
            HookOutcome(decision="allow", context="nudge"),
            {},
        ),
        (
            "pre-edit",
            "claude",
            HookOutcome(decision="allow"),
            {},
        ),
        (
            "pre-edit",
            "agy",
            HookOutcome(decision="allow"),
            {},
        ),
        (
            "pre-read",
            "agy",
            HookOutcome(decision="allow"),
            {},
        ),
        (
            "pre-edit",
            "claude",
            HookOutcome(decision="ask", reason="confirm approve"),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": "confirm approve",
                }
            },
        ),
        (
            "pre-edit",
            "agy",
            HookOutcome(decision="ask", reason="confirm approve"),
            {"decision": "force_ask", "reason": "confirm approve"},
        ),
        (
            "pre-edit",
            "claude",
            HookOutcome(decision="deny", reason="blocked"),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "blocked",
                }
            },
        ),
        (
            "pre-edit",
            "agy",
            HookOutcome(decision="deny", reason="blocked"),
            {"decision": "deny", "reason": "blocked"},
        ),
        (
            "post-tool",
            "claude",
            HookOutcome(decision="allow", context="verify cases"),
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": "verify cases",
                }
            },
        ),
        (
            "post-tool",
            "agy",
            HookOutcome(decision="allow", context="verify cases"),
            {},
        ),
        (
            "stop",
            "claude",
            HookOutcome(decision="continue", reason="impact summary"),
            {"decision": "block", "reason": "impact summary"},
        ),
        (
            "stop",
            "agy",
            HookOutcome(decision="continue", reason="impact summary"),
            {"decision": "continue", "reason": "impact summary"},
        ),
        (
            "pre-read",
            "claude",
            HookOutcome(decision="allow"),
            {},
        ),
        (
            "stop",
            "claude",
            HookOutcome(decision="allow"),
            {},
        ),
        (
            "stop",
            "agy",
            HookOutcome(decision="allow"),
            {},
        ),
    ],
)
def test_serialize_hook_outcome_matches_host_contracts(
    event: Any, host: Any, outcome: HookOutcome, expected: dict[str, Any]
) -> None:
    assert serialize_hook_outcome(event, host, outcome) == expected


@pytest.mark.parametrize("event", ["pre-read", "pre-edit"])
@pytest.mark.parametrize("context", [None, "advisory context"])
def test_pre_tool_use_passthrough_never_auto_approves_on_either_host(
    event: Any, context: str | None
) -> None:
    claude_out = serialize_hook_outcome(
        event, "claude", HookOutcome(decision="allow", context=context)
    )
    if context is None:
        assert claude_out == {}
    else:
        specific = claude_out["hookSpecificOutput"]
        assert isinstance(specific, dict)
        assert "permissionDecision" not in specific
        assert specific == {"hookEventName": "PreToolUse", "additionalContext": context}

    agy_out = serialize_hook_outcome(event, "agy", HookOutcome(decision="allow", context=context))
    assert agy_out == {}
    assert "decision" not in agy_out


def test_parse_hook_input_handles_claude_and_agy_shapes(tmp_path: Path) -> None:
    claude_raw = json.dumps(
        {
            "session_id": "sess-1",
            "cwd": str(tmp_path),
            "source": "compact",
            "tool_name": "Edit",
            "tool_input": {"file_path": "a.py"},
            "stop_hook_active": True,
        }
    )
    parsed_c = parse_hook_input("pre-edit", "claude", claude_raw)
    assert isinstance(parsed_c, HookInput)
    assert parsed_c.conversation_id == "sess-1"
    assert parsed_c.cwd == tmp_path
    assert parsed_c.source == "compact"
    assert parsed_c.tool_name == "Edit"
    assert parsed_c.tool_input == {"file_path": "a.py"}
    assert parsed_c.stop_active is True

    agy_raw = json.dumps(
        {
            "conversationId": "conv-9",
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "id": "tc-1",
                "name": "write_to_file",
                "args": {"TargetFile": "b.py"},
            },
            "continuationActive": True,
        }
    )
    parsed_a = parse_hook_input("pre-edit", "agy", agy_raw)
    assert parsed_a.conversation_id == "conv-9"
    assert parsed_a.cwd == tmp_path
    assert parsed_a.tool_name == "write_to_file"
    assert parsed_a.tool_input == {"TargetFile": "b.py"}
    assert parsed_a.stop_active is True


# --- ACP Bypass ---------------------------------------------------------------------------------


def test_acp_bypass_triggers_under_data_work_and_home_mage_work(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    acp_work = data_dir / "work" / "repo-1" / "run-1" / "turns" / "t1"
    (acp_work / ".mage").mkdir(parents=True)
    env = {"MAGE_DATA_DIR": str(data_dir)}

    outcome = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "acp-1",
                "cwd": str(acp_work),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(acp_work / ".mage" / "meta.json")},
            }
        ),
        env=env,
    )
    assert outcome.decision == "allow"
    assert outcome.context is None
    assert not (data_dir / "sessions").exists()

    # Nested profile work folder (`<data_dir>/dev/<key>/work/...`)
    dev_work = data_dir / "dev" / "abc12345" / "work" / "repo-1" / "run-1"
    dev_work.mkdir(parents=True)
    outcome_dev = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "acp-2", "cwd": str(dev_work)}),
        env=env,
    )
    assert outcome_dev.decision == "allow"
    assert outcome_dev.context is None


def test_acp_bypass_also_triggers_under_home_dot_mage_work_when_data_dir_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    home_work = fake_home / ".mage" / "work" / "repo-1" / "run-1" / "turns" / "t1"
    (home_work / ".mage").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    other_data_dir = tmp_path / "other_data"
    outcome = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "acp-home",
                "cwd": str(home_work),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(home_work / ".mage" / "meta.json")},
            }
        ),
        env={"MAGE_DATA_DIR": str(other_data_dir)},
    )
    assert outcome == HookOutcome(decision="allow")
    assert not (other_data_dir / "sessions").exists()


def test_acp_bypass_triggers_on_mage_internal_session_env(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_INTERNAL_SESSION": "1"}

    outcome = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "acp-env",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert outcome == HookOutcome(decision="allow")
    assert not (data_dir / "sessions").exists()


def test_repo_merely_named_work_outside_mage_data_is_not_bypassed(tmp_path: Path) -> None:
    work_repo = tmp_path / "work" / "my-project"
    (work_repo / ".mage").mkdir(parents=True)
    data_dir = tmp_path / "data"
    env = {"MAGE_DATA_DIR": str(data_dir)}

    outcome = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-work",
                "cwd": str(work_repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(work_repo / ".mage" / "meta.json")},
            }
        ),
        env=env,
    )
    assert outcome.decision == "deny"


# --- Fail-open, missing .mage/, version mismatch, and exception logging -------------------------


def test_missing_dot_mage_fails_open_without_writing_receipt(tmp_path: Path) -> None:
    repo = tmp_path / "plain-repo"
    repo.mkdir()
    data_dir = tmp_path / "data"
    env = {"MAGE_DATA_DIR": str(data_dir)}

    for event in ("session-start", "pre-read", "pre-edit", "post-tool", "stop"):
        out = run_hook(
            event,  # type: ignore[arg-type]
            "claude",
            json.dumps(
                {
                    "session_id": "s1",
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "app.py"},
                }
            ),
            env=env,
        )
        assert out == HookOutcome(decision="allow")
    assert not (data_dir / "sessions").exists()


def test_missing_or_mismatched_realizations_fails_open_for_code_edits_and_reads(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path, with_realizations=False)
    env = {"MAGE_DATA_DIR": str(data_dir)}

    # Session start still reports honest unavailable state
    start_out = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s-miss", "cwd": str(repo)}),
        env=env,
    )
    assert start_out.decision == "allow"
    assert start_out.context is not None
    assert "ver-1" in start_out.context
    assert "unavailable" in start_out.context.lower()
    _assert_no_inside_words(start_out.context)

    # Pre-read and pre-edit fail open when realizations missing
    read_out = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-miss",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert read_out == HookOutcome(decision="allow")

    edit_out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-miss",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert edit_out.decision == "allow"

    # Now test version_id mismatch (`realizations.version_id != meta.id`)
    repo2, data_dir2 = _setup_repo(
        tmp_path / "sub2", version_id="ver-2", realizations_version_id="ver-1"
    )
    env2 = {"MAGE_DATA_DIR": str(data_dir2)}
    edit_mismatch = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-mismatch",
                "cwd": str(repo2),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env2,
    )
    assert edit_mismatch.decision == "allow"


def test_unexpected_exception_logs_to_hooks_log_and_fails_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir)}

    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("boom inside hook")

    monkeypatch.setattr("mage_engine.hooks.runner.load_repo_state", boom)

    out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-err",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert out == HookOutcome(decision="allow")
    log_file = data_dir / "logs" / "hooks.log"
    assert log_file.is_file()
    log_text = log_file.read_text(encoding="utf-8")
    assert "RuntimeError: boom inside hook" in log_text


def test_malformed_stdin_fails_open(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    out = run_hook("pre-edit", "claude", "{not json", env={"MAGE_DATA_DIR": str(data_dir)})
    assert out == HookOutcome(decision="allow")


def test_run_hook_stdio_fails_open_and_logs_on_stdin_decode_or_io_error(tmp_path: Path) -> None:
    import io

    data_dir = tmp_path / "data"
    env = {"MAGE_DATA_DIR": str(data_dir)}

    bad_utf8 = io.TextIOWrapper(io.BytesIO(b"\xff\xfe"), encoding="utf-8", errors="strict")
    out_utf8 = io.StringIO()
    rc_utf8 = run_hook_stdio("pre-edit", "claude", stdin=bad_utf8, stdout=out_utf8, environ=env)
    assert rc_utf8 == 0
    assert json.loads(out_utf8.getvalue()) == {}

    class BrokenStdin(io.StringIO):
        def read(self, _size: int | None = -1) -> str:
            raise OSError("stdin read failed")

    out_io = io.StringIO()
    rc_io = run_hook_stdio("stop", "agy", stdin=BrokenStdin(), stdout=out_io, environ=env)
    assert rc_io == 0
    assert json.loads(out_io.getvalue()) == {}

    log_file = data_dir / "logs" / "hooks.log"
    assert log_file.is_file()
    log_text = log_file.read_text(encoding="utf-8")
    assert "UnicodeDecodeError" in log_text
    assert "OSError: stdin read failed" in log_text


def test_home_dot_mage_is_never_mistaken_for_a_repo_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".mage").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    project = fake_home / "projects" / "app"
    project.mkdir(parents=True)

    out = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s-home", "cwd": str(project)}),
        env={},
    )
    assert out == HookOutcome(decision="allow")


# --- Store Guard --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel_target",
    [
        ".mage/history.sqlite3",
        ".mage/history.sqlite3-journal",
        ".mage/index/index.json",
        ".mage/meta.json",
        ".mage/realizations.json",
        ".mage/.lock",
        ".mage/model/System.sysml",
        "src/../.mage/meta.json",
    ],
)
@pytest.mark.parametrize("profile", ["guided", "advisory"])
def test_store_guard_hard_denies_dot_mage_edits_even_without_meta_or_realizations(
    tmp_path: Path, rel_target: str, profile: str
) -> None:
    repo, data_dir = _setup_repo(tmp_path, with_meta=False, with_realizations=False)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile}

    out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-guard",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(repo / rel_target)},
            }
        ),
        env=env,
    )
    assert out.decision == "deny"
    assert out.reason is not None
    assert ".mage/" in out.reason
    _assert_no_inside_words(out.reason)


def test_off_profile_disables_all_hooks_including_store_guard(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "off"}

    out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-off",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(repo / ".mage" / "meta.json")},
            }
        ),
        env=env,
    )
    assert out == HookOutcome(decision="allow")


@pytest.mark.parametrize("host", ["claude", "agy"])
@pytest.mark.parametrize(
    "tool_name",
    ["mcp__mage__draft_approve", "mcp__plugin_mage_mage__draft_approve"],
)
def test_pre_edit_asks_human_confirmation_for_draft_approve(
    tmp_path: Path, host: Any, tool_name: str
) -> None:
    repo, data_dir = _setup_repo(tmp_path, with_meta=False, with_realizations=False)
    tree = {"System.sysml": "a" * 64}
    tree_sha = _seed_draft_row(
        repo,
        draft_id="d-ask-1",
        title="Add refunds",
        status="drafting",
        tree=tree,
        added_targets=("src/payments/refund.py",),
        last_check_valid=True,
        last_check_problems=0,
        last_check_tlc_violated=0,
    )
    env = {"MAGE_DATA_DIR": str(data_dir)}
    payload = (
        {
            "session_id": "s-ask",
            "cwd": str(repo),
            "tool_name": tool_name,
            "tool_input": {"draft_id": "d-ask-1", "title": "Add refunds"},
        }
        if host == "claude"
        else {
            "conversationId": "s-ask",
            "cwd": str(repo),
            "toolCall": {
                "id": "tc1",
                "name": tool_name,
                "args": {"draft_id": "d-ask-1", "title": "Add refunds"},
            },
        }
    )

    out = run_hook("pre-edit", host, json.dumps(payload), env=env)
    assert out.decision == "ask"
    assert out.reason is not None
    assert "d-ask-1" in out.reason
    assert "Add refunds" in out.reason
    assert tree_sha[:12] in out.reason
    assert "src/payments/refund.py" in out.reason
    _assert_no_inside_words(out.reason)

    serialized = serialize_hook_outcome("pre-edit", host, out)
    if host == "claude":
        specific = serialized["hookSpecificOutput"]
        assert isinstance(specific, dict)
        assert specific["permissionDecision"] == "ask"
        assert specific["permissionDecisionReason"] == out.reason
    else:
        assert serialized == {"decision": "force_ask", "reason": out.reason}


def test_plugin_hooks_manifests_route_draft_approve() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    claude_hooks = json.loads(
        (repo_root / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    )
    pre_tool_routes = {
        group["matcher"]: [handler["command"] for handler in group["hooks"]]
        for group in claude_hooks["hooks"]["PreToolUse"]
    }
    assert ".*__draft_approve$" in pre_tool_routes
    assert pre_tool_routes[".*__draft_approve$"] == ["mage hook pre-edit --host claude"]

    agy_hooks = json.loads((repo_root / "plugin" / "hooks.json").read_text(encoding="utf-8"))
    agy_pre_tool = agy_hooks["mage"]["PreToolUse"]
    assert any(
        re.search(group["matcher"], "mcp__mage__draft_approve")
        and [h["command"] for h in group["hooks"]] == ["mage hook pre-edit --host agy"]
        for group in agy_pre_tool
    )


# --- Session Start ------------------------------------------------------------------------------


def test_session_start_banner_reports_version_staleness_parts_and_verdicts(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path, version_id="ver-42", code_version="cv-1")
    env = {"MAGE_DATA_DIR": str(data_dir)}

    for source in ("startup", "compact"):
        out = run_hook(
            "session-start",
            "claude",
            json.dumps({"session_id": f"s-{source}", "cwd": str(repo), "source": source}),
            env=env,
        )
        assert out.decision == "allow"
        assert out.context is not None
        assert "ver-42" in out.context
        assert "Modeled parts: 2" in out.context
        assert "violated specification verdicts: 1" in out.context
        assert "Model-Map-First" in out.context
        assert "views" in out.context
        assert "search" in out.context
        assert "inspect_model" in out.context
        assert "stale" not in out.context.lower()
        _assert_no_inside_words(out.context)

    # Stale repo check
    repo_stale, data_stale = _setup_repo(
        tmp_path / "stale",
        version_id="ver-42",
        code_version="cv-old",
        index_version_label="cv-new",
    )
    out_stale = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s-stale", "cwd": str(repo_stale)}),
        env={"MAGE_DATA_DIR": str(data_stale)},
    )
    assert out_stale.context is not None
    assert "stale" in out_stale.context.lower()
    _assert_no_inside_words(out_stale.context)

    # Index unavailable check
    repo_no_idx, data_no_idx = _setup_repo(
        tmp_path / "noidx", version_id="ver-42", index_version_label=None
    )
    out_no_idx = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s-noidx", "cwd": str(repo_no_idx)}),
        env={"MAGE_DATA_DIR": str(data_no_idx)},
    )
    assert out_no_idx.context is not None
    assert "index unavailable" in out_no_idx.context.lower()
    _assert_no_inside_words(out_no_idx.context)


# --- Pre-read -----------------------------------------------------------------------------------


def test_pre_read_never_blocks_and_passes_non_code_files_silently(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir)}

    # Non-code file (not in realizations, not in manifest) passes silently
    out_readme = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-read",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "README.md")},
            }
        ),
        env=env,
    )
    assert out_readme == HookOutcome(decision="allow")

    # Non-code dir `docs` passes silently
    out_docs = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-read",
                "cwd": str(repo),
                "tool_name": "Grep",
                "tool_input": {"path": str(repo / "docs"), "pattern": "foo"},
            }
        ),
        env=env,
    )
    assert out_docs == HookOutcome(decision="allow")

    # Unmodeled code file (in manifest.json, not in realizations.json) triggers map nudge once
    out_unmodeled_1 = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-read",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/unmodeled.py")},
            }
        ),
        env=env,
    )
    assert out_unmodeled_1.decision == "allow"
    assert out_unmodeled_1.context is not None
    assert "Model-Map-First" in out_unmodeled_1.context
    _assert_no_inside_words(out_unmodeled_1.context)

    # 2nd read on unmodeled code file is silent (map_nudged_once already True)
    out_unmodeled_2 = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-read",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/unmodeled.py")},
            }
        ),
        env=env,
    )
    assert out_unmodeled_2 == HookOutcome(decision="allow")

    # Modeled file triggers per-file nudge once (naming part, requirements, verdicts, inspect_code)
    out_modeled_1 = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-read",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/payments/charge.py")},
            }
        ),
        env=env,
    )
    assert out_modeled_1.decision == "allow"
    assert out_modeled_1.context is not None
    assert "Shop::Payments" in out_modeled_1.context
    assert "3" in out_modeled_1.context
    assert "Payments::InvoiceRace" in out_modeled_1.context
    assert "inspect_code" in out_modeled_1.context
    _assert_no_inside_words(out_modeled_1.context)

    # 2nd read of same modeled file is silent (`nudged_files`)
    out_modeled_2 = run_hook(
        "pre-read",
        "agy",
        json.dumps(
            {
                "conversationId": "s-read-agy",
                "cwd": str(repo),
                "toolCall": {
                    "id": "t1",
                    "name": "view_file",
                    "args": {"AbsolutePath": str(repo / "src/payments/charge.py")},
                },
            }
        ),
        env=env,
    )
    assert out_modeled_2.decision == "allow"
    assert out_modeled_2.context is not None  # first time for s-read-agy

    out_modeled_2_repeat = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-read",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/payments/charge.py")},
            }
        ),
        env=env,
    )
    assert out_modeled_2_repeat == HookOutcome(decision="allow")


# --- Pre-edit Read-Before-Write Gate & Post-tool & Stop -----------------------------------------


def test_guided_read_before_write_gate_denies_once_and_allows_after_inspect_or_retry(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "guided"}

    # Unmodeled file passes untouched
    unmodeled = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-gate",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/unmodeled.py"},
            }
        ),
        env=env,
    )
    assert unmodeled == HookOutcome(decision="allow")

    # 1st edit on uninspected modeled file denies once with touches/inspect_code recovery hint
    first_deny = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-gate",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert first_deny.decision == "deny"
    assert first_deny.reason is not None
    assert "inspect_code" in first_deny.reason
    assert "touches" in first_deny.reason
    assert "Shop::Payments" in first_deny.reason
    _assert_no_inside_words(first_deny.reason)

    # 2nd attempt without inspecting still allows (with advisory warning)
    second_allow = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-gate",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert second_allow.decision == "allow"
    assert second_allow.context is not None
    _assert_no_inside_words(second_allow.context)

    # Inspecting another modeled file via post-tool unlocks it cleanly with zero warning
    post_inspect = run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": "s-gate",
                "cwd": str(repo),
                "tool_name": "mcp__plugin_mage_mage__inspect_code",
                "tool_input": {"target": "src/billing/invoice.py#bill"},
            }
        ),
        env=env,
    )
    assert post_inspect == HookOutcome(decision="allow")

    inspected_edit = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-gate",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/billing/invoice.py"},
            }
        ),
        env=env,
    )
    assert inspected_edit == HookOutcome(decision="allow")


def test_advisory_profile_warns_instead_of_denying_and_warns_on_stale_repo(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path, code_version="cv-1", index_version_label="cv-2")
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "advisory"}

    out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-adv",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert out.decision == "allow"
    assert out.context is not None
    assert "stale" in out.context.lower()
    _assert_no_inside_words(out.context)


def test_post_tool_extracts_all_query_targets_and_reminds_on_modeled_edits(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir)}
    sid = "s-post"

    # Non-navigation tool (`derive`) must not mark model_map_consulted
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "mcp__mage__derive",
                "tool_input": {"repository": "r1"},
            }
        ),
        env=env,
    )
    rpath = receipt_file_path(data_dir / "sessions", host="claude", conversation_id=sid)
    assert not rpath.exists()

    # Query tools mark model_map_consulted and extract targets
    calls = [
        ("mcp__mage__views", {"repository": "r1"}),
        ("mcp__plugin_mage_mage__inspect_model", {"element": "Shop::Payments"}),
        (
            "mcp__mage__touches",
            {"paths": ["src/billing/invoice.py"], "symbols": ["src/payments/charge.py#charge"]},
        ),
        ("mcp__mage__trace", {"start": "src/payments/other.py#fn"}),
        ("mcp__mage__model", {"file": "Payments.sysml"}),
    ]
    for tool_name, tool_input in calls:
        run_hook(
            "post-tool",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": tool_name,
                    "tool_input": tool_input,
                }
            ),
            env=env,
        )

    receipt = read_receipt(rpath)
    assert receipt is not None
    assert receipt.model_map_consulted is True
    assert "Shop::Payments" in receipt.inspected_parts
    assert "src/billing/invoice.py" in receipt.inspected_files
    assert "src/payments/charge.py" in receipt.inspected_files
    assert "src/payments/other.py" in receipt.inspected_files
    assert "Payments.sysml" in receipt.inspected_files

    # Modeled edit records edited_files and emits 1-line verification reminder
    edit_post = run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert edit_post.decision == "allow"
    assert edit_post.context is not None
    assert "VerifyChargeOrder" in edit_post.context
    assert "VerifyRefund" in edit_post.context
    _assert_no_inside_words(edit_post.context)

    receipt_after = read_receipt(rpath)
    assert receipt_after is not None
    assert receipt_after.edited_files == ("src/payments/charge.py",)


@contextmanager
def _stub_conformance_engine(
    data_dir: Path,
    repo_root: Path,
    *,
    conformance_payload: dict[str, Any] | None = None,
    conformance_status: int = 200,
    delay_s: float = 0.0,
    token: str = "test-engine-token",
    repo_id: str = "repo-stub-1",
    register_repo: bool = True,
) -> Generator[list[tuple[str, str, str | None]]]:
    """Start a local loopback stub HTTP server and write `<data_dir>/engine.json`."""
    requests_seen: list[tuple[str, str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization")
            if auth != f"Bearer {token}":
                self.send_response(401)
                self.end_headers()
                return False
            return True

        def do_GET(self) -> None:
            if not self._check_auth():
                return
            requests_seen.append(("GET", self.path, None))
            if delay_s > 0:
                time.sleep(delay_s)
            if self.path == "/api/repositories":
                repos = (
                    [{"id": repo_id, "name": repo_root.name, "path": str(repo_root)}]
                    if register_repo
                    else []
                )
                body = json.dumps(repos).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else None
            requests_seen.append(("POST", self.path, raw_body))
            if delay_s > 0:
                time.sleep(delay_s)
            if self.path == f"/api/repositories/{repo_id}/conformance":
                payload = conformance_payload or {
                    "model_version_id": "ver-1",
                    "code_version": "cv-1",
                    "stale": True,
                    "summary_status": "clean",
                    "changed_files": [],
                    "ledger": [],
                    "findings": [],
                    "drifted_parts": [],
                    "untrusted_repo_text": True,
                }
                body = json.dumps(payload).encode("utf-8")
                self.send_response(conformance_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (data_dir / "engine.json").write_text(
        json.dumps(
            {
                "url": f"http://127.0.0.1:{port}",
                "port": port,
                "pid": os.getpid(),
                "token": token,
                "version": "0.1.0",
                "started_at": "2026-12-07T00:00:00Z",
                "repo_root": None,
                "profile": "prod",
            }
        ),
        encoding="utf-8",
    )
    try:
        yield requests_seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _violated_report() -> dict[str, Any]:
    return {
        "model_version_id": "ver-1",
        "code_version": "cv-1",
        "stale": True,
        "summary_status": "violated",
        "changed_files": ["src/payments/charge.py"],
        "ledger": [
            {"check": "realizations", "status": "verified", "reason": None},
            {"check": "ways_in", "status": "violated", "reason": None},
        ],
        "findings": [
            {
                "code": "way-in-unmodelled",
                "part": "Shop::Payments",
                "path": "src/payments/charge.py",
                "message": "Function charge_v2 is not tied to an action.",
                "affected_requirements": ["Req::ChargeTracked"],
                "affected_cases": ["VerifyChargeOrder"],
                "affected_specs": ["Payments"],
            }
        ],
        "drifted_parts": ["Shop::Payments"],
        "untrusted_repo_text": True,
    }


def test_stop_prompts_once_with_blast_radius_and_respects_anti_loop_flags(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir)}
    sid = "s-stop"

    # Unmodeled edit only -> stop passes silently
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/unmodeled.py"},
            }
        ),
        env=env,
    )
    stop_unmodeled = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": sid, "cwd": str(repo), "stop_hook_active": False}),
        env=env,
    )
    assert stop_unmodeled == HookOutcome(decision="allow")

    # Modeled edit -> stop queries engine; on "violated" it prompts once with report + blast radius
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    with _stub_conformance_engine(data_dir, repo, conformance_payload=_violated_report()):
        stop_first = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid, "cwd": str(repo), "stop_hook_active": False}),
            env=env,
        )
    assert stop_first.decision == "continue"
    assert stop_first.reason is not None
    assert "Shop::Payments" in stop_first.reason
    assert "VerifyChargeOrder" in stop_first.reason
    assert "Payments::InvoiceRace" in stop_first.reason
    assert "way-in-unmodelled" in stop_first.reason
    assert "Req::ChargeTracked" in stop_first.reason
    _assert_no_inside_words(stop_first.reason)

    # 2nd stop in same session -> stop_prompted=True -> allows stop
    stop_second = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": sid, "cwd": str(repo), "stop_hook_active": False}),
        env=env,
    )
    assert stop_second == HookOutcome(decision="allow")

    # Antigravity continuationActive=True -> anti-loop prevents prompt even if stop_prompted=False
    sid_agy = "s-stop-agy"
    run_hook(
        "post-tool",
        "agy",
        json.dumps(
            {
                "conversationId": sid_agy,
                "cwd": str(repo),
                "toolCall": {
                    "id": "tc1",
                    "name": "edit_file",
                    "args": {"Path": "src/payments/charge.py"},
                },
            }
        ),
        env=env,
    )
    with _stub_conformance_engine(data_dir, repo, conformance_payload=_violated_report()):
        stop_agy_active = run_hook(
            "stop",
            "agy",
            json.dumps({"conversationId": sid_agy, "cwd": str(repo), "continuationActive": True}),
            env=env,
        )
    assert stop_agy_active == HookOutcome(decision="allow")


def test_strict_pre_read_gates_modeled_and_broad_reads_once_until_model_map_consulted(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"}

    # Non-code file and non-code dir never block
    assert run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-noncode",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "README.md")},
            }
        ),
        env=env,
    ) == HookOutcome(decision="allow")
    assert run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-noncode",
                "cwd": str(repo),
                "tool_name": "Grep",
                "tool_input": {"path": str(repo / "docs"), "pattern": "notes"},
            }
        ),
        env=env,
    ) == HookOutcome(decision="allow")

    # Unmodeled code file never blocks (only advisory map nudge once)
    unmodeled_read = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-1",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/unmodeled.py")},
            }
        ),
        env=env,
    )
    assert unmodeled_read.decision == "allow"
    assert unmodeled_read.context is not None
    assert "Model-Map-First" in unmodeled_read.context

    # Modeled Read in same session (without consulting model map) denies once
    modeled_deny = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-1",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/payments/charge.py")},
            }
        ),
        env=env,
    )
    assert modeled_deny.decision == "deny"
    assert modeled_deny.reason is not None
    assert "views" in modeled_deny.reason
    assert "inspect_code" in modeled_deny.reason
    _assert_no_inside_words(modeled_deny.reason)

    # 2nd read in same session never soft-locks (allows even without model_map_consulted)
    modeled_retry = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-1",
                "cwd": str(repo),
                "tool_name": "Read",
                "tool_input": {"file_path": str(repo / "src/payments/charge.py")},
            }
        ),
        env=env,
    )
    assert modeled_retry.decision == "allow"

    # Broad Grep / Glob / view_file on modeled dirs/files also gate once per session
    broad_grep_deny = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-broad",
                "cwd": str(repo),
                "tool_name": "Grep",
                "tool_input": {"pattern": "charge"},
            }
        ),
        env=env,
    )
    assert broad_grep_deny.decision == "deny"
    assert broad_grep_deny.reason is not None
    _assert_no_inside_words(broad_grep_deny.reason)

    broad_glob_retry = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-broad",
                "cwd": str(repo),
                "tool_name": "Glob",
                "tool_input": {"pattern": "src/**/*.py"},
            }
        ),
        env=env,
    )
    assert broad_glob_retry.decision == "allow"

    # Agy view_file on modeled code gates once until model_map_consulted
    agy_deny = run_hook(
        "pre-read",
        "agy",
        json.dumps(
            {
                "conversationId": "s-strict-agy",
                "cwd": str(repo),
                "toolCall": {
                    "id": "v1",
                    "name": "view_file",
                    "args": {"AbsolutePath": str(repo / "src/payments/charge.py")},
                },
            }
        ),
        env=env,
    )
    assert agy_deny.decision == "deny"
    assert serialize_hook_outcome("pre-read", "agy", agy_deny)["decision"] == "deny"

    # After consulting model map (`views`), strict pre-read allows immediately
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-consulted",
                "cwd": str(repo),
                "tool_name": "mcp__mage__views",
                "tool_input": {"repository": "r1"},
            }
        ),
        env=env,
    )
    consulted_grep = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-consulted",
                "cwd": str(repo),
                "tool_name": "Grep",
                "tool_input": {"path": str(repo / "src/payments"), "pattern": "charge"},
            }
        ),
        env=env,
    )
    assert consulted_grep.decision == "allow"


def test_strict_pre_edit_gates_uninspected_modeled_files_once(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"}

    first = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-edit",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert first.decision == "deny"
    second = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-strict-edit",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert second.decision == "allow"


def test_stop_fails_open_when_engine_absent_unreachable_timed_out_or_incomplete_even_in_strict(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)

    def _record_modeled_edit(sid: str) -> None:
        run_hook(
            "post-tool",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "src/payments/charge.py"},
                }
            ),
            env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
        )

    for profile in ("guided", "strict"):
        env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile}

        # 1. engine.json absent -> fails open, never blocks
        sid_absent = f"s-absent-{profile}"
        _record_modeled_edit(sid_absent)
        out_absent = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid_absent, "cwd": str(repo), "stop_hook_active": False}),
            env=env,
        )
        assert out_absent.decision == "allow"
        assert out_absent.context is not None
        assert "skipped (engine not running)" in out_absent.context
        assert serialize_hook_outcome("stop", "claude", out_absent) == {}
        _assert_no_inside_words(out_absent.context)

    # 2. Connection refused (stale engine.json pointing to unused port) -> fails open in strict
    sid_dead = "s-dead-strict"
    _record_modeled_edit(sid_dead)
    (data_dir / "engine.json").write_text(
        json.dumps(
            {
                "url": "http://127.0.0.1:1",
                "port": 1,
                "pid": os.getpid(),
                "token": "tok",
                "version": "0.1.0",
                "started_at": "2026-12-07T00:00:00Z",
                "repo_root": None,
                "profile": "prod",
            }
        ),
        encoding="utf-8",
    )
    out_dead = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": sid_dead, "cwd": str(repo), "stop_hook_active": False}),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert out_dead.decision == "allow"
    assert "skipped (engine not running)" in (out_dead.context or "")

    # 3. Slow engine exceeding ~500ms timeout -> fails open quickly in strict
    sid_slow = "s-slow-strict"
    _record_modeled_edit(sid_slow)
    with _stub_conformance_engine(data_dir, repo, delay_s=0.75):
        started = time.monotonic()
        out_slow = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid_slow, "cwd": str(repo), "stop_hook_active": False}),
            env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
        )
        elapsed = time.monotonic() - started
    assert elapsed < 0.7
    assert out_slow.decision == "allow"
    assert "skipped (engine not running)" in (out_slow.context or "")

    # 4. Engine returns summary_status == "incomplete" -> never blocks even in strict
    sid_inc = "s-inc-strict"
    _record_modeled_edit(sid_inc)
    incomplete_payload = {
        "model_version_id": "ver-1",
        "code_version": "cv-1",
        "stale": True,
        "summary_status": "incomplete",
        "changed_files": ["src/payments/charge.py"],
        "ledger": [{"check": "ways_in", "status": "skipped", "reason": "live index lagging"}],
        "findings": [],
        "drifted_parts": [],
        "untrusted_repo_text": True,
    }
    with _stub_conformance_engine(data_dir, repo, conformance_payload=incomplete_payload):
        out_inc = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid_inc, "cwd": str(repo), "stop_hook_active": False}),
            env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
        )
    assert out_inc.decision == "allow"
    assert serialize_hook_outcome("stop", "claude", out_inc) == {}

    # 5. Engine returns summary_status == "clean" -> allows stop
    sid_clean = "s-clean-strict"
    _record_modeled_edit(sid_clean)
    with _stub_conformance_engine(data_dir, repo):
        out_clean = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid_clean, "cwd": str(repo), "stop_hook_active": False}),
            env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
        )
    assert out_clean == HookOutcome(decision="allow")


def test_stop_blocks_once_in_strict_and_prompts_once_in_advisory_on_violated(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    cases: tuple[tuple[HookProfile, HookHost], ...] = (
        ("advisory", "claude"),
        ("strict", "claude"),
        ("strict", "agy"),
    )

    for profile, host in cases:
        env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile}
        sid = f"s-viol-{profile}-{host}"
        edit_payload = (
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
            if host == "claude"
            else {
                "conversationId": sid,
                "cwd": str(repo),
                "toolCall": {
                    "id": "tc1",
                    "name": "edit_file",
                    "args": {"Path": "src/payments/charge.py"},
                },
            }
        )
        run_hook("post-tool", host, json.dumps(edit_payload), env=env)

        with _stub_conformance_engine(
            data_dir, repo, conformance_payload=_violated_report()
        ) as seen:
            stop_payload = (
                {"session_id": sid, "cwd": str(repo), "stop_hook_active": False}
                if host == "claude"
                else {"conversationId": sid, "cwd": str(repo), "continuationActive": False}
            )
            first = run_hook("stop", host, json.dumps(stop_payload), env=env)
            assert first.decision == "continue"
            assert first.reason is not None
            assert "way-in-unmodelled" in first.reason
            assert "Shop::Payments" in first.reason
            _assert_no_inside_words(first.reason)
            serialized = serialize_hook_outcome("stop", host, first)
            assert serialized["decision"] == ("block" if host == "claude" else "continue")
            assert len(seen) == 2
            assert (seen[0][0], seen[0][1]) == ("GET", "/api/repositories")
            assert (seen[1][0], seen[1][1]) == ("POST", "/api/repositories/repo-stub-1/conformance")
            assert json.loads(seen[1][2] or "{}") == {"paths": ["src/payments/charge.py"]}

            # 2nd stop in same session honors stop_prompted=True and allows stop
            second = run_hook("stop", host, json.dumps(stop_payload), env=env)
            assert second == HookOutcome(decision="allow")
            assert len(seen) == 2


def test_stop_filters_invalid_paths_and_omits_paths_when_all_invalid(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    sessions_dir = data_dir / "sessions"
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"}

    # 1. Mixed valid + invalid paths -> invalid paths stripped before POST /conformance
    sid_mixed = "s-mixed-paths"
    too_long = "src/payments/" + ("x" * 1020) + ".py"
    update_receipt(
        sessions_dir,
        host="claude",
        conversation_id=sid_mixed,
        repo_root=repo,
        mutate=lambda r: (
            r.with_edited_file("/abs/bad.py")
            .with_edited_file("../escape.py")
            .with_edited_file("src\\payments\\win.py")
            .with_edited_file("")
            .with_edited_file("src//payments/double.py")
            .with_edited_file(too_long)
            .with_edited_file("src/payments/charge.py"),
            None,
        ),
    )
    with _stub_conformance_engine(data_dir, repo, conformance_payload=_violated_report()) as seen:
        out_mixed = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid_mixed, "cwd": str(repo), "stop_hook_active": False}),
            env=env,
        )
    assert out_mixed.decision == "continue"
    assert len(seen) == 2
    assert json.loads(seen[1][2] or "{}") == {"paths": ["src/payments/charge.py"]}

    # 2. Only invalid paths matching a modeled glob -> omit `paths` key completely
    sid_only_bad = "s-only-invalid-paths"
    update_receipt(
        sessions_dir,
        host="claude",
        conversation_id=sid_only_bad,
        repo_root=repo,
        mutate=lambda r: (
            r.with_edited_file("src//payments/charge.py").with_edited_file(too_long),
            None,
        ),
    )
    with _stub_conformance_engine(data_dir, repo, conformance_payload=_violated_report()) as seen2:
        out_bad = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid_only_bad, "cwd": str(repo), "stop_hook_active": False}),
            env=env,
        )
    assert out_bad.decision == "continue"
    assert len(seen2) == 2
    assert json.loads(seen2[1][2] or "null") == {}


# --- Receipts path & concurrency ----------------------------------------------------------------


def test_receipt_path_and_concurrent_flock_updates_preserve_all_writes(tmp_path: Path) -> None:
    sessions_dir = tmp_path / "sessions"
    conv_id = "conv-parallel-1"
    expected_digest = hashlib.sha256(conv_id.encode("utf-8")).hexdigest()[:16]
    rpath = receipt_file_path(sessions_dir, host="claude", conversation_id=conv_id)
    assert rpath == sessions_dir / f"claude-{expected_digest}.json"

    repo = tmp_path / "repo"
    repo.mkdir()
    total = 24

    def worker(idx: int) -> None:
        update_receipt(
            sessions_dir,
            host="claude",
            conversation_id=conv_id,
            repo_root=repo,
            mutate=lambda r: (r.with_edited_file(f"src/file_{idx}.py"), None),
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(total)))

    final = read_receipt(rpath)
    assert final is not None
    assert set(final.edited_files) == {f"src/file_{i}.py" for i in range(total)}
    assert rpath.with_suffix(".lock").exists()


def test_subdirectory_cwd_short_part_inspection_and_grep_without_path(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "guided"}
    subdir = repo / "src" / "payments"
    sid = "s-subdir"

    # Grep with omitted path inside code subdir nudges Model-Map-First once
    grep_out = run_hook(
        "pre-read",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "Grep",
                "tool_input": {"pattern": "def charge"},
            }
        ),
        env=env,
    )
    assert grep_out.decision == "allow"
    assert grep_out.context is not None
    assert "Model-Map-First" in grep_out.context
    _assert_no_inside_words(grep_out.context)

    # Inspecting short part name `"Payments"` unlocks relative edit inside subdir (`"charge.py"`)
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "mcp__mage__inspect_model",
                "tool_input": {"element": "Payments"},
            }
        ),
        env=env,
    )
    edit_out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "Edit",
                "tool_input": {"file_path": "charge.py"},
            }
        ),
        env=env,
    )
    assert edit_out == HookOutcome(decision="allow")


def test_mcp_targets_resolve_against_repo_root_even_when_cwd_is_a_subfolder(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(
        tmp_path,
        parts={
            "Shop::Payments": {
                "patterns": ["services/payments/**/*.py"],
                "requirements_count": 2,
                "verification_cases": ["VerifyChargeOrder"],
                "violated_verdicts": [],
            },
            "Shop::Billing": {
                "patterns": ["services/billing/*.py"],
                "requirements_count": 1,
                "verification_cases": [],
                "violated_verdicts": [],
            },
        },
        manifest_entries={
            "services/payments/charge.py": {"ast_hash": "h1"},
            "services/billing/invoice.py": {"ast_hash": "h2"},
        },
    )
    (repo / "services" / "payments").mkdir(parents=True)
    (repo / "services" / "payments" / "charge.py").write_text(
        "def charge(): pass\n", encoding="utf-8"
    )
    (repo / "services" / "billing").mkdir(parents=True)
    (repo / "services" / "billing" / "invoice.py").write_text(
        "def bill(): pass\n", encoding="utf-8"
    )
    subdir = repo / "services"
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "guided"}
    sid = "s-mcp-subdir"

    post_inspect = run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "mcp__mage__inspect_code",
                "tool_input": {"target": "services/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert post_inspect == HookOutcome(decision="allow")

    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "mcp__mage__touches",
                "tool_input": {
                    "paths": ["services/billing/invoice.py"],
                    "symbols": ["services/payments/charge.py#charge"],
                },
            }
        ),
        env=env,
    )
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "mcp__mage__trace",
                "tool_input": {"start": "services/payments/refund.py#refund"},
            }
        ),
        env=env,
    )

    rpath = receipt_file_path(data_dir / "sessions", host="claude", conversation_id=sid)
    receipt = read_receipt(rpath)
    assert receipt is not None
    assert "services/payments/charge.py" in receipt.inspected_files
    assert "services/billing/invoice.py" in receipt.inspected_files
    assert "services/payments/refund.py" in receipt.inspected_files
    assert all(not p.startswith("services/services/") for p in receipt.inspected_files)

    # Pre-edit from repo root or subfolder (native cwd-relative path) unlocks cleanly
    edit_from_root = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "services/payments/charge.py"},
            }
        ),
        env=env,
    )
    assert edit_from_root == HookOutcome(decision="allow")

    edit_from_subdir = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(subdir),
                "tool_name": "Edit",
                "tool_input": {"file_path": "payments/charge.py"},
            }
        ),
        env=env,
    )
    assert edit_from_subdir == HookOutcome(decision="allow")


def test_all_hook_message_branches_avoid_internal_vocabulary(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path, code_version="cv-1", index_version_label="cv-2")
    env = {"MAGE_DATA_DIR": str(data_dir)}
    sid = "s-vocab"

    outputs = [
        run_hook(
            "session-start",
            "claude",
            json.dumps({"session_id": sid, "cwd": str(repo)}),
            env=env,
        ),
        run_hook(
            "pre-read",
            "claude",
            json.dumps(
                {
                    "session_id": "s-vocab-strict",
                    "cwd": str(repo),
                    "tool_name": "Read",
                    "tool_input": {"file_path": "src/payments/charge.py"},
                }
            ),
            env={**env, "MAGE_HOOK_PROFILE": "strict"},
        ),
        run_hook(
            "pre-read",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": "Read",
                    "tool_input": {"file_path": "src/payments/charge.py"},
                }
            ),
            env=env,
        ),
        run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": ".mage/meta.json"},
                }
            ),
            env=env,
        ),
        run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "src/billing/invoice.py"},
                }
            ),
            env=env,
        ),
        run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "src/billing/invoice.py"},
                }
            ),
            env=env,
        ),
        run_hook(
            "post-tool",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "src/billing/invoice.py"},
                }
            ),
            env=env,
        ),
        run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": sid, "cwd": str(repo), "stop_hook_active": False}),
            env=env,
        ),
    ]
    with _stub_conformance_engine(data_dir, repo, conformance_payload=_violated_report()):
        outputs.append(
            run_hook(
                "stop",
                "claude",
                json.dumps({"session_id": sid, "cwd": str(repo), "stop_hook_active": False}),
                env={**env, "MAGE_HOOK_PROFILE": "strict"},
            )
        )
    for out in outputs:
        _assert_no_inside_words(out.context)
        _assert_no_inside_words(out.reason)


# --- Plan 3 Model-First Draft Lifecycle Hooks ---------------------------------------------------


def _tree_sha256(tree: dict[str, str]) -> str:
    payload = json.dumps(tree, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _seed_draft_row(
    repo: Path,
    *,
    draft_id: str,
    title: str = "Refund flow",
    status: str = "drafting",
    branch_name: str | None = None,
    tree: dict[str, str] | None = None,
    added_targets: tuple[str, ...] = (),
    modified_targets: tuple[str, ...] = (),
    removed_targets: tuple[str, ...] = (),
    touched_parts: tuple[str, ...] = (),
    last_check_valid: bool | None = None,
    last_check_problems: int = 0,
    last_check_tlc_violated: int = 0,
    last_check_tlc_unchecked: int = 0,
    last_check_tree_sha: str | None = None,
    approved_tree_sha: str | None = None,
) -> str:
    mage_dir = repo / ".mage"
    mage_dir.mkdir(parents=True, exist_ok=True)
    history = mage_dir / "history.sqlite3"
    effective_tree = tree if tree is not None else {"Mage.sysml": "0" * 64}
    effective_sha = _tree_sha256(effective_tree)
    scope_json = json.dumps(
        {
            "added_targets": list(added_targets),
            "modified_targets": list(modified_targets),
            "removed_targets": list(removed_targets),
            "touched_parts": list(touched_parts),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    check_json: str | None = None
    if last_check_valid is not None:
        check_json = json.dumps(
            {
                "tree_sha256": last_check_tree_sha or effective_sha,
                "valid": last_check_valid,
                "problems_count": last_check_problems,
                "tlc_violated": last_check_tlc_violated,
                "tlc_unchecked": last_check_tlc_unchecked,
                "checked_at": "2026-12-07T12:00:00+00:00",
                "summary_json": "{}",
            },
            separators=(",", ":"),
            sort_keys=True,
        )
    tree_json = json.dumps(effective_tree, separators=(",", ":"), sort_keys=True)
    with closing(sqlite3.connect(history)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS design_drafts (
                draft_id TEXT PRIMARY KEY,
                base_version_id TEXT,
                base_tree_json TEXT NOT NULL,
                branch_name TEXT,
                title TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('drafting', 'approved', 'reconciled', 'abandoned')),
                tree_json TEXT NOT NULL,
                planned_scope_json TEXT NOT NULL,
                last_check_json TEXT,
                approved_tree_sha TEXT,
                approved_at TEXT,
                approved_by TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO design_drafts(
                draft_id, base_version_id, base_tree_json, branch_name, title,
                status, tree_json, planned_scope_json, last_check_json,
                approved_tree_sha, approved_at, approved_by, created_at, updated_at
            )
            VALUES (
                ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                '2026-12-07T12:00:00Z', '2026-12-07T12:00:00Z'
            )
            """,
            (
                draft_id,
                tree_json,
                branch_name,
                title,
                status,
                tree_json,
                scope_json,
                check_json,
                approved_tree_sha,
                "2026-12-07T12:05:00Z" if approved_tree_sha else None,
                "human" if approved_tree_sha else None,
            ),
        )
        conn.commit()
    return effective_sha


def _write_git_head(repo: Path, branch_name: str | None) -> None:
    git_dir = repo / ".git"
    git_dir.mkdir(exist_ok=True)
    if branch_name is None:
        (git_dir / "HEAD").write_text(
            "0123456789abcdef0123456789abcdef01234567\n", encoding="utf-8"
        )
    else:
        (git_dir / "HEAD").write_text(f"ref: refs/heads/{branch_name}\n", encoding="utf-8")


def test_greenfield_history_sqlite_without_meta_or_model_resolves_drafts_read_only(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "greenfield"
    repo.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _seed_draft_row(
        repo,
        draft_id="d-green-1",
        title="Greenfield auth",
        status="drafting",
    )
    history = repo / ".mage" / "history.sqlite3"
    assert not (repo / ".mage" / "meta.json").exists()
    assert not (repo / ".mage" / "model").exists()

    # Make history.sqlite3 and .mage/ read-only to prove zero SQLite writes or journal creation.
    os.chmod(history, 0o444)
    os.chmod(repo / ".mage", 0o555)
    try:
        env = {"MAGE_DATA_DIR": str(data_dir)}
        start_out = run_hook(
            "session-start",
            "claude",
            json.dumps({"session_id": "s-green", "cwd": str(repo)}),
            env=env,
        )
        assert start_out.decision == "allow"
        assert start_out.context is not None
        assert "d-green-1" in start_out.context
        assert "Greenfield auth" in start_out.context
        _assert_no_inside_words(start_out.context)

        edit_out = run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": "s-green",
                    "cwd": str(repo),
                    "tool_name": "Write",
                    "tool_input": {"file_path": "src/auth/login.py"},
                }
            ),
            env=env,
        )
        assert edit_out.decision == "deny"
        assert edit_out.reason is not None
        assert "d-green-1" in edit_out.reason
        _assert_no_inside_words(edit_out.reason)
    finally:
        os.chmod(repo / ".mage", 0o755)
        os.chmod(history, 0o644)


def test_history_sqlite_lock_timeout_logs_and_fails_open(tmp_path: Path) -> None:
    repo = tmp_path / "locked-repo"
    repo.mkdir()
    _seed_draft_row(repo, draft_id="d-lock", status="drafting")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env = {"MAGE_DATA_DIR": str(data_dir)}

    # Hold an exclusive transaction so mode=ro queries hit the 200ms busy timeout cleanly.
    blocker = sqlite3.connect(repo / ".mage" / "history.sqlite3", isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        started = time.monotonic()
        out = run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": "s-lock",
                    "cwd": str(repo),
                    "tool_name": "Write",
                    "tool_input": {"file_path": "src/app.py"},
                }
            ),
            env=env,
        )
        elapsed = time.monotonic() - started
    finally:
        blocker.rollback()
        blocker.close()

    assert out == HookOutcome(decision="allow")
    assert elapsed < 2.0
    log_text = (data_dir / "logs" / "hooks.log").read_text(encoding="utf-8")
    assert "locked" in log_text.lower() or "busy" in log_text.lower()


def test_session_receipt_persists_active_draft_id_and_post_tool_updates_it(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / ".mage").mkdir(parents=True)
    data_dir = tmp_path / "data"
    env = {"MAGE_DATA_DIR": str(data_dir)}
    sid = "s-draft-post"

    # Backward compatibility: receipt without active_draft_id decodes cleanly
    rpath = receipt_file_path(data_dir / "sessions", host="claude", conversation_id=sid)
    rpath.parent.mkdir(parents=True, exist_ok=True)
    rpath.write_text(
        json.dumps({"conversation_id": sid, "repo_root": str(repo.resolve())}),
        encoding="utf-8",
    )
    decoded = read_receipt(rpath)
    assert decoded is not None
    assert decoded.active_draft_id is None

    # draft_open returns draft_id in tool_response
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "mcp__mage__draft_open",
                "tool_input": {"repository": "r1", "title": "Add refunds"},
                "tool_response": {
                    "content": [{"type": "text", "text": json.dumps({"draft_id": "d-open-1"})}]
                },
            }
        ),
        env=env,
    )
    after_open = read_receipt(rpath)
    assert after_open is not None
    assert after_open.active_draft_id == "d-open-1"

    # draft_check / draft_diff / draft_approve update active_draft_id from tool_input
    for tool in ("draft_check", "draft_diff", "draft_approve"):
        run_hook(
            "post-tool",
            "claude",
            json.dumps(
                {
                    "session_id": sid,
                    "cwd": str(repo),
                    "tool_name": f"mcp__plugin_mage_mage__{tool}",
                    "tool_input": {"repository": "r1", "draft_id": f"d-{tool}"},
                }
            ),
            env=env,
        )
        rec = read_receipt(rpath)
        assert rec is not None
        assert rec.active_draft_id == f"d-{tool}"

    # draft_reconcile clears active_draft_id on reconciled or abandoned
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "mcp__mage__draft_reconcile",
                "tool_input": {"repository": "r1", "draft_id": "d-draft_approve"},
                "tool_response": {"draft_id": "d-draft_approve", "status": "reconciled"},
            }
        ),
        env=env,
    )
    after_reconcile = read_receipt(rpath)
    assert after_reconcile is not None
    assert after_reconcile.active_draft_id is None


def test_active_draft_resolution_precedence_env_receipt_branch_and_multi_draft(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    _write_git_head(repo, "feat/refunds")

    # d-branch matches git branch (drafting, scoped to refund.py)
    _seed_draft_row(
        repo,
        draft_id="d-branch",
        title="Branch draft",
        status="drafting",
        branch_name="feat/refunds",
        added_targets=("src/payments/refund.py",),
    )
    # d-session is approved (scoped to invoice.py)
    sha_rec = _seed_draft_row(
        repo,
        draft_id="d-session",
        title="Session draft",
        status="approved",
        branch_name="feat/other",
        modified_targets=("src/billing/invoice.py",),
        last_check_valid=True,
    )
    with closing(sqlite3.connect(repo / ".mage" / "history.sqlite3")) as conn:
        conn.execute(
            "UPDATE design_drafts SET approved_tree_sha = ? WHERE draft_id = 'd-session'",
            (sha_rec,),
        )
        conn.commit()
    # d-env is drafting (scoped to unmodeled.py)
    _seed_draft_row(
        repo,
        draft_id="d-env",
        title="Env draft",
        status="drafting",
        branch_name="feat/another",
        added_targets=("src/unmodeled.py",),
    )

    sessions_dir = data_dir / "sessions"
    sid = "s-prec"
    update_receipt(
        sessions_dir,
        host="claude",
        conversation_id=sid,
        repo_root=repo,
        mutate=lambda r: (r.with_active_draft_id("d-session"), None),
    )

    # 1) MAGE_DRAFT_ID wins over receipt.active_draft_id and branch_name (d-env is drafting)
    env_override = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_DRAFT_ID": "d-env"},
    )
    assert env_override.decision == "deny"
    assert env_override.reason is not None
    assert "d-env" in env_override.reason

    # 2) Without MAGE_DRAFT_ID, receipt.active_draft_id (d-session, approved) wins over branch
    session_wins = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": sid,
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/billing/invoice.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir)},
    )
    assert session_wins == HookOutcome(decision="allow")

    # 3) Fresh session without env or receipt binds uniquely by branch_name (d-branch, drafting)
    branch_binds = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-fresh-branch",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir)},
    )
    assert branch_binds.decision == "deny"
    assert branch_binds.reason is not None
    assert "d-branch" in branch_binds.reason

    # 4) Multiple active drafts, none bound (git on main where 0 drafts match -> unbound)
    _write_git_head(repo, "main")
    start_multi = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s-multi", "cwd": str(repo)}),
        env={"MAGE_DATA_DIR": str(data_dir)},
    )
    assert start_multi.context is not None
    assert "d-branch" in start_multi.context
    assert "d-session" in start_multi.context
    assert "d-env" in start_multi.context
    _assert_no_inside_words(start_multi.context)

    # Multi-draft union guard: denies code edit matching unbound drafting draft's planned_scope
    deny_scoped = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-multi",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/refund.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir)},
    )
    assert deny_scoped.decision == "deny"
    assert deny_scoped.reason is not None
    assert "d-branch" in deny_scoped.reason
    _assert_no_inside_words(deny_scoped.reason)

    # Unchecked unbound drafting draft blocks all code files, naming its draft_id
    _seed_draft_row(
        repo,
        draft_id="d-unchecked",
        title="Unchecked draft",
        status="drafting",
        branch_name="feat/unchecked",
    )
    deny_any_code = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-multi",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir)},
    )
    assert deny_any_code.decision == "deny"
    assert deny_any_code.reason is not None
    assert "d-unchecked" in deny_any_code.reason
    _assert_no_inside_words(deny_any_code.reason)


def test_none_state_suggests_draft_open_on_raw_sysml_edit_and_dot_mage_model(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    env = {"MAGE_DATA_DIR": str(data_dir)}

    raw_sysml = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-raw-sysml",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "System.sysml"},
            }
        ),
        env=env,
    )
    assert raw_sysml.decision == "allow"
    assert raw_sysml.context is not None
    assert "draft_open" in raw_sysml.context
    _assert_no_inside_words(raw_sysml.context)

    dot_mage_model = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-raw-sysml",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": ".mage/model/System.sysml"},
            }
        ),
        env=env,
    )
    assert dot_mage_model.decision == "deny"
    assert dot_mage_model.reason is not None
    assert ".mage/" in dot_mage_model.reason
    assert "draft_open" in dot_mage_model.reason
    _assert_no_inside_words(dot_mage_model.reason)


def test_drafting_state_blocks_existing_and_new_code_files_allows_workspace_and_summarizes_stop(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    _seed_draft_row(
        repo,
        draft_id="d-drafting",
        title="Add refunds",
        status="drafting",
        added_targets=("src/payments/refund.py",),
        modified_targets=("src/payments/charge.py",),
        touched_parts=("Shop::Payments",),
        last_check_valid=True,
        last_check_problems=0,
        last_check_tlc_violated=0,
        last_check_tlc_unchecked=1,
    )

    # Guided and strict hard-deny both existing and new non-existent code files (even on retry)
    for profile in ("guided", "strict"):
        env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile}
        for target in ("src/payments/charge.py", "src/payments/brand_new_file.py"):
            for attempt in range(2):
                out = run_hook(
                    "pre-edit",
                    "claude",
                    json.dumps(
                        {
                            "session_id": f"s-drafting-{profile}",
                            "cwd": str(repo),
                            "tool_name": "Write",
                            "tool_input": {"file_path": target},
                        }
                    ),
                    env=env,
                )
                assert out.decision == "deny", (
                    f"profile={profile} target={target} attempt={attempt}"
                )
                assert out.reason is not None
                assert "d-drafting" in out.reason
                _assert_no_inside_words(out.reason)

    # Advisory warns loudly on code edits instead of denying
    adv_out = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-drafting-adv",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/payments/brand_new_file.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "advisory"},
    )
    assert adv_out.decision == "allow"
    assert adv_out.context is not None
    assert "d-drafting" in adv_out.context
    _assert_no_inside_words(adv_out.context)

    # Non-code file passes silently even in strict
    non_code = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-drafting-strict",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "README.md"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert non_code == HookOutcome(decision="allow")

    # Draft workspace file is allowed; post-tool reminds to run draft_check
    ws_file = data_dir / "work" / "repo-1" / "drafts" / "d-drafting" / "Payments.sysml"
    ws_file.parent.mkdir(parents=True)
    ws_file.write_text("package Shop {}\n", encoding="utf-8")

    env_strict = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"}
    ws_pre = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-drafting-ws",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ws_file)},
            }
        ),
        env=env_strict,
    )
    assert ws_pre == HookOutcome(decision="allow")

    ws_post = run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": "s-drafting-ws",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ws_file)},
            }
        ),
        env=env_strict,
    )
    assert ws_post.decision == "allow"
    assert ws_post.context is not None
    assert "draft_check" in ws_post.context
    _assert_no_inside_words(ws_post.context)

    # Stop summarizes scope + last_check once for human review and respects anti-loop
    stop_1 = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": "s-drafting-ws", "cwd": str(repo), "stop_hook_active": False}),
        env=env_strict,
    )
    assert stop_1.decision == "continue"
    assert stop_1.reason is not None
    assert "d-drafting" in stop_1.reason
    assert "src/payments/refund.py" in stop_1.reason
    assert "draft_approve" in stop_1.reason
    _assert_no_inside_words(stop_1.reason)

    stop_2 = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": "s-drafting-ws", "cwd": str(repo), "stop_hook_active": False}),
        env=env_strict,
    )
    assert stop_2 == HookOutcome(decision="allow")


def test_approved_state_admits_in_scope_gates_out_of_scope_warns_workspace_and_checks_stop_closure(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    tree = {"Payments.sysml": hashlib.sha256(b"package Shop {}\n").hexdigest()}
    tree_sha = _seed_draft_row(
        repo,
        draft_id="d-approved",
        title="Refunds approved",
        status="approved",
        tree=tree,
        added_targets=("src/payments/refund.py",),
        modified_targets=("src/payments/charge.py",),
        removed_targets=("src/payments/legacy.py",),
        touched_parts=("Shop::Payments",),
        last_check_valid=True,
        approved_tree_sha=None,
    )
    with closing(sqlite3.connect(repo / ".mage" / "history.sqlite3")) as conn:
        conn.execute(
            "UPDATE design_drafts SET approved_tree_sha = ? WHERE draft_id = 'd-approved'",
            (tree_sha,),
        )
        conn.commit()

    # In-scope code edits (existing, new file, removal) admitted without prior inspect_code.
    for profile in ("guided", "strict"):
        env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile}
        for target in (
            "src/payments/charge.py",
            "src/payments/refund.py",
            "src/payments/legacy.py",
        ):
            out = run_hook(
                "pre-edit",
                "claude",
                json.dumps(
                    {
                        "session_id": f"s-app-in-{profile}",
                        "cwd": str(repo),
                        "tool_name": "Write",
                        "tool_input": {"file_path": target},
                    }
                ),
                env=env,
            )
            assert out.decision == "allow"
            serialized_c = serialize_hook_outcome("pre-edit", "claude", out)
            if "hookSpecificOutput" in serialized_c:
                assert "permissionDecision" not in serialized_c["hookSpecificOutput"]  # type: ignore[operator]
            serialized_a = serialize_hook_outcome("pre-edit", "agy", out)
            assert "decision" not in serialized_a

    # Out-of-scope code file: warns in guided/advisory, hard-denies in strict
    for profile in ("advisory", "guided"):
        out_warn = run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": f"s-app-out-{profile}",
                    "cwd": str(repo),
                    "tool_name": "Edit",
                    "tool_input": {"file_path": "src/billing/invoice.py"},
                }
            ),
            env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile},
        )
        assert out_warn.decision == "allow"
        assert out_warn.context is not None
        assert "d-approved" in out_warn.context
        assert "src/billing/invoice.py" in out_warn.context
        _assert_no_inside_words(out_warn.context)

    out_strict_deny = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-app-out-strict",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/billing/invoice.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert out_strict_deny.decision == "deny"
    assert out_strict_deny.reason is not None
    assert "d-approved" in out_strict_deny.reason
    assert "draft_approve" in out_strict_deny.reason
    _assert_no_inside_words(out_strict_deny.reason)

    # Editing draft workspace file while approved warns about approved_tree_sha invalidation
    ws_file = data_dir / "work" / "repo-1" / "drafts" / "d-approved" / "Payments.sysml"
    ws_file.parent.mkdir(parents=True)
    ws_file.write_text("package Shop {}\n", encoding="utf-8")
    ws_warn = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-app-ws",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ws_file)},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert ws_warn.decision == "allow"
    assert ws_warn.context is not None
    assert "approved_tree_sha" in ws_warn.context
    assert "draft_approve" in ws_warn.context
    _assert_no_inside_words(ws_warn.context)

    # Stop queries conformance and reports Add/Adjust/Remove closure + draft_reconcile reminder
    env_strict = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"}
    run_hook(
        "post-tool",
        "claude",
        json.dumps(
            {
                "session_id": "s-app-stop",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": "src/payments/charge.py"},
            }
        ),
        env=env_strict,
    )
    with _stub_conformance_engine(data_dir, repo, conformance_payload=_violated_report()):
        stop_out = run_hook(
            "stop",
            "claude",
            json.dumps({"session_id": "s-app-stop", "cwd": str(repo), "stop_hook_active": False}),
            env=env_strict,
        )
    assert stop_out.decision == "continue"
    assert stop_out.reason is not None
    assert "src/payments/refund.py" in stop_out.reason
    assert "src/payments/charge.py" in stop_out.reason
    assert "src/payments/legacy.py" in stop_out.reason
    assert "draft_reconcile" in stop_out.reason
    assert "way-in-unmodelled" in stop_out.reason
    _assert_no_inside_words(stop_out.reason)

    # 2nd stop respects stop_prompted
    stop_out_2 = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": "s-app-stop", "cwd": str(repo), "stop_hook_active": False}),
        env=env_strict,
    )
    assert stop_out_2 == HookOutcome(decision="allow")

    # Stop when no edits made and engine absent fails open in strict
    stop_no_edits = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": "s-app-noedits", "cwd": str(repo), "stop_hook_active": False}),
        env=env_strict,
    )
    assert stop_no_edits.decision == "allow"


def test_two_active_drafts_on_same_branch_do_not_bind_and_draft_approve_without_row_still_asks(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path, with_meta=False, with_realizations=False)
    _write_git_head(repo, "feat/shared")
    _seed_draft_row(
        repo,
        draft_id="d-share-1",
        title="Shared A",
        status="drafting",
        branch_name="feat/shared",
        added_targets=("src/a.py",),
    )
    _seed_draft_row(
        repo,
        draft_id="d-share-2",
        title="Shared B",
        status="drafting",
        branch_name="feat/shared",
        added_targets=("src/b.py",),
    )
    env = {"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "guided"}

    start = run_hook(
        "session-start",
        "claude",
        json.dumps({"session_id": "s-shared", "cwd": str(repo)}),
        env=env,
    )
    assert start.context is not None
    assert "d-share-1" in start.context
    assert "d-share-2" in start.context
    _assert_no_inside_words(start.context)

    # Matching d-share-1 scope denies naming d-share-1
    deny_a = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-shared",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/a.py"},
            }
        ),
        env=env,
    )
    assert deny_a.decision == "deny"
    assert deny_a.reason is not None
    assert "d-share-1" in deny_a.reason

    # Unrelated code file is allowed when both unbound drafts have scoped targets
    allow_c = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-shared",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/c.py"},
            }
        ),
        env=env,
    )
    assert allow_c == HookOutcome(decision="allow")

    # draft_approve for an unknown/missing draft row still asks human confirmation cleanly
    ask_missing = run_hook(
        "pre-edit",
        "agy",
        json.dumps(
            {
                "conversationId": "s-shared",
                "cwd": str(repo),
                "toolCall": {
                    "id": "tc1",
                    "name": "mcp__mage__draft_approve",
                    "args": {"draft_id": "d-missing", "title": "Unknown"},
                },
            }
        ),
        env=env,
    )
    assert ask_missing.decision == "ask"
    assert ask_missing.reason is not None
    assert "d-missing" in ask_missing.reason
    _assert_no_inside_words(ask_missing.reason)


def test_approved_draft_edited_or_rechecked_without_reapproval_reverts_to_drafting_gate(
    tmp_path: Path,
) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    original_bytes = b"package Shop {}\n"
    original_tree = {"Payments.sysml": hashlib.sha256(original_bytes).hexdigest()}
    approved_sha = _seed_draft_row(
        repo,
        draft_id="d-scope-bypass",
        title="Refunds approved",
        status="approved",
        tree=original_tree,
        added_targets=("src/payments/refund.py",),
        modified_targets=("src/payments/charge.py",),
        last_check_valid=True,
    )
    with closing(sqlite3.connect(repo / ".mage" / "history.sqlite3")) as conn:
        conn.execute(
            "UPDATE design_drafts SET approved_tree_sha = ? WHERE draft_id = 'd-scope-bypass'",
            (approved_sha,),
        )
        conn.commit()

    ws_dir = data_dir / "work" / "repo-1" / "drafts" / "d-scope-bypass"
    ws_dir.mkdir(parents=True)
    ws_file = ws_dir / "Payments.sysml"
    ws_file.write_bytes(original_bytes)

    # 0. Clean approved workspace allows in-scope code edit
    clean_ok = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-bypass",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/payments/refund.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert clean_ok == HookOutcome(decision="allow")

    # 1. Case A: Workspace edited on disk without running draft_check -> workspace_sha != approved
    ws_file.write_text("package Shop { part tampered; }\n", encoding="utf-8")

    # Workspace edit STILL emits existing re-check & re-approve warning
    ws_warn = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-bypass",
                "cwd": str(repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ws_file)},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert ws_warn.decision == "allow"
    assert ws_warn.context is not None
    assert "approved_tree_sha" in ws_warn.context
    assert "draft_approve" in ws_warn.context
    _assert_no_inside_words(ws_warn.context)

    # Code edits (both existing and brand-new files) are gated as `drafting`
    for profile in ("guided", "strict"):
        for target in ("src/payments/charge.py", "src/payments/refund.py"):
            denied = run_hook(
                "pre-edit",
                "claude",
                json.dumps(
                    {
                        "session_id": f"s-bypass-{profile}",
                        "cwd": str(repo),
                        "tool_name": "Write",
                        "tool_input": {"file_path": target},
                    }
                ),
                env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile},
            )
            assert denied.decision == "deny", f"profile={profile} target={target}"
            assert denied.reason is not None
            assert "d-scope-bypass" in denied.reason
            _assert_no_inside_words(denied.reason)

    adv_warn = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-bypass-adv",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/payments/refund.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "advisory"},
    )
    assert adv_warn.decision == "allow"
    assert adv_warn.context is not None
    assert "draft_approve" in adv_warn.context
    _assert_no_inside_words(adv_warn.context)

    # Stop MUST block/warn once when workspace modified after approval even with zero code edits
    stop_dirty_ws = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": "s-bypass-stop-ws", "cwd": str(repo), "stop_hook_active": False}),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert stop_dirty_ws.decision == "continue"
    assert stop_dirty_ws.reason is not None
    assert "draft_approve" in stop_dirty_ws.reason
    _assert_no_inside_words(stop_dirty_ws.reason)

    # 2. Case B: Scope widened via `draft_check` without re-approval (tree_sha256 != approved)
    widened_bytes = b"package Shop { part secret; }\n"
    ws_file.write_bytes(widened_bytes)
    widened_tree = {"Payments.sysml": hashlib.sha256(widened_bytes).hexdigest()}
    widened_sha = _tree_sha256(widened_tree)
    with closing(sqlite3.connect(repo / ".mage" / "history.sqlite3")) as conn:
        conn.execute(
            """
            UPDATE design_drafts
            SET tree_json = ?, planned_scope_json = ?, last_check_json = ?
            WHERE draft_id = 'd-scope-bypass'
            """,
            (
                json.dumps(widened_tree, separators=(",", ":"), sort_keys=True),
                json.dumps(
                    {
                        "added_targets": ["src/payments/refund.py", "src/secret_widened.py"],
                        "modified_targets": ["src/payments/charge.py"],
                        "removed_targets": [],
                        "touched_parts": ["Shop::Payments"],
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                json.dumps(
                    {
                        "tree_sha256": widened_sha,
                        "valid": True,
                        "problems_count": 0,
                        "tlc_violated": 0,
                        "tlc_unchecked": 0,
                        "checked_at": "2026-12-07T12:10:00+00:00",
                        "summary_json": "{}",
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            ),
        )
        conn.commit()

    # Brand-new file matching the widened `planned_scope` MUST STILL be denied!
    for profile in ("guided", "strict"):
        widened_deny = run_hook(
            "pre-edit",
            "claude",
            json.dumps(
                {
                    "session_id": f"s-widened-{profile}",
                    "cwd": str(repo),
                    "tool_name": "Write",
                    "tool_input": {"file_path": "src/secret_widened.py"},
                }
            ),
            env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": profile},
        )
        assert widened_deny.decision == "deny", f"profile={profile}"
        assert widened_deny.reason is not None
        assert "d-scope-bypass" in widened_deny.reason
        _assert_no_inside_words(widened_deny.reason)

    stop_widened = run_hook(
        "stop",
        "claude",
        json.dumps({"session_id": "s-widened-stop", "cwd": str(repo), "stop_hook_active": False}),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert stop_widened.decision == "continue"
    assert stop_widened.reason is not None
    assert "draft_approve" in stop_widened.reason
    _assert_no_inside_words(stop_widened.reason)

    # 3. Case C: `status == 'approved'` with `approved_tree_sha IS NULL` also gates as `drafting`
    with closing(sqlite3.connect(repo / ".mage" / "history.sqlite3")) as conn:
        conn.execute(
            "UPDATE design_drafts SET approved_tree_sha = NULL WHERE draft_id = 'd-scope-bypass'"
        )
        conn.commit()

    null_sha_deny = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-null-sha",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/secret_widened.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert null_sha_deny.decision == "deny"
    _assert_no_inside_words(null_sha_deny.reason)


def test_backup_file_in_approved_workspace_does_not_invalidate_approval(tmp_path: Path) -> None:
    repo, data_dir = _setup_repo(tmp_path)
    original_bytes = b"package Shop {}\n"
    original_tree = {"Payments.sysml": hashlib.sha256(original_bytes).hexdigest()}
    approved_sha = _seed_draft_row(
        repo,
        draft_id="d-backup-ok",
        title="Backup ignored",
        status="approved",
        tree=original_tree,
        added_targets=("src/payments/refund.py",),
        last_check_valid=True,
    )
    with closing(sqlite3.connect(repo / ".mage" / "history.sqlite3")) as conn:
        conn.execute(
            "UPDATE design_drafts SET approved_tree_sha = ? WHERE draft_id = 'd-backup-ok'",
            (approved_sha,),
        )
        conn.commit()

    ws_dir = data_dir / "work" / "repo-1" / "drafts" / "d-backup-ok"
    ws_dir.mkdir(parents=True)
    (ws_dir / "Payments.sysml").write_bytes(original_bytes)
    # Editor backup / binary artifact ignored by snapshot hashing
    (ws_dir / "Payments.sysml~").write_text("backup", encoding="utf-8")
    (ws_dir / "artifact.bin").write_bytes(b"\xff\xfe")

    in_scope_ok = run_hook(
        "pre-edit",
        "claude",
        json.dumps(
            {
                "session_id": "s-backup-ok",
                "cwd": str(repo),
                "tool_name": "Write",
                "tool_input": {"file_path": "src/payments/refund.py"},
            }
        ),
        env={"MAGE_DATA_DIR": str(data_dir), "MAGE_HOOK_PROFILE": "strict"},
    )
    assert in_scope_ok == HookOutcome(decision="allow")
