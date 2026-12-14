"""Model-first design draft MCP tools (`draft_open`, `draft_check`, `draft_diff`,
`draft_approve`, `draft_reconcile`) and shared approval helpers for the CLI."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from urllib.parse import quote

if TYPE_CHECKING:
    from mage_infra.modelstore import SqliteModelStore

import mcp_types as types
from mage_core.clock import Clock
from mage_core.drafts import (
    DesignDraft,
    DesignDraftId,
    DesignDraftStore,
    DraftCheckReceipt,
    DraftConflict,
    DraftNotFound,
    DraftScope,
    tree_sha256,
)
from mage_core.json import JsonValue
from mage_core.modelstore import (
    DEFAULT_SEED_EXCLUDE,
    ModelVersion,
    ModelVersionId,
    PublishedModel,
    is_seed_excluded,
)
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.specs import SPEC_SUFFIXES, SpecConfig, SpecFile, SpecInvalid
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlInvalid, SysmlProblem
from mage_core.usecases import AppPorts, ModelNotPublished
from mage_modeling.cases import parts_of_their_own, reach_groups
from mage_modeling.checks import (
    ALLOWED_LIBRARIES,
    SPEC_LIBRARIES,
    VIEW_LIBRARIES,
    CheckInput,
    exact_checks,
)
from mage_modeling.conformance import check_conformance as run_pure_conformance
from mage_modeling.conformance import resolve_held
from mage_modeling.derivation.part_graph import part_crossings, part_pairs, reach_of_tests
from mage_modeling.draft_diff import ElementDelta, PlannedDelta, TlaPropertyDelta
from mage_modeling.draft_diff import draft_diff as pure_draft_diff
from mage_modeling.evidence import NO_PART
from mage_modeling.findings import PLANNED_UNIMPLEMENTED
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.owed import stated_places
from mage_modeling.owed_ways import owed_files, part_ways
from mage_modeling.realizations import build_realizations
from mage_modeling.specs.published import published_verdicts
from mage_modeling.views import views_documents
from pydantic import Field, field_validator

from mage_infra.fs.layout import RepoMageLayout
from mage_infra.fs.threads import in_thread
from mage_infra.mcp.conformance_service import (
    DEFAULT_SPEC_TIMEOUT_S,
    SKIPPED_DRAFT_CODES,
    clamp_spec_timeout,
    collect_working_tree,
    extract_checked_properties,
    resolve_frozen_digests,
    safe_code_graph,
    spec_run_to_report,
    to_model_problem,
)
from mage_infra.mcp.model_snapshots import (
    READ_ONLY_ANNOTATIONS,
    RepositoryArguments,
    make_model_tool,
)
from mage_infra.mcp.schemas import (
    DraftApproveOutput,
    DraftCheckOutput,
    DraftDiffOutput,
    DraftOpenOutput,
    DraftReconcileOutput,
    DraftScopePayload,
    DraftSpecReportItem,
    ElementDeltaPayload,
    ModelProblemPayload,
    PlannedDeltaPayload,
    PlannedItemPayload,
    SpecProblemPayload,
    SpecVerdictPayload,
    TlaPropertyDeltaPayload,
)
from mage_infra.mcp.tools import Caller, StructuredResult, Tool

_MUTATING_ANNOTATIONS = types.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
_CHECK_ANNOTATIONS = types.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_DESTRUCTIVE_ANNOTATIONS = types.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=True,
    open_world_hint=False,
)

_TLA_MODULE_RE = re.compile(r"-{4,}\s*MODULE\s+([A-Za-z0-9_]+)\s*-{4,}")
_RESERVED_LIBRARIES = ALLOWED_LIBRARIES | VIEW_LIBRARIES | SPEC_LIBRARIES
_DRAFT_FILE_SUFFIXES: Final[frozenset[str]] = frozenset({".sysml", ".tla", ".cfg"})


def _require_non_blank(raw: str, field_name: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    return cleaned


class DraftOpenArguments(RepositoryArguments):
    """Arguments for `draft_open`."""

    title: str = Field(description="Short human-readable summary of the design draft's goal.")
    base: Literal["current", "greenfield"] = Field(
        default="current",
        description="Seed from `'current'` published model or start `'greenfield'` from scratch.",
    )
    parts: list[str] | None = Field(
        default=None,
        description="Optional subsystem part names to stub when starting a `'greenfield'` draft.",
    )

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        return _require_non_blank(value, "title")


class DraftCheckArguments(RepositoryArguments):
    """Arguments for `draft_check`."""

    draft_id: str = Field(description="Identifier of the design draft to validate.")
    run_tlc: bool = Field(
        default=True,
        description="When true, run SANY and TLC over `.tla`/`.cfg` specifications in the draft.",
    )
    timeout_s: int = Field(
        default=DEFAULT_SPEC_TIMEOUT_S * 2,
        description="Per-config TLC deadline in seconds (clamped to `1..120`).",
    )

    @field_validator("draft_id")
    @classmethod
    def _validate_draft_id(cls, value: str) -> str:
        return _require_non_blank(value, "draft_id")

    @field_validator("timeout_s", mode="before")
    @classmethod
    def _reject_bool_timeout(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("timeout_s must be an integer, not a boolean.")
        return value

    @field_validator("timeout_s", mode="after")
    @classmethod
    def _validate_timeout(cls, value: int) -> int:
        return clamp_spec_timeout(value)


class DraftDiffArguments(RepositoryArguments):
    """Arguments for `draft_diff`."""

    draft_id: str = Field(description="Identifier of the design draft to diff against its base.")

    @field_validator("draft_id")
    @classmethod
    def _validate_draft_id(cls, value: str) -> str:
        return _require_non_blank(value, "draft_id")


class DraftApproveArguments(RepositoryArguments):
    """Arguments for `draft_approve`."""

    draft_id: str = Field(description="Identifier of the checked design draft to approve.")
    note: str | None = Field(
        default=None,
        description="Optional approval note stored with the approval attribution.",
    )

    @field_validator("draft_id")
    @classmethod
    def _validate_draft_id(cls, value: str) -> str:
        return _require_non_blank(value, "draft_id")


class DraftReconcileArguments(RepositoryArguments):
    """Arguments for `draft_reconcile`."""

    draft_id: str = Field(description="Identifier of the approved design draft to reconcile.")
    allow_remaining_planned: bool = Field(
        default=False,
        description=(
            "When true, allow remaining `@Mage::Planned` elements during reconcile and report "
            f"them as `{PLANNED_UNIMPLEMENTED}`."
        ),
    )
    abandon: bool = Field(
        default=False,
        description="When true, abandon the draft without publishing any model changes.",
    )

    @field_validator("draft_id")
    @classmethod
    def _validate_draft_id(cls, value: str) -> str:
        return _require_non_blank(value, "draft_id")


def _to_pascal_identifier(raw: str, *, fallback: str = "App") -> str:
    tokens = [part for part in re.split(r"[^A-Za-z0-9]+", raw) if part]
    if not tokens:
        candidate = fallback
    else:
        candidate = "".join(tok[:1].upper() + tok[1:] for tok in tokens)
        if not candidate[0].isalpha():
            candidate = f"{fallback}{candidate}"
    if candidate in _RESERVED_LIBRARIES:
        candidate = f"{candidate}System"
    return candidate


def _seed_greenfield(repo_name: str, parts: Sequence[str] | None) -> tuple[SysmlDocument, ...]:
    system_name = _to_pascal_identifier(repo_name, fallback="App")
    docs: list[SysmlDocument] = [SysmlDocument(MAGE_FILE, MAGE_SYSML)]
    part_names: list[str] = []
    seen: set[str] = {system_name}
    for raw_part in parts or ():
        clean = raw_part.strip()
        if not clean:
            continue
        candidate = _to_pascal_identifier(clean, fallback="Part")
        if candidate in seen:
            continue
        seen.add(candidate)
        part_names.append(candidate)

    imports = [f"    private import {part}::{part};" for part in part_names]
    usages = [f"        part {part[:1].lower() + part[1:]} : {part};" for part in part_names]
    root_lines = [
        f"package {system_name} {{",
        "    private import Mage::*;",
        *imports,
        f"    part def {system_name} {{",
        f"        doc /* Root system definition for {repo_name}. */",
        *usages,
        "    }",
        "}",
    ]
    docs.append(SysmlDocument(f"{system_name}.sysml", "\n".join(root_lines) + "\n"))

    for part in part_names:
        part_lines = [
            f"package {part} {{",
            "    private import Mage::*;",
            f"    part def {part} {{",
            f"        doc /* Planned {part} subsystem. */",
            "    }",
            "}",
        ]
        docs.append(SysmlDocument(f"{system_name}/{part}.sysml", "\n".join(part_lines) + "\n"))
    return tuple(docs)


def _resolve_git_branch(repo_path: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if completed.returncode != 0:
        return None
    branch = completed.stdout.strip()
    if not branch or branch == "HEAD":
        return None
    return branch


def _read_regular_files_sync(
    root: Path, *, suffixes: frozenset[str] | None = None
) -> dict[str, bytes]:
    if not root.is_dir() or root.is_symlink():
        return {}
    found: dict[str, bytes] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not name.startswith(".") and not (here / name).is_symlink()
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            if suffixes is not None and PurePosixPath(name).suffix.lower() not in suffixes:
                continue
            entry = here / name
            try:
                mode = entry.lstat().st_mode
            except OSError:
                continue
            if not stat.S_ISREG(mode):
                continue
            found[entry.relative_to(root).as_posix()] = entry.read_bytes()
    return found


def _hash_workspace_if_present(workspace: Path) -> str | None:
    if not workspace.is_dir() or workspace.is_symlink():
        return None
    files = _read_regular_files_sync(workspace, suffixes=_DRAFT_FILE_SUFFIXES)
    return tree_sha256({path: hashlib.sha256(data).hexdigest() for path, data in files.items()})


def _workspace_matches_tree(workspace: Path, expected_tree: Mapping[str, str]) -> bool:
    disk_sha = _hash_workspace_if_present(workspace)
    if disk_sha is None:
        return True
    return disk_sha == tree_sha256(expected_tree)


def _with_mage_lib(documents: Sequence[SysmlDocument]) -> list[SysmlDocument]:
    if any(doc.path == MAGE_FILE or PurePosixPath(doc.path).name == MAGE_FILE for doc in documents):
        return list(documents)
    return [SysmlDocument(MAGE_FILE, MAGE_SYSML), *documents]


async def _parse_facts(
    ports: AppPorts, sysml_docs: Sequence[SysmlDocument]
) -> tuple[ModelFacts | None, tuple[SysmlProblem, ...]]:
    user_docs = [doc for doc in sysml_docs if PurePosixPath(doc.path).name != MAGE_FILE]
    if not user_docs:
        return None, (SysmlProblem("model.sysml", 1, "No SysML documents are present in draft."),)
    try:
        facts = await ports.sysml.facts(_with_mage_lib(sysml_docs))
    except SysmlInvalid as exc:
        return None, exc.problems
    return facts, ()


def _dangling_crossing_problems(
    facts: ModelFacts, documents: Sequence[SysmlDocument]
) -> list[ModelProblemPayload]:
    part_defs = {e.qualified_name for e in facts.elements if e.kind == "part def"}
    port_defs = {e.qualified_name for e in facts.elements if e.kind == "port def"}
    element_docs = {e.qualified_name: e.document for e in facts.elements}
    fallback = documents[0].path if documents else "model.sysml"
    found: list[ModelProblemPayload] = []
    for answer in facts.crossing_answers:
        doc_path = element_docs.get(answer.owner, fallback)
        if answer.other and answer.other != NO_PART and answer.other not in part_defs:
            found.append(
                ModelProblemPayload(
                    code="statement-unread",
                    path=doc_path,
                    line=1,
                    message=(
                        f"@Mage::Crossing in {answer.owner} names removed or missing part "
                        f"{answer.other!r}."
                    ),
                )
            )
        if answer.definition.strip() and answer.definition not in port_defs:
            found.append(
                ModelProblemPayload(
                    code="statement-unread",
                    path=doc_path,
                    line=1,
                    message=(
                        f"@Mage::Crossing in {answer.owner} names missing port definition "
                        f"{answer.definition!r}."
                    ),
                )
            )
    return found


def _module_name_of(doc: SysmlDocument) -> str:
    match = _TLA_MODULE_RE.search(doc.text)
    if match is not None:
        return match.group(1)
    return PurePosixPath(doc.path).stem


def _match_tla_module_for_cfg(
    cfg_doc: SysmlDocument, tla_docs: Sequence[SysmlDocument]
) -> tuple[str | None, list[SysmlDocument]]:
    cfg_pure = PurePosixPath(cfg_doc.path)
    cfg_stem = cfg_pure.stem
    same_folder = [doc for doc in tla_docs if PurePosixPath(doc.path).parent == cfg_pure.parent]
    pool = same_folder or list(tla_docs)
    if not pool:
        return None, []

    chosen_doc: SysmlDocument | None = None
    exact = [doc for doc in pool if _module_name_of(doc) == cfg_stem]
    if exact:
        chosen_doc = exact[0]
    else:
        prefixed = sorted(
            (doc for doc in pool if cfg_stem.startswith(f"{_module_name_of(doc)}_")),
            key=lambda d: len(_module_name_of(d)),
            reverse=True,
        )
        if prefixed:
            chosen_doc = prefixed[0]
        else:
            roots = [
                doc for doc in pool if not PurePosixPath(doc.path).stem.endswith(("Fill", "State"))
            ]
            if len(roots) == 1:
                chosen_doc = roots[0]
            elif len(pool) == 1:
                chosen_doc = pool[0]

    if chosen_doc is None:
        return None, []

    seen_names: set[str] = set()
    bundled: list[SysmlDocument] = []
    for doc in [*same_folder, *tla_docs]:
        name = PurePosixPath(doc.path).name
        if name not in seen_names:
            seen_names.add(name)
            bundled.append(doc)
    return _module_name_of(chosen_doc), bundled


def _is_reachability_cfg(cfg_stem: str, checked_props: Sequence[str]) -> bool:
    return (
        ("_test_" in cfg_stem or "_premise_" in cfg_stem)
        and len(checked_props) == 1
        and checked_props[0].startswith(("NotOutcome_", "NotPremise_"))
    )


async def _check_draft_specs(
    ports: AppPorts,
    all_docs: Sequence[SysmlDocument],
    *,
    timeout_s: int,
) -> tuple[list[DraftSpecReportItem], list[ModelProblemPayload], int, int]:
    tla_docs = [doc for doc in all_docs if doc.path.endswith(".tla")]
    cfg_docs = [doc for doc in all_docs if doc.path.endswith(".cfg")]
    spec_reports: list[DraftSpecReportItem] = []
    problems: list[ModelProblemPayload] = []
    tlc_violated = 0
    tlc_unchecked = 0
    checked_modules: set[tuple[str, tuple[str, ...]]] = set()

    for cfg_doc in cfg_docs:
        cfg_stem = PurePosixPath(cfg_doc.path).stem
        module_name, bundled_tla = _match_tla_module_for_cfg(cfg_doc, tla_docs)
        if module_name is None:
            problems.append(
                ModelProblemPayload(
                    code="spec-invalid",
                    path=cfg_doc.path,
                    line=1,
                    message=f"No matching `.tla` module found for configuration {cfg_doc.path!r}.",
                )
            )
            spec_reports.append(
                DraftSpecReportItem(
                    module="",
                    config=cfg_doc.path,
                    sany_valid=False,
                    sany_problems=[
                        SpecProblemPayload(
                            path=cfg_doc.path,
                            line=1,
                            message=f"No matching `.tla` module found for {cfg_doc.path!r}.",
                        )
                    ],
                    verdicts=[],
                    timed_out=False,
                )
            )
            continue

        checked_modules.add((module_name, tuple(d.path for d in bundled_tla)))
        try:
            await ports.specs.read(bundled_tla, module_name)
        except SpecInvalid as exc:
            sany_probs = [
                SpecProblemPayload(path=p.path, line=p.line, message=p.message)
                for p in exc.problems
            ]
            for sp in exc.problems:
                problems.append(
                    ModelProblemPayload(
                        code="spec-invalid", path=sp.path, line=sp.line, message=sp.message
                    )
                )
            spec_reports.append(
                DraftSpecReportItem(
                    module=module_name,
                    config=cfg_doc.path,
                    sany_valid=False,
                    sany_problems=sany_probs,
                    verdicts=[],
                    timed_out=False,
                )
            )
            continue

        run = await ports.specs.check(
            bundled_tla,
            module_name,
            SpecConfig(cfg_stem, cfg_doc.text),
            deadline_s=float(timeout_s),
        )
        converted = spec_run_to_report(run, SpecConfig(cfg_stem, cfg_doc.text))
        declared = extract_checked_properties(cfg_doc.text)
        reachability = _is_reachability_cfg(cfg_stem, declared)

        verdicts = list(converted.verdicts)
        if run.outcome == "error":
            problems.append(
                ModelProblemPayload(
                    code="spec-invalid",
                    path=cfg_doc.path,
                    line=1,
                    message=run.message or f"TLC failed with an error on {cfg_doc.path!r}.",
                )
            )
        elif reachability:
            if run.outcome == "holds":
                tlc_violated += 1
                verdicts = [
                    SpecVerdictPayload(
                        property=v.property,
                        config=v.config,
                        result="violated",
                        states=v.states,
                        reason=f"Reachability target {v.property} was not reached.",
                        trace=v.trace,
                    )
                    for v in verdicts
                ]
            elif run.outcome == "violated":
                verdicts = [
                    SpecVerdictPayload(
                        property=v.property,
                        config=v.config,
                        result="hold",
                        states=v.states,
                        reason=None,
                        trace=[],
                    )
                    for v in verdicts
                ]
            elif run.outcome == "incomplete":
                tlc_unchecked += sum(1 for v in verdicts if v.result == "unchecked")
        else:
            tlc_violated += sum(1 for v in verdicts if v.result == "violated")
            tlc_unchecked += sum(1 for v in verdicts if v.result == "unchecked")

        spec_reports.append(
            DraftSpecReportItem(
                module=module_name,
                config=cfg_doc.path,
                sany_valid=True,
                sany_problems=[],
                verdicts=verdicts,
                timed_out=converted.timed_out,
            )
        )

    # Check orphan `.tla` files with no paired `.cfg` via SANY so syntax/semantic mistakes surface.
    by_folder: dict[PurePosixPath, list[SysmlDocument]] = {}
    for doc in tla_docs:
        by_folder.setdefault(PurePosixPath(doc.path).parent, []).append(doc)
    for _folder, folder_tla in sorted(by_folder.items(), key=lambda pair: str(pair[0])):
        for doc in folder_tla:
            mod = _module_name_of(doc)
            key = (mod, tuple(d.path for d in folder_tla))
            if key in checked_modules:
                continue
            checked_modules.add(key)
            try:
                await ports.specs.read(folder_tla, mod)
            except SpecInvalid as exc:
                sany_probs = [
                    SpecProblemPayload(path=p.path, line=p.line, message=p.message)
                    for p in exc.problems
                ]
                for sp in exc.problems:
                    problems.append(
                        ModelProblemPayload(
                            code="spec-invalid", path=sp.path, line=sp.line, message=sp.message
                        )
                    )
                spec_reports.append(
                    DraftSpecReportItem(
                        module=mod,
                        config="",
                        sany_valid=False,
                        sany_problems=sany_probs,
                        verdicts=[],
                        timed_out=False,
                    )
                )

    return spec_reports, problems, tlc_violated, tlc_unchecked


def _scope_payload(scope: DraftScope) -> DraftScopePayload:
    return DraftScopePayload(
        added_targets=list(scope.added_targets),
        modified_targets=list(scope.modified_targets),
        removed_targets=list(scope.removed_targets),
        touched_parts=list(scope.touched_parts),
    )


def _element_delta_payload(delta: ElementDelta | TlaPropertyDelta) -> ElementDeltaPayload:
    return ElementDeltaPayload(
        added=list(delta.added),
        modified=list(delta.modified),
        removed=list(delta.removed),
    )


def _planned_delta_payload(delta: PlannedDelta) -> PlannedDeltaPayload:
    def _conv(items: Sequence[Any]) -> list[PlannedItemPayload]:
        return [
            PlannedItemPayload(
                qualified_name=item.qualified_name,
                kind=item.kind,
                document=item.document,
                target=item.target,
                reason=item.reason,
            )
            for item in items
        ]

    return PlannedDeltaPayload(
        added=_conv(delta.added),
        modified=_conv(delta.modified),
        removed=_conv(delta.removed),
        current=_conv(delta.current),
    )


def _empty_facts() -> ModelFacts:
    return ModelFacts(
        elements=(),
        libraries=frozenset(),
        joinings=(),
        dependencies=(),
        references=(),
        ports=(),
        binds=(),
        not_connected=(),
        cases=(),
        directed=(),
        satisfactions=(),
        performs=(),
        not_verifying=(),
        steps=(),
        successions=(),
        attributes=(),
        not_use_cases=(),
        imports=(),
        crossing_answers=(),
        separations=(),
        specifications=(),
        property_marks=(),
        not_specified=(),
        top_members=(),
        no_requirements=(),
        way_ins=(),
        not_ways_in=(),
        exit_ties=(),
        exits_not_modelled=(),
    )


def _split_docs(
    documents: Sequence[SysmlDocument],
) -> tuple[list[SysmlDocument], list[SpecFile]]:
    sysml_docs = [doc for doc in documents if doc.path.endswith(".sysml")]
    spec_docs: list[SpecFile] = [doc for doc in documents if doc.path.endswith(SPEC_SUFFIXES)]
    return sysml_docs, spec_docs


async def _parse_base_facts(ports: AppPorts, base_sysml: Sequence[SysmlDocument]) -> ModelFacts:
    user_docs = [doc for doc in base_sysml if PurePosixPath(doc.path).name != MAGE_FILE]
    if not user_docs:
        return _empty_facts()
    facts, _ = await _parse_facts(ports, base_sysml)
    return facts if facts is not None else _empty_facts()


def _assert_draft_approvable(
    draft: DesignDraft,
    workspace: Path | None,
    *,
    check_workspace: bool = True,
    expected_tree_sha: str | None = None,
) -> str:
    """Validate draft lifecycle, preview hash, workspace cleanliness, and check receipt."""
    if draft.status not in ("drafting", "approved"):
        raise DraftConflict(
            draft_id=draft.draft_id,
            reason=f"Cannot approve draft {draft.draft_id!r} in status {draft.status!r}.",
        )
    current_sha = tree_sha256(draft.tree)
    if expected_tree_sha is not None and current_sha != expected_tree_sha:
        raise DraftConflict(
            draft_id=draft.draft_id,
            reason=(
                "Draft snapshot changed since preview "
                f"(expected {expected_tree_sha}, got {current_sha}); re-inspect before approving."
            ),
        )
    if (
        check_workspace
        and workspace is not None
        and not _workspace_matches_tree(workspace, draft.tree)
    ):
        raise DraftConflict(
            draft_id=draft.draft_id,
            reason=(
                "Draft workspace has un-checked modifications on disk; run `draft_check` first."
            ),
        )
    receipt = draft.last_check
    if receipt is None or receipt.tree_sha256 != current_sha:
        raise DraftConflict(
            draft_id=draft.draft_id,
            reason="Draft must pass `draft_check` on the current snapshot before approval.",
        )
    if not receipt.valid or receipt.problems_count != 0 or receipt.tlc_violated != 0:
        raise DraftConflict(
            draft_id=draft.draft_id,
            reason="Cannot approve a draft whose latest check has errors or TLC violations.",
        )
    return current_sha


async def validate_and_approve_draft(
    drafts: DesignDraftStore,
    repository_id: RepositoryId,
    draft_id: DesignDraftId,
    *,
    approved_by: str,
    note: str | None = None,
    expected_tree_sha: str | None = None,
    check_workspace: bool = True,
) -> tuple[DesignDraft, str | None]:
    """Validate workspace/receipt state and mark `draft_id` `approved` via `DesignDraftStore`."""
    draft = await drafts.get_draft(repository_id, draft_id)
    if draft is None:
        raise DraftNotFound(repository_id=repository_id, draft_id=draft_id)
    workspace = await drafts.draft_workspace(repository_id, draft_id) if check_workspace else None
    current_sha = await in_thread(
        partial(
            _assert_draft_approvable,
            draft,
            workspace,
            check_workspace=check_workspace,
            expected_tree_sha=expected_tree_sha,
        )
    )

    clean_note = note.strip() if note and note.strip() else None
    attribution = f"{approved_by}: {clean_note}" if clean_note is not None else approved_by
    approved = await drafts.approve_draft(
        repository_id,
        draft_id,
        approved_tree_sha=current_sha,
        approved_by=attribution,
    )
    return approved, clean_note


def _segment(value: str) -> str:
    quoted = quote(value, safe="@")
    if quoted.startswith("."):
        return "%2E" + quoted[1:]
    return quoted or "%"


def _find_repo_with_history(start_path: Path) -> Path:
    resolved = start_path.resolve()
    if (resolved / ".mage" / "history.sqlite3").is_file():
        return resolved
    for parent in (resolved, *resolved.parents):
        if (parent / ".mage" / "history.sqlite3").is_file():
            return parent
    raise FileNotFoundError(
        f"No `.mage/history.sqlite3` found in {resolved} or its parent directories."
    )


def _resolve_cli_repo_and_work(
    repo_root: Path,
    draft_id: DesignDraftId,
    *,
    engine_db: Path,
    work_root: Path,
) -> tuple[RepositoryId, Path | None]:
    if engine_db.is_file() and not engine_db.is_symlink():
        uri = f"{engine_db.resolve().as_uri()}?mode=ro"
        rows: list[tuple[object, object]] = []
        try:
            with contextlib.closing(sqlite3.connect(uri, uri=True)) as conn:
                rows = conn.execute("SELECT id, path FROM repositories").fetchall()
        except sqlite3.Error:
            rows = []
        canonical_repo = os.path.realpath(repo_root)
        for rid, rpath in rows:
            if (
                isinstance(rid, str)
                and isinstance(rpath, str)
                and (os.path.realpath(rpath) == canonical_repo)
            ):
                return rid, work_root / rid

    # Fallback when the engine DB has no row for this repository: check matching draft workspace.
    if work_root.is_dir() and not work_root.is_symlink():
        draft_seg = _segment(draft_id)
        matches = [
            repo_dir
            for repo_dir in sorted(work_root.iterdir())
            if repo_dir.is_dir()
            and not repo_dir.is_symlink()
            and (repo_dir / "drafts" / draft_seg).is_dir()
            and not (repo_dir / "drafts" / draft_seg).is_symlink()
        ]
        if len(matches) == 1:
            return matches[0].name, matches[0]
    return "cli", None


@dataclass(frozen=True)
class CliDraftPreview:
    """Draft summary presented for CLI confirmation before approving."""

    draft: DesignDraft
    tree_sha256: str
    repository_root: Path


def _run_sync[T](coro_factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_factory())).result()


def _open_cli_draft_context(
    draft_id: str,
    *,
    repository: Path | None,
    engine_db: Path,
    work_root: Path,
    clock: Clock,
) -> tuple[Path, DesignDraftId, RepositoryId, Path | None, SqliteModelStore]:
    from mage_infra.modelstore import SqliteModelStore

    repo_root = _find_repo_with_history(repository or Path.cwd())
    typed_id = DesignDraftId(_require_non_blank(draft_id, "draft_id"))
    repo_id, resolved_work = _resolve_cli_repo_and_work(
        repo_root, typed_id, engine_db=engine_db, work_root=work_root
    )
    store = SqliteModelStore(
        repo_dir=lambda _rid: _noop_async_path(repo_root),
        work_dir=lambda _rid: resolved_work if resolved_work is not None else work_root / _rid,
        clock=clock,
    )
    return repo_root, typed_id, repo_id, resolved_work, store


def inspect_draft_for_cli(
    draft_id: str,
    *,
    repository: Path | None,
    engine_db: Path,
    work_root: Path,
    clock: Clock,
) -> CliDraftPreview:
    """Load `draft_id` from `<repo>/.mage/history.sqlite3` and validate its approval readiness."""
    repo_root, typed_id, repo_id, resolved_work, store = _open_cli_draft_context(
        draft_id, repository=repository, engine_db=engine_db, work_root=work_root, clock=clock
    )

    async def _inspect() -> CliDraftPreview:
        draft = await store.get_draft(repo_id, typed_id)
        if draft is None:
            raise DraftNotFound(repository_id=repo_id, draft_id=typed_id)
        workspace_dir = (
            resolved_work / "drafts" / _segment(typed_id) if resolved_work is not None else None
        )
        sha = _assert_draft_approvable(
            draft,
            workspace_dir,
            check_workspace=(resolved_work is not None),
        )
        return CliDraftPreview(draft=draft, tree_sha256=sha, repository_root=repo_root)

    return _run_sync(_inspect)


def approve_draft_for_cli(
    draft_id: str,
    *,
    repository: Path | None,
    engine_db: Path,
    work_root: Path,
    clock: Clock,
    note: str | None = None,
    approved_by: str = "cli",
    expected_tree_sha: str | None = None,
) -> tuple[DesignDraft, str | None]:
    """Execute shared draft validation and approval for `mage draft approve`."""
    _repo_root, typed_id, repo_id, resolved_work, store = _open_cli_draft_context(
        draft_id, repository=repository, engine_db=engine_db, work_root=work_root, clock=clock
    )

    return _run_sync(
        lambda: validate_and_approve_draft(
            store,
            repo_id,
            typed_id,
            approved_by=approved_by,
            note=note,
            expected_tree_sha=expected_tree_sha,
            check_workspace=(resolved_work is not None),
        )
    )


async def _noop_async_path(path: Path) -> Path:
    return path


def _changed_paths(before: Mapping[str, str], after: Mapping[str, str]) -> set[str]:
    return {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}


def _read_disk_published(
    repo_root: Path,
) -> tuple[ModelVersionId | None, dict[str, bytes]]:
    layout = RepoMageLayout(repo_root)
    version_id: ModelVersionId | None = None
    if layout.meta.is_file() and not layout.meta.is_symlink():
        try:
            loaded: object = json.loads(layout.meta.read_text(encoding="utf-8"))
        except OSError, UnicodeDecodeError, json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, dict):
            mapping = cast(dict[object, object], loaded)
            raw_id = mapping.get("id")
            if isinstance(raw_id, str):
                version_id = ModelVersionId(raw_id)
    files = _read_regular_files_sync(layout.model)
    return version_id, files


def _encode_files(files: Mapping[str, bytes]) -> tuple[dict[str, str], dict[str, bytes]]:
    tree = {path: hashlib.sha256(data).hexdigest() for path, data in sorted(files.items())}
    blobs = {tree[path]: data for path, data in files.items()}
    return tree, blobs


async def _ensure_no_active_run(
    ports: AppPorts, repository_id: RepositoryId, draft_id: DesignDraftId
) -> None:
    for active in await ports.runs.active():
        if active.repository_id == repository_id:
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    f"Cannot reconcile draft {draft_id!r} while derivation run "
                    f"{active.id!r} is active."
                ),
            )


class _DraftModelTools:
    """Handlers for the 5 model-first design draft MCP tools."""

    def __init__(self, ports: Callable[[], AppPorts]) -> None:
        self._ports = ports

    async def draft_open(self, _caller: Caller, arguments: DraftOpenArguments) -> StructuredResult:
        ports = self._ports()
        repo_id: RepositoryId = arguments.repository
        repo = await ports.repositories.get(repo_id)
        if repo is None:
            raise RepositoryNotFound(repository_id=repo_id)

        if arguments.base == "current":
            published = await ports.models.current(repo_id)
            if published is None:
                raise ModelNotPublished(repository_id=repo_id)
            seed: tuple[SysmlDocument, ...] = tuple(
                doc
                for doc in (*published.documents, *published.texts)
                if not is_seed_excluded(doc.path, DEFAULT_SEED_EXCLUDE)
            )
            base_version_id: ModelVersionId | None = published.version.id
        else:
            seed = _seed_greenfield(repo.name, arguments.parts)
            base_version_id = None

        branch_name = await in_thread(_resolve_git_branch, repo.path)
        draft_id = DesignDraftId(ports.ids.new("draft"))
        draft = await ports.drafts.open_draft(
            repo_id,
            draft_id,
            title=arguments.title,
            seed=seed,
            base_version_id=base_version_id,
            branch_name=branch_name,
        )
        workspace = await ports.drafts.draft_workspace(repo_id, draft.draft_id)
        return StructuredResult(
            DraftOpenOutput(
                draft_id=str(draft.draft_id),
                workspace_path=str(workspace),
                base_version_id=str(draft.base_version_id) if draft.base_version_id else None,
                branch_name=draft.branch_name,
                status=draft.status,
            )
        )

    async def draft_check(
        self, _caller: Caller, arguments: DraftCheckArguments
    ) -> StructuredResult:
        ports = self._ports()
        repo_id: RepositoryId = arguments.repository
        repo = await ports.repositories.get(repo_id)
        if repo is None:
            raise RepositoryNotFound(repository_id=repo_id)

        draft_id = DesignDraftId(arguments.draft_id)
        draft = await ports.drafts.save_draft_snapshot(repo_id, draft_id)
        draft_docs = await ports.drafts.read_draft_documents(
            repo_id, draft_id, base=False, tree=draft.tree
        )
        base_docs = await ports.drafts.read_draft_documents(
            repo_id, draft_id, base=True, tree=draft.base_tree
        )

        draft_sysml, draft_specs = _split_docs(draft_docs)
        base_sysml, base_specs = _split_docs(base_docs)

        facts, sysml_problems = await _parse_facts(ports, draft_sysml)
        model_files = frozenset(doc.path for doc in draft_sysml)
        ids_before = (
            {e.element_id: e.qualified_name for e in facts.elements if e.element_id is not None}
            if facts is not None
            else {}
        )
        raw_problems = exact_checks(
            CheckInput(
                problems=sysml_problems,
                facts=facts,
                kept=frozenset(),
                code=frozenset(),
                tests=frozenset(),
                ids_before=ids_before,
                part=None,
                own_agent_pieces=frozenset(),
                model_files=model_files,
                held=frozenset(),
                documents=tuple(draft_sysml),
            )
        )
        filtered = [p for p in raw_problems if p.code not in SKIPPED_DRAFT_CODES]
        problems = [to_model_problem(p, draft_sysml, facts) for p in filtered]
        if facts is not None:
            problems.extend(_dangling_crossing_problems(facts, draft_sysml))

        spec_reports: list[DraftSpecReportItem] = []
        tlc_violated = 0
        tlc_unchecked = 0
        if arguments.run_tlc:
            spec_reports, spec_problems, tlc_violated, tlc_unchecked = await _check_draft_specs(
                ports, draft_docs, timeout_s=arguments.timeout_s
            )
            problems.extend(spec_problems)

        planned_scope = DraftScope()
        if facts is not None:
            base_facts = await _parse_base_facts(ports, base_sysml)
            diff = pure_draft_diff(
                base_facts, facts, base_texts=base_specs, draft_texts=draft_specs
            )
            planned_scope = diff.scope

        tree_sha = tree_sha256(draft.tree)
        valid = len(problems) == 0 and tlc_violated == 0
        summary_payload = {
            "problems_count": len(problems),
            "tlc_violated": tlc_violated,
            "tlc_unchecked": tlc_unchecked,
        }
        receipt = DraftCheckReceipt(
            tree_sha256=tree_sha,
            valid=valid,
            problems_count=len(problems),
            tlc_violated=tlc_violated,
            tlc_unchecked=tlc_unchecked,
            checked_at=ports.clock.now(),
            summary_json=json.dumps(summary_payload, sort_keys=True),
        )
        await ports.drafts.record_draft_check(
            repo_id, draft_id, receipt=receipt, planned_scope=planned_scope
        )
        return StructuredResult(
            DraftCheckOutput(
                draft_id=str(draft_id),
                valid=valid,
                tree_sha256=tree_sha,
                problems=problems,
                spec_reports=spec_reports,
                tlc_violated=tlc_violated,
                tlc_unchecked=tlc_unchecked,
                planned_scope=_scope_payload(planned_scope),
            )
        )

    async def draft_diff(self, _caller: Caller, arguments: DraftDiffArguments) -> StructuredResult:
        ports = self._ports()
        repo_id: RepositoryId = arguments.repository
        repo = await ports.repositories.get(repo_id)
        if repo is None:
            raise RepositoryNotFound(repository_id=repo_id)

        draft_id = DesignDraftId(arguments.draft_id)
        draft_docs = await ports.drafts.read_draft_documents(repo_id, draft_id, base=False)
        base_docs = await ports.drafts.read_draft_documents(repo_id, draft_id, base=True)

        draft_sysml, draft_specs = _split_docs(draft_docs)
        base_sysml, base_specs = _split_docs(base_docs)

        draft_facts, draft_problems = await _parse_facts(ports, draft_sysml)
        if draft_facts is None:
            first = draft_problems[0].message if draft_problems else "Draft SysML failed to parse."
            raise DraftConflict(
                draft_id=draft_id,
                reason=f"Cannot compute diff while draft SysML has syntax errors: {first}",
            )
        base_facts = await _parse_base_facts(ports, base_sysml)
        diff = pure_draft_diff(
            base_facts, draft_facts, base_texts=base_specs, draft_texts=draft_specs
        )
        tla_delta = TlaPropertyDeltaPayload(
            added=list(diff.tla_properties.added),
            modified=list(diff.tla_properties.modified),
            removed=list(diff.tla_properties.removed),
        )
        return StructuredResult(
            DraftDiffOutput(
                draft_id=str(draft_id),
                parts=_element_delta_payload(diff.parts),
                ports=_element_delta_payload(diff.ports),
                connections=_element_delta_payload(diff.connections),
                actions=_element_delta_payload(diff.actions),
                requirements=_element_delta_payload(diff.requirements),
                verification_cases=_element_delta_payload(diff.verification_cases),
                tla_properties=tla_delta,
                planned=_planned_delta_payload(diff.planned),
                planned_scope=_scope_payload(diff.scope),
            )
        )

    async def draft_approve(
        self, _caller: Caller, arguments: DraftApproveArguments
    ) -> StructuredResult:
        ports = self._ports()
        repo_id: RepositoryId = arguments.repository
        repo = await ports.repositories.get(repo_id)
        if repo is None:
            raise RepositoryNotFound(repository_id=repo_id)

        draft_id = DesignDraftId(arguments.draft_id)
        approved, clean_note = await validate_and_approve_draft(
            ports.drafts,
            repo_id,
            draft_id,
            approved_by="mcp",
            note=arguments.note,
        )
        assert approved.approved_tree_sha is not None
        assert approved.approved_at is not None
        assert approved.approved_by is not None
        return StructuredResult(
            DraftApproveOutput(
                draft_id=str(approved.draft_id),
                status=approved.status,
                approved_tree_sha=approved.approved_tree_sha,
                approved_at=approved.approved_at.isoformat(),
                approved_by=approved.approved_by,
                note=clean_note,
            )
        )

    async def draft_reconcile(
        self, _caller: Caller, arguments: DraftReconcileArguments
    ) -> StructuredResult:
        ports = self._ports()
        repo_id: RepositoryId = arguments.repository
        repo = await ports.repositories.get(repo_id)
        if repo is None:
            raise RepositoryNotFound(repository_id=repo_id)

        draft_id = DesignDraftId(arguments.draft_id)
        if arguments.abandon:
            abandoned = await ports.drafts.abandon_draft(repo_id, draft_id)
            return StructuredResult(
                DraftReconcileOutput(
                    draft_id=str(abandoned.draft_id),
                    status=abandoned.status,
                )
            )

        # Step 1 (outside repo_lock): refuse if any derivation run is active for repository_id.
        await _ensure_no_active_run(ports, repo_id, draft_id)

        # Step 2 (outside repo_lock): crash-recovery retry OR approved + hash verification.
        draft = await ports.drafts.get_draft(repo_id, draft_id)
        if draft is None:
            raise DraftNotFound(repository_id=repo_id, draft_id=draft_id)

        if draft.status == "reconciled":
            published = await ports.models.published_for_run(repo_id, str(draft_id))
            realizations: dict[str, JsonValue] = {}
            code_version = published.version.code_version if published is not None else ""
            if published is not None:
                facts, _ = await _parse_facts(ports, published.documents)
                if facts is not None:
                    verdicts = published_verdicts(published.documents, published.texts)
                    realizations = build_realizations(facts, verdicts)
            committed_draft, committed_ver = await ports.drafts.commit_reconcile(
                repo_id,
                draft_id,
                merged_tree=dict(draft.tree),
                code_version=code_version,
                realizations=realizations,
                checked_version_id=None,
            )
            return StructuredResult(
                DraftReconcileOutput(
                    draft_id=str(committed_draft.draft_id),
                    status=committed_draft.status,
                    model_version_id=str(committed_ver.id),
                    code_version=committed_ver.code_version,
                )
            )

        if draft.status != "approved" or draft.approved_tree_sha is None:
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    f"Draft {draft_id!r} must be approved before reconciling "
                    f"(status={draft.status!r})."
                ),
            )
        current_db_sha = tree_sha256(draft.tree)
        if current_db_sha != draft.approved_tree_sha:
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    "Draft tree changed after approval; re-check and re-approve before reconciling."
                ),
            )
        workspace = await ports.drafts.draft_workspace(repo_id, draft_id)
        if not await in_thread(_workspace_matches_tree, workspace, draft.tree):
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    "Draft workspace was edited after approval; run `draft_check` and re-approve."
                ),
            )

        # Step 3 (outside repo_lock): read published state on disk, check/merge, live index,
        # full conformance + exact_checks, views, add_ids, and realizations.
        repo_root = Path(repo.path)
        if await in_thread(repo_root.is_dir):
            checked_version_id, disk_files = await in_thread(_read_disk_published, repo_root)
        else:
            current_pub = await ports.models.current(repo_id)
            checked_version_id = current_pub.version.id if current_pub else None
            disk_files = (
                {
                    doc.path: doc.text.encode("utf-8")
                    for doc in (*current_pub.documents, *current_pub.texts)
                }
                if current_pub is not None
                else {}
            )

        draft_docs = await ports.drafts.read_draft_documents(
            repo_id, draft_id, base=False, tree=draft.tree
        )
        base_docs = await ports.drafts.read_draft_documents(
            repo_id, draft_id, base=True, tree=draft.base_tree
        )
        draft_files = {doc.path: doc.text.encode("utf-8") for doc in draft_docs}
        disk_tree = {path: hashlib.sha256(data).hexdigest() for path, data in disk_files.items()}

        if checked_version_id != draft.base_version_id:
            theirs = _changed_paths(draft.base_tree, draft.tree)
            ours = {
                p
                for p in _changed_paths(draft.base_tree, disk_tree)
                if not is_seed_excluded(p, DEFAULT_SEED_EXCLUDE)
                or p in draft.tree
                or p in draft.base_tree
            }
            both = sorted(ours & theirs)
            if both:
                raise DraftConflict(
                    draft_id=draft_id,
                    reason=(
                        f"Concurrent model update modified overlapping path(s): {', '.join(both)}"
                    ),
                    paths=tuple(both),
                )
            merged_files = dict(disk_files)
            for path in theirs:
                if path in draft_files:
                    merged_files[path] = draft_files[path]
                else:
                    merged_files.pop(path, None)
            merged_paths = sorted(theirs)
        else:
            merged_files = dict(draft_files)
            merged_paths = sorted(_changed_paths(draft.base_tree, draft.tree))

        candidate_files = {
            path: data
            for path, data in merged_files.items()
            if not is_seed_excluded(path, DEFAULT_SEED_EXCLUDE)
        }
        candidate_sysml = [
            SysmlDocument(path, data.decode("utf-8"))
            for path, data in sorted(candidate_files.items())
            if path.endswith(".sysml")
        ]
        candidate_specs = [
            SysmlDocument(path, data.decode("utf-8"))
            for path, data in sorted(candidate_files.items())
            if path.endswith(SPEC_SUFFIXES)
        ]

        candidate_facts, sysml_problems = await _parse_facts(ports, candidate_sysml)
        if candidate_facts is None:
            detail = sysml_problems[0].message if sysml_problems else "SysML failed to parse."
            raise DraftConflict(
                draft_id=draft_id,
                reason=f"Merged model has SysML parse errors: {detail}",
            )

        planned_unimplemented = [
            f"{el.qualified_name} -> {item.target.strip()} ({item.reason.strip()})"
            for el in sorted(candidate_facts.elements, key=lambda e: e.qualified_name)
            for item in el.planned
        ]
        if planned_unimplemented and not arguments.allow_remaining_planned:
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    "Remaining `@Mage::Planned` elements prevent reconcile unless "
                    f"`allow_remaining_planned=True`: {'; '.join(planned_unimplemented[:5])}"
                ),
            )

        live_index = await ports.runfiles.live_index(repo_id)
        live_graph = await safe_code_graph(ports, live_index)
        if live_index is None or live_graph is None:
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    "Repository live index is missing or unreadable; re-index before reconciling."
                ),
            )

        candidate_published = PublishedModel(
            version=ModelVersion(
                id=ModelVersionId("reconcile-candidate"),
                repository_id=repo_id,
                run_id=str(draft_id),
                pass_name="reconcile",
                code_version=live_index.version_label,
                published_at=ports.clock.now(),
            ),
            documents=tuple(candidate_sysml),
            texts=tuple(candidate_specs),
        )
        all_changed, code_texts, working_digests = await collect_working_tree(
            ports=ports,
            repo_path=repo.path,
            facts=candidate_facts,
            published=candidate_published,
            frozen_index=live_index,
            live_index=live_index,
            frozen_digests=resolve_frozen_digests(live_index),
        )
        conformance_report = await run_pure_conformance(
            ports.runfiles,
            candidate_published,
            facts=candidate_facts,
            changed_files=all_changed,
            texts=code_texts,
            live_index=live_index,
            live_graph=live_graph,
            frozen_graph=live_graph,
            frozen_index=live_index,
            working_digests=working_digests,
            sysml_errors=(),
        )
        skipped_entries = [
            entry for entry in conformance_report.ledger if entry.status == "skipped"
        ]
        if conformance_report.stale or skipped_entries:
            reasons = "; ".join(f"{e.check}: {e.reason}" for e in skipped_entries[:3])
            raise DraftConflict(
                draft_id=draft_id,
                reason=(
                    "Live index is stale or incomplete; re-index repository before reconciling"
                    + (f" ({reasons})" if reasons else ".")
                ),
            )
        if conformance_report.summary_status != "clean" or conformance_report.findings:
            summary = "; ".join(f"{f.code}: {f.message}" for f in conformance_report.findings[:3])
            detail = summary or conformance_report.summary_status
            raise DraftConflict(
                draft_id=draft_id,
                reason=f"Code conformance checks failed: {detail}",
            )

        base_sysml, _ = _split_docs(base_docs)
        base_facts = await _parse_base_facts(ports, base_sysml)
        candidate_qnames = {e.qualified_name for e in candidate_facts.elements}
        ids_before = {
            e.element_id: e.qualified_name
            for e in base_facts.elements
            if e.element_id is not None and e.qualified_name in candidate_qnames
        }

        docs_with_mage = _with_mage_lib(candidate_sysml)
        model_files = frozenset(doc.path for doc in docs_with_mage)
        held = resolve_held("reconcile")
        pairs = await part_pairs(
            ports.runfiles, candidate_facts, model_files, live_index, only=None
        )
        crossings = await part_crossings(
            ports.runfiles, candidate_facts, model_files, live_index, only=None
        )
        untested = live_index.code - live_index.tests
        ways = tuple(
            part_ways(live_graph, owed_files(candidate_facts, part, untested), code_texts, part)
            for part in parts_of_their_own(candidate_facts)
        )
        test_reach = await reach_of_tests(
            ports.runfiles,
            live_index,
            reach_groups(candidate_facts, model_files, live_index.code, live_index.tests),
        )
        raw_exact = exact_checks(
            CheckInput(
                problems=(),
                facts=candidate_facts,
                kept=live_index.kept,
                code=live_index.code,
                tests=live_index.tests,
                ids_before=ids_before,
                part=None,
                own_agent_pieces=frozenset(),
                model_files=model_files,
                pairs=pairs,
                held=held,
                test_reach=test_reach,
                texts=code_texts,
                specifications=None,
                crossings=crossings,
                stated_open=stated_places((spec.path, spec.text) for spec in candidate_specs),
                ways=ways,
                graph=live_graph,
                documents=tuple(docs_with_mage),
            )
        )
        dangling_crossings = _dangling_crossing_problems(candidate_facts, docs_with_mage)
        if raw_exact or dangling_crossings:
            first_msgs = [*(p.message for p in raw_exact), *(p.message for p in dangling_crossings)]
            raise DraftConflict(
                draft_id=draft_id,
                reason=f"Model reconcile checks failed: {'; '.join(first_msgs[:3])}",
            )

        views = views_documents(candidate_facts, docs_with_mage, specs=None)
        has_explicit_mage = MAGE_FILE in candidate_files
        docs_for_ids = [*docs_with_mage, *views]
        identified_docs = await ports.sysml.add_ids(
            docs_for_ids,
            project_id=repo_id,
            new_id=partial(ports.ids.new, "el"),
        )
        final_sysml = [
            doc
            for doc in identified_docs
            if has_explicit_mage or PurePosixPath(doc.path).name != MAGE_FILE
        ]
        final_facts, _ = await _parse_facts(ports, final_sysml)
        verdicts = published_verdicts(final_sysml, candidate_specs)
        realizations = build_realizations(final_facts, verdicts) if final_facts is not None else {}

        final_files: dict[str, bytes] = {
            **{path: data for path, data in candidate_files.items() if not path.endswith(".sysml")},
            **{doc.path: doc.text.encode("utf-8") for doc in final_sysml},
        }
        merged_tree, new_blobs = _encode_files(final_files)

        # Step 4 (inside repo_lock): re-check active runs and commit atomically.
        await _ensure_no_active_run(ports, repo_id, draft_id)
        committed_draft, committed_ver = await ports.drafts.commit_reconcile(
            repo_id,
            draft_id,
            merged_tree=merged_tree,
            new_blobs=new_blobs,
            code_version=live_index.version_label,
            realizations=realizations,
            checked_version_id=checked_version_id,
        )
        return StructuredResult(
            DraftReconcileOutput(
                draft_id=str(committed_draft.draft_id),
                status=committed_draft.status,
                model_version_id=str(committed_ver.id),
                code_version=committed_ver.code_version,
                planned_unimplemented=planned_unimplemented,
                merged_paths=merged_paths,
            )
        )


def draft_model_tools(ports: Callable[[], AppPorts]) -> tuple[Tool, ...]:
    """Build the 5 model-first design draft tools for the user's coding agent."""
    tools = _DraftModelTools(ports)
    return (
        make_model_tool(
            "draft_open",
            DraftOpenArguments,
            "Open a durable model-first design draft workspace from the `'current'` published "
            "model or `'greenfield'` from scratch, capturing git branch and base version.",
            tools.draft_open,
            output_model=DraftOpenOutput,
            annotations=_MUTATING_ANNOTATIONS,
        ),
        make_model_tool(
            "draft_check",
            DraftCheckArguments,
            "Snapshot the draft workspace and run OpenSysML, tie-free structural/form rules, "
            "and optional SANY/TLC checks over `.tla`/`.cfg` specs, persisting the check receipt.",
            tools.draft_check,
            output_model=DraftCheckOutput,
            annotations=_CHECK_ANNOTATIONS,
        ),
        make_model_tool(
            "draft_diff",
            DraftDiffArguments,
            "Compare a draft against its base snapshot across parts, ports, connections, actions, "
            "requirements, verification cases, TLA+ properties, and `@Mage::Planned` scope.",
            tools.draft_diff,
            output_model=DraftDiffOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "draft_approve",
            DraftApproveArguments,
            "Approve a checked draft whose latest snapshot passed validation without TLC "
            "violations, binding the approval to that snapshot hash.",
            tools.draft_approve,
            output_model=DraftApproveOutput,
            annotations=_DESTRUCTIVE_ANNOTATIONS,
        ),
        make_model_tool(
            "draft_reconcile",
            DraftReconcileArguments,
            "Verify an approved draft against a fresh live code index, merge non-overlapping "
            "publications, regenerate views and ids, and publish atomically (or abandon).",
            tools.draft_reconcile,
            output_model=DraftReconcileOutput,
            annotations=_DESTRUCTIVE_ANNOTATIONS,
        ),
    )


__all__ = [
    "CliDraftPreview",
    "DraftApproveArguments",
    "DraftCheckArguments",
    "DraftDiffArguments",
    "DraftOpenArguments",
    "DraftReconcileArguments",
    "approve_draft_for_cli",
    "draft_model_tools",
    "inspect_draft_for_cli",
    "validate_and_approve_draft",
]
