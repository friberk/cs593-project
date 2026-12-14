"""Direct `<repo>/.mage/` state loading, ACP bypass detection, and profile resolution."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, cast
from urllib.parse import quote

from mage_infra.fs.layout import RepoMageLayout
from mage_modeling.patterns import PatternError, matched

from mage_engine.hooks.receipts import SessionReceipt
from mage_engine.runtime.paths import EnginePaths

HookProfile = Literal["off", "advisory", "guided", "strict"]
DraftLifecycleStatus = Literal["drafting", "approved"]
_PROFILE_BY_NAME: Mapping[str, HookProfile] = {
    "off": "off",
    "advisory": "advisory",
    "guided": "guided",
    "strict": "strict",
}
_SQLITE_BUSY_TIMEOUT_MS = 200
_DRAFT_FILE_SUFFIXES: frozenset[str] = frozenset({".sysml", ".tla", ".cfg"})
_CODE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".pyi",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".kts",
        ".cs",
        ".c",
        ".cc",
        ".cpp",
        ".cxx",
        ".h",
        ".hh",
        ".hpp",
        ".rb",
        ".php",
        ".swift",
        ".scala",
        ".ex",
        ".exs",
        ".sh",
        ".bash",
        ".zsh",
        ".sql",
        ".lua",
        ".r",
        ".jl",
        ".dart",
        ".zig",
        ".nim",
        ".hs",
        ".ml",
        ".mli",
        ".clj",
        ".cljs",
        ".vue",
        ".svelte",
        ".astro",
    }
)


@dataclass(frozen=True)
class DraftCheckSummary:
    """Summary of the latest `draft_check` record stored on a design draft."""

    tree_sha256: str
    valid: bool
    problems_count: int
    tlc_violated: int
    tlc_unchecked: int


@dataclass(frozen=True)
class DraftScopeSummary:
    """Planned repository target scope stored on a design draft."""

    added_targets: tuple[str, ...] = ()
    modified_targets: tuple[str, ...] = ()
    removed_targets: tuple[str, ...] = ()
    touched_parts: tuple[str, ...] = ()

    @property
    def all_targets(self) -> tuple[str, ...]:
        seen: list[str] = []
        for item in (*self.added_targets, *self.modified_targets, *self.removed_targets):
            if item and item not in seen:
                seen.append(item)
        return tuple(seen)

    @property
    def is_empty(self) -> bool:
        return not (self.added_targets or self.modified_targets or self.removed_targets)


@dataclass(frozen=True)
class ActiveDraftSummary:
    """Read-only summary of an active (`drafting` or `approved`) `design_drafts` row."""

    draft_id: str
    title: str
    status: DraftLifecycleStatus
    branch_name: str | None
    tree_sha256: str
    planned_scope: DraftScopeSummary
    approved_tree_sha: str | None
    last_check: DraftCheckSummary | None
    workspace_segment: str


@dataclass(frozen=True)
class DraftResolution:
    """Resolved active draft binding for the current hook invocation."""

    bound: ActiveDraftSummary | None
    active: tuple[ActiveDraftSummary, ...]
    branch_name: str | None = None


@dataclass(frozen=True)
class PartRealization:
    """Precomputed part ownership and verification metadata from `realizations.json`."""

    name: str
    patterns: tuple[str, ...]
    requirements_count: int
    verification_cases: tuple[str, ...]
    violated_verdicts: tuple[str, ...]


@dataclass(frozen=True)
class RepoHookState:
    """Snapshot of `<repo>/.mage/` artifacts read directly with zero daemon/HTTP calls."""

    repo_root: Path
    meta_version_id: str | None
    meta_code_version: str | None
    index_version_label: str | None
    realizations_available: bool
    parts: Mapping[str, PartRealization]
    manifest_code_files: frozenset[str]
    active_drafts: tuple[ActiveDraftSummary, ...] = ()

    @property
    def is_stale(self) -> bool:
        return (
            self.index_version_label is not None
            and self.meta_code_version is not None
            and self.index_version_label != self.meta_code_version
        )

    @property
    def is_index_unavailable(self) -> bool:
        return self.index_version_label is None


def resolve_data_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Resolve MAGE's data directory (`prod` `~/.mage` unless `MAGE_DATA_DIR` is set)."""
    env = os.environ if environ is None else environ
    override = env.get("MAGE_DATA_DIR", "").strip()
    return EnginePaths.resolve("prod", None, Path(override) if override else None).data_dir


def resolve_profile(environ: Mapping[str, str] | None = None) -> HookProfile:
    """Resolve hook profile (`MAGE_HOOK_PROFILE` -> `CLAUDE_PLUGIN_OPTION_HOOK_PROFILE`
    -> guided). Supports `off`, `advisory`, `guided`, and `strict`."""
    env = os.environ if environ is None else environ
    for key in ("MAGE_HOOK_PROFILE", "CLAUDE_PLUGIN_OPTION_HOOK_PROFILE"):
        raw = env.get(key, "").strip().lower()
        if raw in _PROFILE_BY_NAME:
            return _PROFILE_BY_NAME[raw]
        if raw:
            return "guided"
    return "guided"


def is_acp_session(cwd: Path, data_dir: Path, environ: Mapping[str, str] | None = None) -> bool:
    """Return True when running inside MAGE's own ACP derivation session."""
    env = os.environ if environ is None else environ
    if env.get("MAGE_INTERNAL_SESSION") == "1":
        return True
    try:
        resolved_cwd = cwd.resolve()
    except OSError:
        resolved_cwd = cwd.absolute()
    for base in _mage_base_candidates(data_dir):
        if resolved_cwd.is_relative_to(base):
            rel = resolved_cwd.relative_to(base)
            if "work" in rel.parts:
                return True
    return False


def find_repo_root(cwd: Path, data_dir: Path) -> Path | None:
    """Locate the enclosing repository holding `<repo>/.mage/`, never mistaking `~/.mage/`."""
    try:
        resolved_cwd = cwd.resolve()
    except OSError:
        resolved_cwd = cwd.absolute()
    forbidden_roots = set(_mage_base_candidates(data_dir))
    home_resolved = _safe_resolve(Path.home())

    for candidate in (resolved_cwd, *resolved_cwd.parents):
        if candidate == home_resolved:
            continue
        mage_dir = candidate / ".mage"
        if _safe_resolve(mage_dir) in forbidden_roots:
            continue
        if mage_dir.is_dir():
            return candidate
        if (candidate / ".git").exists():
            return None
    return None


def is_mage_internal_path(target: Path, *, repo_root: Path | None, data_dir: Path) -> bool:
    """Return True if `target` resolves inside a repository `<repo>/.mage/` folder."""
    resolved_target = _safe_resolve(target)
    if repo_root is not None:
        mage_root = _safe_resolve(RepoMageLayout(repo_root).root)
        if resolved_target == mage_root or resolved_target.is_relative_to(mage_root):
            return True

    forbidden_roots = set(_mage_base_candidates(data_dir))
    for ancestor in (resolved_target, *resolved_target.parents):
        if (
            ancestor.name == ".mage"
            and _safe_resolve(ancestor) not in forbidden_roots
            and ancestor.is_dir()
        ):
            return True
    return False


def normalize_repo_path(raw_target: str, *, cwd: Path, repo_root: Path) -> str | None:
    """Normalize a path string relative to `repo_root` in POSIX form, or None if outside."""
    cleaned = raw_target.strip()
    if not cleaned:
        return None
    candidate = Path(cleaned)
    joined = candidate if candidate.is_absolute() else cwd / candidate
    resolved_repo = _safe_resolve(repo_root)
    resolved_target = _safe_resolve(joined)
    if resolved_target == resolved_repo:
        return "."
    if not resolved_target.is_relative_to(resolved_repo):
        return None
    return resolved_target.relative_to(resolved_repo).as_posix()


def load_repo_state(
    repo_root: Path,
    *,
    on_draft_error: Callable[[str], None] | None = None,
) -> RepoHookState:
    """Read `<repo>/.mage/` metadata, realizations, index, and active drafts read-only."""
    layout = RepoMageLayout(repo_root)
    meta = _read_json_dict(layout.meta)
    meta_version_id = _non_empty_str(meta.get("id")) if meta is not None else None
    meta_code_version = _non_empty_str(meta.get("code_version")) if meta is not None else None

    index_data = _read_json_dict(layout.record)
    index_version_label = (
        _non_empty_str(index_data.get("version_label")) if index_data is not None else None
    )

    realizations_available, parts = _load_realizations(layout.realizations, meta_version_id)
    manifest_code_files = _load_manifest_files(layout.manifest, repo_root)
    active_drafts = load_active_drafts(layout.history, on_error=on_draft_error)

    return RepoHookState(
        repo_root=repo_root,
        meta_version_id=meta_version_id,
        meta_code_version=meta_code_version,
        index_version_label=index_version_label,
        realizations_available=realizations_available,
        parts=parts,
        manifest_code_files=manifest_code_files,
        active_drafts=active_drafts,
    )


def draft_workspace_segment(draft_id: str) -> str:
    """Deterministic draft workspace directory name matching `SqliteModelStore._segment`."""
    quoted = quote(draft_id, safe="@")
    if quoted.startswith("."):
        return "%2E" + quoted[1:]
    return quoted or "%"


def effective_draft_status(
    draft: ActiveDraftSummary,
    *,
    repo_root: Path,
    data_dir: Path,
) -> DraftLifecycleStatus:
    """Return `'drafting'` if an `'approved'` draft lacks or mismatches `approved_tree_sha`."""
    if draft.status != "approved":
        return draft.status
    if draft.approved_tree_sha is None or draft.tree_sha256 != draft.approved_tree_sha:
        return "drafting"
    workspace = _locate_draft_workspace(draft, repo_root=repo_root, data_dir=data_dir)
    if workspace is not None:
        if workspace.is_symlink() or not workspace.is_dir():
            return "drafting"
        workspace_sha = _workspace_tree_sha256(workspace)
        if workspace_sha is None or workspace_sha != draft.approved_tree_sha:
            return "drafting"
    return "approved"


def _locate_draft_workspace(
    draft: ActiveDraftSummary, *, repo_root: Path, data_dir: Path
) -> Path | None:
    canonical_repo = os.path.realpath(repo_root)
    for base in _mage_base_candidates(data_dir):
        engine_db = base / "mage.sqlite3"
        if not engine_db.is_file() or engine_db.is_symlink():
            continue
        uri = f"{_safe_resolve(engine_db).as_uri()}?mode=ro"
        rows: list[tuple[object, object]] = []
        try:
            with contextlib.closing(
                sqlite3.connect(uri, uri=True, timeout=_SQLITE_BUSY_TIMEOUT_MS / 1000.0)
            ) as conn:
                conn.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
                rows = conn.execute("SELECT id, path FROM repositories").fetchall()
        except sqlite3.Error:
            rows = []
        for rid, rpath in rows:
            if (
                isinstance(rid, str)
                and rid
                and isinstance(rpath, str)
                and os.path.realpath(rpath) == canonical_repo
            ):
                candidate = base / "work" / rid / "drafts" / draft.workspace_segment
                if candidate.exists() or candidate.is_symlink():
                    return candidate
                return None

    matches: list[Path] = []
    for base in _mage_base_candidates(data_dir):
        work_root = base / "work"
        if not work_root.is_dir() or work_root.is_symlink():
            continue
        try:
            entries = sorted(work_root.iterdir())
        except OSError:
            continue
        for repo_dir in entries:
            if not repo_dir.is_dir() or repo_dir.is_symlink():
                continue
            candidate = repo_dir / "drafts" / draft.workspace_segment
            if candidate.is_dir() and not candidate.is_symlink():
                matches.append(candidate)
    return matches[0] if len(matches) == 1 else None


def _workspace_tree_sha256(workspace: Path) -> str | None:
    tree: dict[str, str] = {}
    try:
        for dirpath, dirnames, filenames in os.walk(workspace, followlinks=False):
            here = Path(dirpath)
            dirnames[:] = sorted(
                name
                for name in dirnames
                if not name.startswith(".") and not (here / name).is_symlink()
            )
            for name in sorted(filenames):
                if name.startswith("."):
                    continue
                if PurePosixPath(name).suffix.lower() not in _DRAFT_FILE_SUFFIXES:
                    continue
                entry = here / name
                try:
                    mode = entry.lstat().st_mode
                except OSError:
                    continue
                if not stat.S_ISREG(mode):
                    continue
                rel = entry.relative_to(workspace).as_posix()
                tree[rel] = hashlib.sha256(entry.read_bytes()).hexdigest()
    except OSError:
        return None
    payload = json.dumps(tree, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def load_active_drafts(
    history_path: Path,
    *,
    on_error: Callable[[str], None] | None = None,
) -> tuple[ActiveDraftSummary, ...]:
    """Query active `design_drafts` (`status IN ('drafting', 'approved')`) strictly `mode=ro`."""
    if not history_path.is_file() or history_path.is_symlink():
        return ()

    resolved = _safe_resolve(history_path)
    uri = f"{resolved.as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=_SQLITE_BUSY_TIMEOUT_MS / 1000.0)
    except sqlite3.Error as exc:
        if on_error is not None:
            on_error(f"draft query open failed ({resolved}): {exc}")
        return ()

    try:
        with contextlib.closing(conn):
            conn.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
            rows = conn.execute(
                """
                SELECT draft_id, title, status, branch_name, tree_json,
                       planned_scope_json, last_check_json, approved_tree_sha
                FROM design_drafts
                WHERE status IN ('drafting', 'approved')
                ORDER BY updated_at DESC, rowid DESC
                """
            ).fetchall()
    except sqlite3.Error as exc:
        if on_error is not None:
            on_error(f"draft query failed ({resolved}): {exc}")
        return ()

    drafts: list[ActiveDraftSummary] = []
    for row in rows:
        parsed = _parse_active_draft_row(row)
        if parsed is not None:
            drafts.append(parsed)
    return tuple(drafts)


def current_git_branch(repo_root: Path) -> str | None:
    """Return the checked-out git branch name via `.git/HEAD` or lightweight `git`, else None."""
    dot_git = repo_root / ".git"
    if not dot_git.exists():
        return None
    if dot_git.is_dir():
        head_file = dot_git / "HEAD"
        if head_file.is_file() and not head_file.is_symlink():
            try:
                head_text = head_file.read_text(encoding="utf-8").strip()
            except OSError:
                head_text = ""
            if head_text.startswith("ref: refs/heads/"):
                branch = head_text.removeprefix("ref: refs/heads/").strip()
                return branch or None
            if head_text:
                return None

    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "symbolic-ref", "--quiet", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return None
    if proc.returncode == 0:
        branch = proc.stdout.strip()
        return branch or None
    return None


def resolve_active_draft(
    active_drafts: Sequence[ActiveDraftSummary],
    *,
    environ: Mapping[str, str],
    receipt: SessionReceipt | None,
    branch_name: str | None,
) -> DraftResolution:
    """Resolve the session's active draft: `MAGE_DRAFT_ID` -> receipt -> unique git branch."""
    active_tuple = tuple(active_drafts)
    if not active_tuple:
        return DraftResolution(bound=None, active=(), branch_name=branch_name)

    by_id = {draft.draft_id: draft for draft in active_tuple}

    env_draft_id = environ.get("MAGE_DRAFT_ID", "").strip()
    if env_draft_id:
        return DraftResolution(
            bound=by_id.get(env_draft_id),
            active=active_tuple,
            branch_name=branch_name,
        )

    if receipt is not None and receipt.active_draft_id:
        matched_receipt = by_id.get(receipt.active_draft_id)
        if matched_receipt is not None:
            return DraftResolution(
                bound=matched_receipt,
                active=active_tuple,
                branch_name=branch_name,
            )

    if branch_name is not None:
        branch_matches = [draft for draft in active_tuple if draft.branch_name == branch_name]
        if len(branch_matches) == 1:
            return DraftResolution(
                bound=branch_matches[0],
                active=active_tuple,
                branch_name=branch_name,
            )
    elif len(active_tuple) == 1 and active_tuple[0].branch_name is None:
        return DraftResolution(
            bound=active_tuple[0],
            active=active_tuple,
            branch_name=None,
        )

    return DraftResolution(bound=None, active=active_tuple, branch_name=branch_name)


def match_draft_workspace_path(
    abs_target: Path,
    *,
    data_dir: Path,
    active_drafts: Sequence[ActiveDraftSummary],
) -> tuple[ActiveDraftSummary, str] | None:
    """If `abs_target` lies inside an active draft's workspace dir, return `(draft, rel_path)`."""
    if not active_drafts:
        return None
    resolved_target = _safe_resolve(abs_target)
    by_segment = {draft.workspace_segment: draft for draft in active_drafts}
    for base in _mage_base_candidates(data_dir):
        if not resolved_target.is_relative_to(base):
            continue
        rel = resolved_target.relative_to(base)
        parts = rel.parts
        for idx, segment in enumerate(parts):
            if segment != "work":
                continue
            # Expected shape: .../work/<repo_id>/drafts/<draft_segment>/<file...>
            if (
                len(parts) >= idx + 5
                and parts[idx + 2] == "drafts"
                and parts[idx + 3] in by_segment
            ):
                draft = by_segment[parts[idx + 3]]
                return draft, "/".join(parts[idx + 4 :])
    return None


def matches_scope_targets(
    rel_path: str,
    targets: Sequence[str],
    *,
    on_pattern_error: Callable[[str, Exception], None] | None = None,
) -> bool:
    """Return True if `rel_path` matches any target path or glob in `targets`."""
    if not rel_path or rel_path == ".":
        return False
    for pattern in targets:
        if not pattern:
            continue
        if rel_path == pattern:
            return True
        try:
            if matched(pattern, (rel_path,)):
                return True
        except PatternError as exc:
            if pattern.endswith("/") and not any(ch in pattern for ch in "*?["):
                stripped = pattern.rstrip("/")
                if stripped and rel_path.startswith(f"{stripped}/"):
                    return True
            if on_pattern_error is not None:
                on_pattern_error(pattern, exc)
    return False


def is_code_target(
    rel_path: str,
    state: RepoHookState,
    drafts: Sequence[ActiveDraftSummary] = (),
) -> bool:
    """Return True if `rel_path` is modeled, indexed, targeted by a draft, or a code extension."""
    if not rel_path or rel_path == ".":
        return False
    if matching_parts(rel_path, state.parts):
        return True
    if rel_path in state.manifest_code_files:
        return True
    for draft in drafts:
        if matches_scope_targets(rel_path, draft.planned_scope.all_targets):
            return True
    return PurePosixPath(rel_path).suffix.lower() in _CODE_EXTENSIONS


def matching_parts(
    rel_path: str,
    parts: Mapping[str, PartRealization],
    *,
    on_pattern_error: Callable[[str, Exception], None] | None = None,
) -> tuple[PartRealization, ...]:
    """Return every modeled part whose realization glob matches `rel_path`."""
    if not rel_path or rel_path == ".":
        return ()
    found: list[PartRealization] = []
    for name in sorted(parts):
        part = parts[name]
        for pattern in part.patterns:
            try:
                if matched(pattern, (rel_path,)):
                    found.append(part)
                    break
            except PatternError as exc:
                if on_pattern_error is not None:
                    on_pattern_error(pattern, exc)
    return tuple(found)


def is_directory_with_code(rel_dir: str, state: RepoHookState) -> bool:
    """Whether `rel_dir` (POSIX relative path or `.`) contains modeled or indexed code files."""
    if rel_dir == ".":
        return bool(state.parts or state.manifest_code_files)
    prefix = f"{rel_dir.rstrip('/')}/"
    if any(path.startswith(prefix) for path in state.manifest_code_files):
        return True
    for part in state.parts.values():
        for pattern in part.patterns:
            if _pattern_overlaps_dir(pattern, prefix):
                return True
    return False


def is_directory_modeled(rel_dir: str, state: RepoHookState) -> bool:
    """Whether `rel_dir` (POSIX relative path or `.`) overlaps any modeled part realization."""
    if rel_dir == ".":
        return any(part.patterns for part in state.parts.values())
    prefix = f"{rel_dir.rstrip('/')}/"
    return any(
        _pattern_overlaps_dir(pattern, prefix)
        for part in state.parts.values()
        for pattern in part.patterns
    )


def _pattern_overlaps_dir(pattern: str, dir_prefix: str) -> bool:
    static_parts: list[str] = []
    for seg in pattern.split("/"):
        if any(ch in seg for ch in "*?["):
            break
        static_parts.append(seg)
    if not static_parts:
        return True
    static_prefix = "/".join(static_parts) + "/"
    return static_prefix.startswith(dir_prefix) or dir_prefix.startswith(static_prefix)


def _load_realizations(
    path: Path, expected_version_id: str | None
) -> tuple[bool, dict[str, PartRealization]]:
    if expected_version_id is None:
        return False, {}
    data = _read_json_dict(path)
    if data is None:
        return False, {}
    if _non_empty_str(data.get("version_id")) != expected_version_id:
        return False, {}
    raw_parts = data.get("parts")
    if not isinstance(raw_parts, dict):
        return False, {}

    parsed: dict[str, PartRealization] = {}
    for name, raw_entry in cast("dict[object, object]", raw_parts).items():
        if not isinstance(name, str) or not isinstance(raw_entry, dict):
            continue
        entry = cast("dict[str, object]", raw_entry)
        req_count = entry.get("requirements_count", 0)
        parsed[name] = PartRealization(
            name=name,
            patterns=_str_tuple(entry.get("patterns")),
            requirements_count=req_count if isinstance(req_count, int) else 0,
            verification_cases=_str_tuple(entry.get("verification_cases")),
            violated_verdicts=_str_tuple(entry.get("violated_verdicts")),
        )
    return True, parsed


def _load_manifest_files(path: Path, repo_root: Path) -> frozenset[str]:
    data = _read_json_dict(path)
    if data is None:
        return frozenset()
    resolved_repo = _safe_resolve(repo_root)
    files: set[str] = set()
    for raw_key in data:
        key_path = Path(raw_key)
        if key_path.is_absolute():
            resolved = _safe_resolve(key_path)
            if resolved.is_relative_to(resolved_repo):
                files.add(resolved.relative_to(resolved_repo).as_posix())
        else:
            files.add(PurePosixPath(raw_key).as_posix())
    return frozenset(files)


def _mage_base_candidates(data_dir: Path) -> tuple[Path, ...]:
    home_mage = _safe_resolve(Path.home() / ".mage")
    resolved_data = _safe_resolve(data_dir)
    if resolved_data == home_mage:
        return (resolved_data,)
    return (resolved_data, home_mage)


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _read_json_dict(path: Path) -> dict[str, object] | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(loaded, dict):
        return None
    return cast("dict[str, object]", loaded)


def _non_empty_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _parse_active_draft_row(row: tuple[object, ...]) -> ActiveDraftSummary | None:
    if len(row) != 8:
        return None
    (
        draft_id,
        title,
        status,
        branch_name,
        tree_json,
        planned_scope_json,
        last_check_json,
        approved_tree_sha,
    ) = row
    if (
        not isinstance(draft_id, str)
        or not draft_id
        or not isinstance(title, str)
        or status not in ("drafting", "approved")
        or not isinstance(tree_json, str)
        or not isinstance(planned_scope_json, str)
    ):
        return None
    try:
        tree_raw: object = json.loads(tree_json)
        if not isinstance(tree_raw, dict):
            return None
        tree = {
            k: v
            for k, v in cast("dict[object, object]", tree_raw).items()
            if isinstance(k, str) and isinstance(v, str)
        }
        canonical_tree = json.dumps(tree, sort_keys=True, separators=(",", ":")).encode("utf-8")
        computed_tree_sha = hashlib.sha256(canonical_tree).hexdigest()

        scope_raw: object = json.loads(planned_scope_json)
        if not isinstance(scope_raw, dict):
            return None
        scope_map = cast("dict[str, object]", scope_raw)
        planned_scope = DraftScopeSummary(
            added_targets=_str_tuple(scope_map.get("added_targets")),
            modified_targets=_str_tuple(scope_map.get("modified_targets")),
            removed_targets=_str_tuple(scope_map.get("removed_targets")),
            touched_parts=_str_tuple(scope_map.get("touched_parts")),
        )

        last_check: DraftCheckSummary | None = None
        if isinstance(last_check_json, str) and last_check_json:
            check_raw: object = json.loads(last_check_json)
            if isinstance(check_raw, dict):
                check_map = cast("dict[str, object]", check_raw)
                chk_sha = check_map.get("tree_sha256")
                chk_valid = check_map.get("valid")
                chk_probs = check_map.get("problems_count")
                chk_viol = check_map.get("tlc_violated")
                chk_unchk = check_map.get("tlc_unchecked")
                if (
                    isinstance(chk_sha, str)
                    and isinstance(chk_valid, bool)
                    and isinstance(chk_probs, int)
                    and not isinstance(chk_probs, bool)
                    and isinstance(chk_viol, int)
                    and not isinstance(chk_viol, bool)
                    and isinstance(chk_unchk, int)
                    and not isinstance(chk_unchk, bool)
                ):
                    last_check = DraftCheckSummary(
                        tree_sha256=chk_sha,
                        valid=chk_valid,
                        problems_count=chk_probs,
                        tlc_violated=chk_viol,
                        tlc_unchecked=chk_unchk,
                    )
    except json.JSONDecodeError, ValueError:
        return None

    return ActiveDraftSummary(
        draft_id=draft_id,
        title=title,
        status=status,
        branch_name=branch_name if isinstance(branch_name, str) and branch_name else None,
        tree_sha256=computed_tree_sha,
        planned_scope=planned_scope,
        approved_tree_sha=(
            approved_tree_sha if isinstance(approved_tree_sha, str) and approved_tree_sha else None
        ),
        last_check=last_check,
        workspace_segment=draft_workspace_segment(draft_id),
    )


def _str_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return ()
    return tuple(item for item in cast("Sequence[object]", value) if isinstance(item, str))
