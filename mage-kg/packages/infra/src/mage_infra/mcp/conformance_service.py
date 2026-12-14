"""Service layer for `check_conformance`, `validate_model`, and `check_spec` MCP tools.

All three operations are read-only with respect to repository models and `<repo>/.mage/`.
`validate_model` and `check_spec` are completely stateless draft validators.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import posixpath
import re
import stat
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final, Literal

from mage_core.index.excerpt import FileUnreadable
from mage_core.index.graph import CodeGraph
from mage_core.modelstore import PublishedModel
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.runfiles import FrozenIndex, FrozenIndexMismatchError
from mage_core.specs import SpecConfig, SpecFile, SpecInvalid, SpecRun
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlInvalid, SysmlProblem
from mage_core.usecases import AppPorts, ModelNotPublished
from mage_indexing.graphify_adapter import GraphTooLarge
from mage_modeling.cases import cited_files, part_files, system_of
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.conformance import SPEC_CODE_TIE_CODES, scope_conformance_report
from mage_modeling.conformance import check_conformance as run_pure_conformance
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.patterns import PatternError, matched
from mage_modeling.problems import Problem
from mage_modeling.specs.checked import spec_parts
from mage_modeling.specs.tags import read_tags
from pydantic import BaseModel, ConfigDict, Field, field_validator

from mage_infra.code_graph import (
    dotted,
    load_frozen_digests,
    verify_digest_entry,
    verify_kept_source,
)
from mage_infra.mcp.model_snapshots import model_source_paths
from mage_infra.mcp.schemas import (
    ConformanceFindingItem,
    ConformanceLedgerItem,
    ConformanceReportOutput,
    ModelProblemPayload,
    ModelValidationReportOutput,
    SpecCheckReportOutput,
    SpecProblemPayload,
    SpecVerdictPayload,
    TraceStepPayload,
)

MAX_DRAFT_PAYLOAD_BYTES: Final = 512 * 1024
DEFAULT_SPEC_TIMEOUT_S: Final = 30
MIN_SPEC_TIMEOUT_S: Final = 1
MAX_SPEC_TIMEOUT_S: Final = 120
_MAX_PATH_LEN: Final = 1024

_OPEN_FLAGS: Final = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
_SYSML_PATH_LINE_RE: Final = re.compile(r"^(?P<path>.+):(?P<line>\d+)$")
_CFG_COMMENTS_RE: Final = re.compile(r"\(\*.*?\*\)|\\\*[^\n]*", re.DOTALL)
_CFG_WORD_RE: Final = re.compile(r"\S+")
_CFG_CHECKED_KEYWORDS: Final = frozenset({"INVARIANT", "INVARIANTS", "PROPERTY", "PROPERTIES"})
_CFG_DIRECTIVE_KEYWORDS: Final = frozenset(
    {
        "SPECIFICATION",
        "INIT",
        "NEXT",
        "INVARIANT",
        "INVARIANTS",
        "PROPERTY",
        "PROPERTIES",
        "CONSTANT",
        "CONSTANTS",
        "CONSTRAINT",
        "CONSTRAINTS",
        "ACTION_CONSTRAINT",
        "ACTION_CONSTRAINTS",
        "SYMMETRY",
        "VIEW",
        "ALIAS",
        "POSTCONDITION",
        "CHECK_DEADLOCK",
        "TYPE",
    }
)

_SKIPPED_DRAFT_CODES: Final[frozenset[str]] = frozenset(
    {
        "pattern-matches-nothing",
        "realization-on-usage",
        "realization-outside",
        "test-realized",
        "not-covered",
        "source-missing",
        "statement-unneeded",
        "quote-not-found",
        "quote-unobserved",
        "observation-uncited",
        "case-unobserved",
        "test-untied",
        "test-answered-twice",
        "verification-unbacked",
        "subject-not-reached-most",
        "relation-untied",
        "connection-unbacked",
        "way-in-unmodelled",
        "exit-unanswered",
        "crossing-unanswered",
        "spec-fill-missing",
        "way-in-uncovered",
        "id-written",
        "id-removed",
        "id-moved",
        *SPEC_CODE_TIE_CODES,
    }
)
SKIPPED_DRAFT_CODES: Final[frozenset[str]] = _SKIPPED_DRAFT_CODES


def validate_relative_posix_path(
    raw: str,
    *,
    allowed_suffixes: tuple[str, ...] | None = None,
) -> str:
    """Validate and normalize a relative POSIX path with no traversal or platform escapes."""
    if (
        not raw
        or raw != raw.strip()
        or len(raw) > _MAX_PATH_LEN
        or "\x00" in raw
        or "\\" in raw
        or raw.startswith("/")
        or raw.endswith("/")
        or "//" in raw
    ):
        raise ValueError(f"Invalid relative POSIX path: {raw!r}")
    posix = PurePosixPath(raw)
    if posix.is_absolute() or not posix.parts or ".." in posix.parts or "." in posix.parts:
        raise ValueError(f"Path must be a normalized relative POSIX path without '..': {raw!r}")
    if allowed_suffixes is not None and posix.suffix not in allowed_suffixes:
        expected = ", ".join(allowed_suffixes)
        raise ValueError(f"Path {raw!r} must have one of extensions: {expected}")
    return posixpath.normpath(raw)


def clamp_spec_timeout(timeout_s: int) -> int:
    """Reject boolean timeouts and clamp integers to `1..120` seconds."""
    if isinstance(timeout_s, bool):
        raise ValueError("timeout_s must be an integer, not a boolean.")
    return max(MIN_SPEC_TIMEOUT_S, min(MAX_SPEC_TIMEOUT_S, timeout_s))


class DraftDocument(BaseModel):
    """One in-memory draft SysML document passed to `validate_model`."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Relative POSIX path ending in `.sysml` (no `..` segments).")
    content: str = Field(description="UTF-8 SysML document text.")

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        return validate_relative_posix_path(value, allowed_suffixes=(".sysml",))


class DraftSpecFile(BaseModel):
    """One in-memory TLA+ `.tla` or `.cfg` file passed to `check_spec`."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Relative POSIX path ending in `.tla` or `.cfg` (no `..`).")
    content: str = Field(description="UTF-8 specification or configuration text.")

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        return validate_relative_posix_path(value, allowed_suffixes=(".tla", ".cfg"))


def validate_draft_documents(documents: Sequence[DraftDocument]) -> list[DraftDocument]:
    """Validate non-emptiness, unique paths, and `<= 512 KiB` total content payload."""
    if not documents:
        raise ValueError("At least one SysML document must be provided.")
    _check_unique_paths_and_size(documents, noun="SysML documents", require_unique_names=False)
    return list(documents)


def validate_draft_spec_inputs(
    files: Sequence[DraftSpecFile],
    module: str,
    config: str,
    timeout_s: int,
) -> tuple[list[DraftSpecFile], str, str, int]:
    """Validate spec files, module/config targets, payload size, and timeout."""
    if not files:
        raise ValueError("At least one `.tla` or `.cfg` file must be provided.")
    _check_unique_paths_and_size(files, noun="specification files", require_unique_names=True)
    clean_module = module.strip()
    if not clean_module or "/" in clean_module or "\\" in clean_module:
        raise ValueError(f"Invalid TLA+ module name: {module!r}")
    clean_config = config.strip()
    if not clean_config:
        raise ValueError("Specification config name or path must not be empty.")
    tla_stems = {
        PurePosixPath(f.path).stem for f in files if PurePosixPath(f.path).suffix == ".tla"
    }
    if clean_module not in tla_stems:
        raise ValueError(f"Module {clean_module!r} has no matching `{clean_module}.tla` file.")
    _find_spec_config(files, clean_config)
    return list(files), clean_module, clean_config, clamp_spec_timeout(timeout_s)


def _check_unique_paths_and_size(
    items: Sequence[DraftDocument] | Sequence[DraftSpecFile],
    *,
    noun: str,
    require_unique_names: bool,
) -> None:
    seen_paths: set[str] = set()
    seen_names: set[str] = set()
    total_bytes = 0
    for item in items:
        if item.path in seen_paths:
            raise ValueError(f"Duplicate draft path: {item.path!r}")
        seen_paths.add(item.path)
        if require_unique_names:
            name = PurePosixPath(item.path).name
            if name in seen_names:
                raise ValueError(f"Duplicate draft filename: {name!r}")
            seen_names.add(name)
        total_bytes += len(item.content.encode("utf-8"))
        if total_bytes > MAX_DRAFT_PAYLOAD_BYTES:
            raise ValueError(
                f"Total payload for draft {noun} exceeds the {MAX_DRAFT_PAYLOAD_BYTES} byte limit."
            )


def _find_spec_config(
    files: Sequence[DraftSpecFile], config: str
) -> tuple[list[SpecFile], SpecConfig]:
    tla_files: list[SpecFile] = []
    cfg_files: list[DraftSpecFile] = []
    for file in files:
        if PurePosixPath(file.path).suffix == ".cfg":
            cfg_files.append(file)
        else:
            tla_files.append(SysmlDocument(file.path, file.content))

    normalized_cfg = config.removesuffix(".cfg")
    matches = [
        cfg
        for cfg in cfg_files
        if cfg.path == config
        or PurePosixPath(cfg.path).name == config
        or PurePosixPath(cfg.path).stem == normalized_cfg
    ]
    if not matches:
        raise ValueError(f"Config {config!r} was not found among the supplied `.cfg` files.")
    if len(matches) > 1:
        raise ValueError(f"Config {config!r} matched multiple supplied `.cfg` files.")
    chosen = matches[0]
    return tla_files, SpecConfig(PurePosixPath(chosen.path).stem, chosen.content)


def _extract_checked_properties(cfg_text: str) -> list[str]:
    cleaned = _CFG_COMMENTS_RE.sub(" ", cfg_text)
    names: list[str] = []
    seen: set[str] = set()
    collecting = False
    for token in _CFG_WORD_RE.findall(cleaned):
        if token in _CFG_DIRECTIVE_KEYWORDS:
            collecting = token in _CFG_CHECKED_KEYWORDS
        elif collecting and token not in seen:
            seen.add(token)
            names.append(token)
    return names


async def check_conformance(
    ports: AppPorts,
    repository_id: RepositoryId,
    paths: Sequence[str] | None = None,
) -> ConformanceReportOutput:
    """Check working-tree code conformance against the repository's currently published model."""
    repo = await ports.repositories.get(repository_id)
    if repo is None:
        raise RepositoryNotFound(repository_id=repository_id)
    published = await ports.models.current(repository_id)
    if published is None:
        raise ModelNotPublished(repository_id=repository_id)

    path_filters = (
        tuple(validate_relative_posix_path(raw) for raw in paths) if paths is not None else None
    )

    facts: ModelFacts | None = None
    sysml_errors: tuple[SysmlProblem, ...] = ()
    try:
        facts = await ports.sysml.facts(published.documents)
    except SysmlInvalid as exc:
        sysml_errors = exc.problems

    frozen_index = await _safe_frozen_index(ports, repository_id, published)
    frozen_graph = await _safe_code_graph(ports, frozen_index)
    live_index = await ports.runfiles.live_index(repository_id)
    live_graph = await _safe_code_graph(ports, live_index)

    frozen_digests = _resolve_frozen_digests(frozen_index)
    all_changed, texts, working_digests = await _collect_working_tree(
        ports=ports,
        repo_path=repo.path,
        facts=facts,
        published=published,
        frozen_index=frozen_index,
        live_index=live_index,
        frozen_digests=frozen_digests,
        path_filters=path_filters or (),
    )
    filtered_changed = (
        tuple(p for p in all_changed if _matches_path_filter(p, path_filters))
        if path_filters is not None
        else all_changed
    )

    report = await run_pure_conformance(
        ports.runfiles,
        published,
        facts=facts,
        changed_files=filtered_changed,
        texts=texts,
        live_index=live_index,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
        frozen_index=frozen_index,
        working_digests=working_digests,
        sysml_errors=sysml_errors,
    )
    if path_filters is not None:
        owned_part_files = _part_file_map(
            facts=facts,
            published=published,
            live_index=live_index,
            frozen_index=frozen_index,
            all_changed=all_changed,
            path_filters=path_filters,
        )
        report = scope_conformance_report(
            report,
            paths=path_filters,
            part_files=owned_part_files,
        )
    return ConformanceReportOutput(
        model_version_id=str(report.model_version_id),
        code_version=report.code_version,
        stale=report.stale,
        summary_status=report.summary_status,
        changed_files=list(report.changed_files),
        ledger=[
            ConformanceLedgerItem(
                check=entry.check,
                status=entry.status,
                reason=entry.reason,
            )
            for entry in report.ledger
        ],
        findings=[
            ConformanceFindingItem(
                code=finding.code,
                part=finding.part,
                path=finding.path,
                message=finding.message,
                affected_requirements=list(finding.affected_requirements),
                affected_cases=list(finding.affected_cases),
                affected_specs=list(finding.affected_specs),
            )
            for finding in report.findings
        ],
        drifted_parts=list(report.drifted_parts),
        untrusted_repo_text=report.untrusted_repo_text,
    )


async def _safe_frozen_index(
    ports: AppPorts,
    repository_id: RepositoryId,
    published: PublishedModel,
) -> FrozenIndex | None:
    try:
        return await ports.runfiles.frozen(repository_id, published.version.run_id)
    except FrozenIndexMismatchError, OSError:
        return None


async def _safe_code_graph(ports: AppPorts, index: FrozenIndex | None) -> CodeGraph | None:
    if index is None:
        return None
    try:
        return await ports.runfiles.code_graph(index)
    except OSError, GraphTooLarge, ValueError, KeyError, TypeError:
        return None


def _resolve_frozen_digests(frozen_index: FrozenIndex | None) -> Mapping[str, str] | None:
    if frozen_index is None:
        return None
    if frozen_index.digests is not None:
        return frozen_index.digests
    return load_frozen_digests(frozen_index.graph_file)


def _part_file_map(
    *,
    facts: ModelFacts | None,
    published: PublishedModel,
    live_index: FrozenIndex | None,
    frozen_index: FrozenIndex | None,
    all_changed: Sequence[str],
    path_filters: Sequence[str],
) -> dict[str, set[str]]:
    """Collect known code, test, and Fill paths owned by each modeled part for path scoping."""
    if facts is None:
        return {}
    model_files = frozenset(doc.path for doc in published.documents)
    known_tests: frozenset[str] = (
        live_index.tests if live_index is not None else frozenset[str]()
    ) | (frozen_index.tests if frozen_index is not None else frozenset[str]())
    known_code: frozenset[str] = (
        (live_index.code if live_index is not None else frozenset[str]())
        | (frozen_index.code if frozen_index is not None else frozenset[str]())
        | frozenset(all_changed)
        | frozenset(path_filters)
    ) - known_tests

    mapped: dict[str, set[str]] = {
        part: set(files)
        for part, files in part_files(facts, model_files, known_code, known_tests).items()
    }

    system = system_of(model_files)
    root_part = f"{system}::{system}" if system is not None else None
    for element in facts.elements:
        if (
            element.kind == "part def"
            and element.qualified_name != root_part
            and element.qualified_name not in mapped
        ):
            for pattern in element.realizations:
                try:
                    found = matched(pattern, known_code)
                except PatternError:
                    continue
                if found:
                    mapped.setdefault(element.qualified_name, set()).update(found)

    performers_by_action: dict[str, set[str]] = {}
    for perf in facts.performs:
        if perf.action is not None and perf.performer != root_part:
            performers_by_action.setdefault(perf.action, set()).add(perf.performer)
    for way in facts.way_ins:
        if way.path:
            for performer in performers_by_action.get(way.owner, ()):
                mapped.setdefault(performer, set()).add(way.path)

    verif_subjects = {
        case.qualified_name: case.subject
        for case in facts.cases
        if case.kind == "verification" and case.subject and case.subject != root_part
    }
    for element in facts.elements:
        if element.kind == "verification def":
            subject = verif_subjects.get(element.qualified_name)
            if subject is not None:
                for pattern in element.realizations:
                    try:
                        found = matched(pattern, known_tests)
                    except PatternError:
                        continue
                    if found:
                        mapped.setdefault(subject, set()).update(found)

    texts_by_path = {spec_file.path: spec_file.text for spec_file in published.texts}
    for part, _module, fill_path in spec_parts(published.texts, facts):
        entries = mapped.setdefault(part, set())
        entries.add(fill_path)
        fill_text = texts_by_path.get(fill_path)
        if fill_text is not None:
            tags = read_tags(fill_text, fill_path)
            for ties in tags.code.values():
                entries.update(tie.path for tie in ties if tie.path)
            entries.update(outcome.path for outcome in tags.tests if outcome.path)
            entries.update(tie.path for tie, _reason in tags.exit_not_modelled if tie.path)

    return mapped


def _resolve_regular_file(repo_root: Path, rel_path: str) -> Path | None:
    """Resolve `rel_path` strictly inside `repo_root` when it is a regular non-symlink file."""
    if not rel_path or "\x00" in rel_path or PurePosixPath(rel_path).is_absolute():
        return None
    normal = posixpath.normpath(rel_path)
    if normal in (".", "..") or normal.startswith("../"):
        return None
    try:
        root_real = Path(os.path.realpath(repo_root))
        raw_candidate = root_real / normal
        if stat.S_ISLNK(os.lstat(raw_candidate).st_mode):
            return None
        candidate = Path(os.path.realpath(raw_candidate))
    except OSError, RuntimeError, ValueError:
        return None
    if not candidate.is_relative_to(root_real) or candidate == root_real:
        return None
    try:
        st = os.lstat(candidate)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return candidate


def _is_newer_than_graph(full_path: Path, graph_file: Path) -> bool:
    """Return True if `full_path` is newer than `graph_file` (or `graph_file` is missing)."""
    try:
        file_stat = full_path.stat()
    except OSError:
        return False
    try:
        graph_stat = graph_file.stat()
    except OSError:
        return True
    return file_stat.st_mtime_ns > graph_stat.st_mtime_ns


def _matches_path_filter(path: str, filters: Sequence[str]) -> bool:
    return any(path == filt or path.startswith(f"{filt}/") for filt in filters)


def _read_confined_bytes(repo_root: Path, rel_path: str) -> bytes | None:
    if not rel_path or "\x00" in rel_path or PurePosixPath(rel_path).is_absolute():
        return None
    normal = posixpath.normpath(rel_path)
    if normal in (".", "..") or normal.startswith("../"):
        return None
    try:
        root_real = Path(os.path.realpath(repo_root))
        candidate = Path(os.path.realpath(root_real / normal))
    except OSError, RuntimeError, ValueError:
        return None
    if not candidate.is_relative_to(root_real) or candidate == root_real:
        return None
    try:
        fd = os.open(candidate, _OPEN_FLAGS)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None
    try:
        handle = os.fdopen(fd, "rb")
    except OSError:
        os.close(fd)
        return None
    with handle:
        try:
            return handle.read()
        except OSError:
            return None


def _apply_working_file(
    path: str,
    *,
    in_frozen_kept: bool,
    in_live_kept: bool,
    is_unindexed_filter: bool = False,
    has_frozen_index: bool,
    frozen_digests: Mapping[str, str] | None,
    verified_status: str | None,
    verified_text: str | None,
    read_live: Callable[[], tuple[str, str] | None],
    changed: list[str],
    texts: dict[str, str],
    working_digests: dict[str, str],
) -> None:
    if in_frozen_kept:
        if verified_status == "ok" and verified_text is not None:
            texts[path] = verified_text
            if frozen_digests is not None and path in frozen_digests:
                working_digests[path] = frozen_digests[path]
            return
        if verified_status == "source_changed":
            changed.append(path)
            live = read_live()
            if live is not None:
                texts[path], working_digests[path] = live
            return
        live = read_live()
        if live is None:
            if frozen_digests is not None and path in frozen_digests:
                changed.append(path)
            return
        text, digest = live
        texts[path] = text
        working_digests[path] = digest
        if frozen_digests is not None and path in frozen_digests and digest != frozen_digests[path]:
            changed.append(path)
        return

    live = read_live()
    if live is not None:
        texts[path], working_digests[path] = live
        if (has_frozen_index and in_live_kept) or is_unindexed_filter:
            changed.append(path)


def _decode_bytes(raw: bytes | None) -> tuple[str, str] | None:
    if raw is None:
        return None
    return raw.decode("utf-8", errors="replace"), hashlib.sha256(raw).hexdigest()


def _collect_disk_working_tree(
    repo_root: Path,
    candidates: Iterable[str],
    frozen_kept: frozenset[str],
    live_kept: frozenset[str],
    frozen_index: FrozenIndex | None,
    frozen_digests: Mapping[str, str] | None,
    live_index: FrozenIndex | None = None,
    path_filters: Sequence[str] = (),
) -> tuple[tuple[str, ...], dict[str, str], dict[str, str]]:
    changed: list[str] = []
    texts: dict[str, str] = {}
    working_digests: dict[str, str] = {}
    base_candidates = set(candidates)
    extra_candidates: set[str] = set()
    for raw_filter in path_filters:
        if raw_filter in base_candidates or dotted(raw_filter):
            continue
        resolved = _resolve_regular_file(repo_root, raw_filter)
        if resolved is None:
            continue
        if (
            live_index is None
            or raw_filter in live_kept
            or _is_newer_than_graph(resolved, live_index.graph_file)
        ):
            extra_candidates.add(raw_filter)

    for path in sorted(base_candidates | extra_candidates):
        in_frozen = path in frozen_kept
        verified_status: str | None = None
        verified_text: str | None = None
        if in_frozen:
            checked = (
                verify_digest_entry(repo_root, frozen_digests, path)
                if dotted(path)
                else verify_kept_source(repo_root, frozen_kept, frozen_digests, path)
            )
            verified_status = checked.status
            verified_text = checked.text
        _apply_working_file(
            path,
            in_frozen_kept=in_frozen,
            in_live_kept=path in live_kept,
            is_unindexed_filter=path in extra_candidates,
            has_frozen_index=frozen_index is not None,
            frozen_digests=frozen_digests,
            verified_status=verified_status,
            verified_text=verified_text,
            read_live=lambda p=path: _decode_bytes(_read_confined_bytes(repo_root, p)),
            changed=changed,
            texts=texts,
            working_digests=working_digests,
        )

    return tuple(sorted(set(changed))), texts, working_digests


async def _collect_working_tree(
    *,
    ports: AppPorts,
    repo_path: str,
    facts: ModelFacts | None,
    published: PublishedModel,
    frozen_index: FrozenIndex | None,
    live_index: FrozenIndex | None,
    frozen_digests: Mapping[str, str] | None,
    path_filters: Sequence[str] = (),
) -> tuple[tuple[str, ...], dict[str, str], dict[str, str]]:
    frozen_kept: frozenset[str] = (
        frozenset(frozen_index.kept) if frozen_index is not None else frozenset()
    )
    live_kept: frozenset[str] = (
        frozenset(live_index.kept) if live_index is not None else frozenset()
    )
    model_paths: set[str] = set()
    if facts is not None:
        model_paths |= model_source_paths(facts, published.texts)
        model_paths |= cited_files(facts, live_kept or frozen_kept)
    candidates = sorted(frozen_kept | live_kept | model_paths)

    repo_root = Path(repo_path)
    if await asyncio.to_thread(repo_root.is_dir):
        return await asyncio.to_thread(
            _collect_disk_working_tree,
            repo_root,
            candidates,
            frozen_kept,
            live_kept,
            frozen_index,
            frozen_digests,
            live_index,
            path_filters,
        )

    base_candidates = set(candidates)
    extra_candidates: set[str] = (
        {raw for raw in path_filters if raw not in base_candidates and not dotted(raw)}
        if live_index is None
        else set()
    )
    changed: list[str] = []
    texts: dict[str, str] = {}
    working_digests: dict[str, str] = {}
    for path in sorted(base_candidates | extra_candidates):
        in_frozen = path in frozen_kept
        verified_status: str | None = None
        verified_text: str | None = None
        if in_frozen:
            verified = await ports.files.read_verified(repo_path, path, frozen_digests)
            verified_status = verified.status
            verified_text = verified.text
        live_entry: tuple[str, str] | None = None
        if not (in_frozen and verified_status == "ok" and verified_text is not None):
            try:
                live_text = await ports.files.read_text(repo_path, path)
            except FileUnreadable:
                live_entry = None
            else:
                live_entry = (live_text, hashlib.sha256(live_text.encode("utf-8")).hexdigest())
        _apply_working_file(
            path,
            in_frozen_kept=in_frozen,
            in_live_kept=path in live_kept,
            is_unindexed_filter=path in extra_candidates,
            has_frozen_index=frozen_index is not None,
            frozen_digests=frozen_digests,
            verified_status=verified_status,
            verified_text=verified_text,
            read_live=lambda entry=live_entry: entry,
            changed=changed,
            texts=texts,
            working_digests=working_digests,
        )

    return tuple(sorted(set(changed))), texts, working_digests


async def validate_model(
    ports: AppPorts,
    documents: Sequence[DraftDocument],
) -> ModelValidationReportOutput:
    """Statelessly validate in-memory draft SysML documents without touching repo or `.mage/`."""
    validated = validate_draft_documents(documents)
    sysml_docs: list[SysmlDocument] = [SysmlDocument(doc.path, doc.content) for doc in validated]
    has_mage_lib = any(
        doc.path == MAGE_FILE or PurePosixPath(doc.path).name == MAGE_FILE for doc in sysml_docs
    )
    if not has_mage_lib:
        sysml_docs = [SysmlDocument(MAGE_FILE, MAGE_SYSML), *sysml_docs]

    sysml_problems = await ports.sysml.check(sysml_docs)
    facts: ModelFacts | None = None
    if not sysml_problems:
        try:
            facts = await ports.sysml.facts(sysml_docs)
        except SysmlInvalid as exc:
            sysml_problems = exc.problems

    model_files = frozenset(doc.path for doc in validated)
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
            documents=tuple(sysml_docs),
        )
    )
    filtered = [p for p in raw_problems if p.code not in _SKIPPED_DRAFT_CODES]
    payloads = [_to_model_problem(p, validated, facts) for p in filtered]
    return ModelValidationReportOutput(valid=not payloads, problems=payloads)


def to_model_problem(
    problem: Problem,
    documents: Sequence[DraftDocument] | Sequence[SysmlDocument],
    facts: ModelFacts | None,
) -> ModelProblemPayload:
    fallback_path = documents[0].path if documents else "model.sysml"
    doc_paths = {d.path for d in documents}
    element_docs: dict[str, str] = {}
    if facts is not None:
        element_docs = {e.qualified_name: e.document for e in facts.elements}
        element_docs.update({c.qualified_name: c.document for c in facts.cases})

    where = problem.where
    path = fallback_path
    line = 1
    if where in doc_paths:
        path = where
    elif where in element_docs:
        path = element_docs[where]
    elif where.endswith(".sysml"):
        path = where
    else:
        match = _SYSML_PATH_LINE_RE.match(where)
        if match is not None and not match.group("path").endswith(":"):
            path = match.group("path")
            line = int(match.group("line"))
    return ModelProblemPayload(
        code=problem.code,
        path=path,
        line=line,
        message=problem.message,
    )


_to_model_problem = to_model_problem


async def check_spec(
    ports: AppPorts,
    files: Sequence[DraftSpecFile],
    module: str,
    config: str,
    timeout_s: int = DEFAULT_SPEC_TIMEOUT_S,
) -> SpecCheckReportOutput:
    """Statelessly parse and model-check in-memory TLA+ `.tla`/`.cfg` files via `AppPorts.specs`."""
    validated_files, clean_module, clean_config, clamped_timeout = validate_draft_spec_inputs(
        files, module, config, timeout_s
    )
    tla_files, spec_config = _find_spec_config(validated_files, clean_config)
    try:
        await ports.specs.read(tla_files, clean_module)
    except SpecInvalid as exc:
        return SpecCheckReportOutput(
            sany_valid=False,
            sany_problems=[
                SpecProblemPayload(path=p.path, line=p.line, message=p.message)
                for p in exc.problems
            ],
            verdicts=[],
            timed_out=False,
        )

    run = await ports.specs.check(
        tla_files,
        clean_module,
        spec_config,
        deadline_s=float(clamped_timeout),
    )
    return _spec_run_to_report(run, spec_config)


def _spec_run_to_report(run: SpecRun, spec_config: SpecConfig) -> SpecCheckReportOutput:
    declared = _extract_checked_properties(spec_config.text)
    trace_steps = [
        TraceStepPayload(action=step.action, state=dict(step.state)) for step in run.trace
    ]

    if run.outcome == "incomplete":
        targets = declared or ["specification"]
        verdicts = [
            SpecVerdictPayload(
                property=prop,
                config=run.config,
                result="unchecked",
                states=run.states,
                reason=run.message or "stopped at the deadline",
                trace=[],
            )
            for prop in targets
        ]
        return SpecCheckReportOutput(
            sany_valid=True,
            sany_problems=[],
            verdicts=verdicts,
            timed_out=True,
        )

    if run.outcome == "holds":
        if not declared:
            verdicts = [
                SpecVerdictPayload(
                    property="specification",
                    config=run.config,
                    result="unchecked",
                    states=run.states,
                    reason=(
                        "no INVARIANT or PROPERTY declared in .cfg; "
                        "deadlock checking disabled (-deadlock)"
                    ),
                    trace=[],
                )
            ]
        else:
            verdicts = [
                SpecVerdictPayload(
                    property=prop,
                    config=run.config,
                    result="hold",
                    states=run.states,
                    reason=None,
                    trace=[],
                )
                for prop in declared
            ]
        return SpecCheckReportOutput(
            sany_valid=True,
            sany_problems=[],
            verdicts=verdicts,
            timed_out=False,
        )

    if run.outcome == "violated":
        violated_names = [part.strip() for part in (run.violated or "").split(",") if part.strip()]
        if not violated_names:
            violated_names = ["specification"]
        violated_set = set(violated_names)
        verdicts: list[SpecVerdictPayload] = [
            SpecVerdictPayload(
                property=name,
                config=run.config,
                result="violated",
                states=run.states,
                reason=run.message or None,
                trace=trace_steps,
            )
            for name in violated_names
        ]
        for prop in declared:
            if prop not in violated_set:
                verdicts.append(
                    SpecVerdictPayload(
                        property=prop,
                        config=run.config,
                        result="unchecked",
                        states=run.states,
                        reason=f"Not checked after violation of {', '.join(violated_names)}",
                        trace=[],
                    )
                )
        return SpecCheckReportOutput(
            sany_valid=True,
            sany_problems=[],
            verdicts=verdicts,
            timed_out=False,
        )

    error_trace = [
        TraceStepPayload(action=step.action, state=dict(step.state)) for step in run.error_trace
    ]
    targets = declared or ["specification"]
    error_reason = run.message or "TLC ended with an error"
    result_value: Literal["hold", "violated", "unchecked"] = "unchecked"
    return SpecCheckReportOutput(
        sany_valid=True,
        sany_problems=[],
        verdicts=[
            SpecVerdictPayload(
                property=prop,
                config=run.config,
                result=result_value,
                states=run.states,
                reason=error_reason,
                trace=error_trace,
            )
            for prop in targets
        ],
        timed_out=False,
    )


collect_working_tree = _collect_working_tree
safe_code_graph = _safe_code_graph
resolve_frozen_digests = _resolve_frozen_digests
extract_checked_properties = _extract_checked_properties
spec_run_to_report = _spec_run_to_report
