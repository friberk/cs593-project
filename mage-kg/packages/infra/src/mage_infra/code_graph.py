"""Neutral code-graph path confinement, frozen digest verification, and snippet helpers.

Both `mage_infra.agents` and `mage_infra.mcp` share this module without coupling to each other:
`mage_infra.code_graph` imports neither `mage_infra.agents` nor `mage_infra.mcp` (enforced by
`import-linter`).
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import stat
import threading
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, cast, overload

from mage_core.agents import TurnRequest
from mage_core.cache import LruCache
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, LoadedGraph, node_extents
from mage_indexing.graphify_adapter import RawGraph, read_graph

DIGESTS_FILE = "digests.json"
MAX_SNIPPET_CHARS = 12_000
SLICE_SOURCE_LIMIT = 24_000

_DIGEST_CACHE_MAXSIZE = 64
_OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_LINES = re.compile(r":\d+(?:-\d+)?$")

_DIGEST_CACHE: LruCache[tuple[str, int, int, int, str | None], dict[str, str]] = LruCache(
    _DIGEST_CACHE_MAXSIZE
)
_DIGEST_LOCK = threading.Lock()

SourceCheckStatus = Literal["ok", "source_changed", "source_unavailable"]


@dataclass(frozen=True)
class SourceCheckResult:
    """Result of verifying a repository file's live bytes against its frozen SHA-256 digest."""

    status: SourceCheckStatus
    path: str
    text: str | None = None
    lines: tuple[str, ...] = ()


def dotted(path: str) -> bool:
    """Whether any POSIX segment of `path` starts with `.` (hidden/dotted path)."""
    return any(part.startswith(".") for part in PurePosixPath(path).parts)


def spelled_path(path: str) -> str:
    """`path` without surrounding white space, backticks, or a trailing `:line` / `:line-line`."""
    return _LINES.sub("", path.strip().strip("`").strip())


def relative_under(given: str, root: Path) -> str | None:
    """`given` relative to `root` when `given` is an absolute path inside `root` (as given or
    resolved through directory symlinks); `None` otherwise."""
    spelled = PurePosixPath(given)
    if not spelled.is_absolute():
        return None
    try:
        roots = dict.fromkeys((root, root.resolve()))
    except OSError, RuntimeError:
        roots = {root: None}
    candidates = [spelled]
    try:
        resolved = PurePosixPath(Path(given).resolve().as_posix())
    except OSError, RuntimeError:
        resolved = None
    if resolved is not None and resolved != spelled:
        candidates.append(resolved)
    for candidate in candidates:
        for folder in roots:
            if candidate.is_relative_to(folder) and candidate != PurePosixPath(folder):
                return candidate.relative_to(folder).as_posix()
    return None


def code_path(path: str, repository: Path) -> str:
    """A cited code file by its path in `repository`, however spelled: absolute under `repository`,
    `./services/billing.py`, `/services/billing.py`, `/repo/...`, or with backticks / `:line`."""
    given = spelled_path(path)
    relative = relative_under(given, repository)
    if relative is not None:
        return relative
    given = given.removeprefix("/repo/").lstrip("/")
    return PurePosixPath(given).as_posix() if given else ""


@overload
def kept_file(request: TurnRequest, path: str, /) -> Path | None: ...


@overload
def kept_file(repository: Path, kept: Collection[str], path: str) -> Path | None: ...


def kept_file(
    repository: TurnRequest | Path,
    kept: str | Collection[str],
    path: str | None = None,
) -> Path | None:
    """The regular file `path` resolves to inside `repository`, when both `path` and its resolved
    target are in `kept` and neither is dotted."""
    if isinstance(repository, TurnRequest):
        if not isinstance(kept, str) or path is not None:
            raise TypeError("kept_file(request, path) takes a TurnRequest and a str path")
        return _kept_file_for_repo(repository.repository, repository.kept, kept)
    if path is None or isinstance(kept, str):
        raise TypeError(
            "kept_file(repository, kept, path) takes a Path, a Collection[str], and a str"
        )
    return _kept_file_for_repo(repository, kept, path)


def _kept_file_for_repo(repository: Path, kept: Collection[str], path: str) -> Path | None:
    normalized = code_path(path, repository)
    if not normalized or normalized not in kept or dotted(normalized):
        return None
    try:
        root = repository.resolve(strict=True)
        real = (repository / normalized).resolve(strict=True)
        resolved = real.relative_to(root).as_posix()
    except OSError, RuntimeError, ValueError:
        return None
    if resolved not in kept or dotted(resolved) or not real.is_file():
        return None
    return real


def confined_kept_path(repository: Path, kept: Collection[str], path: str) -> str | None:
    """Canonical kept non-dotted path under `repository`, without dropping a deleted kept file.

    Refuses unkept paths, dotted paths, `..` traversals, non-regular existing entries, and
    symlinks whose target leaves `repository` or resolves to a dotted/unkept path, while
    preserving regular kept paths that were deleted on disk after freezing.
    """
    normalized = code_path(path, repository)
    if not normalized or normalized not in kept or dotted(normalized):
        return None
    if ".." in PurePosixPath(normalized).parts:
        return None
    try:
        root_real = Path(os.path.realpath(repository))
        candidate_real = Path(os.path.realpath(root_real / normalized))
        if not candidate_real.is_relative_to(root_real) or candidate_real == root_real:
            return None
        resolved = candidate_real.relative_to(root_real).as_posix()
    except OSError, RuntimeError, ValueError:
        return None
    if resolved not in kept or dotted(resolved):
        return None
    if os.path.lexists(candidate_real) and not candidate_real.is_file():
        return None
    return resolved


def confined_kept_paths(
    repository: Path,
    kept: Collection[str],
    paths: Iterable[str],
) -> tuple[str, ...]:
    """Deduplicated canonical kept non-dotted paths in order, using `confined_kept_path`."""
    filtered: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        confined = confined_kept_path(repository, kept, raw)
        if confined is None or confined in seen:
            continue
        seen.add(confined)
        filtered.append(confined)
    return tuple(filtered)


def ast_symbols(
    graph_file: Path,
    path: str,
    *,
    raw: RawGraph | None = None,
) -> tuple[str, ...]:
    """Sorted compact AST symbol span summaries for `path` from `graph_file`."""
    loaded = raw if raw is not None else read_graph_safe(graph_file)
    if loaded is None:
        return ()
    own = sorted(
        (node.line, node.end_line if node.end_line is not None else node.line, node.label)
        for node in loaded.nodes
        if node.file == path and node.line is not None and node.kind not in ("file", "external")
    )
    return tuple(f"{label} (lines {line}-{end_line})" for line, end_line, label in own)


def _read_and_verify_candidate(
    root_real: Path,
    candidate: Path,
    expected_digest: str,
    result_path: str,
) -> SourceCheckResult:
    """Verify `candidate` lies strictly under `root_real`, open safely without following a swapped
    final symlink, read once, and verify SHA-256 against `expected_digest`."""
    if not candidate.is_relative_to(root_real) or candidate == root_real:
        return SourceCheckResult(status="source_unavailable", path=result_path)
    try:
        fd = os.open(candidate, _OPEN_FLAGS)
    except OSError:
        return SourceCheckResult(status="source_unavailable", path=result_path)
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return SourceCheckResult(status="source_unavailable", path=result_path)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return SourceCheckResult(status="source_unavailable", path=result_path)
    try:
        handle = os.fdopen(fd, "rb")
    except OSError:
        os.close(fd)
        return SourceCheckResult(status="source_unavailable", path=result_path)
    with handle:
        try:
            raw_bytes = handle.read()
        except OSError:
            return SourceCheckResult(status="source_unavailable", path=result_path)
    if hashlib.sha256(raw_bytes).hexdigest() != expected_digest:
        return SourceCheckResult(status="source_changed", path=result_path)
    text = raw_bytes.decode("utf-8", errors="replace")
    return SourceCheckResult(
        status="ok",
        path=result_path,
        text=text,
        lines=tuple(text.splitlines()),
    )


def verify_digest_entry(
    root: Path,
    digests: Mapping[str, str] | None,
    path: str,
) -> SourceCheckResult:
    """Verify a root-confined regular file against `digests` without dotted-path exclusion.

    Preserves `FsFileReader` confinement invariants (refusing absolute paths, `..` traversals,
    symlinks escaping `root`, and non-regular files via `O_NOFOLLOW` + `fstat`), while permitting
    kept dotted repository paths (such as `.github/ci.yml`) present in `digests`.
    """
    if not path or "\x00" in path or Path(path).is_absolute() or PurePosixPath(path).is_absolute():
        return SourceCheckResult(status="source_unavailable", path=path)
    normal = posixpath.normpath(path)
    if normal in (".", "..") or normal.startswith("../"):
        return SourceCheckResult(status="source_unavailable", path=path)
    if digests is None or normal not in digests:
        return SourceCheckResult(status="source_unavailable", path=normal)
    try:
        root_real = Path(os.path.realpath(root))
        candidate = Path(os.path.realpath(root_real / normal))
    except OSError, RuntimeError, ValueError:
        return SourceCheckResult(status="source_unavailable", path=normal)
    return _read_and_verify_candidate(root_real, candidate, digests[normal], normal)


def verify_kept_source(
    repository: Path,
    kept: Collection[str],
    digests: Mapping[str, str] | None,
    path: str,
) -> SourceCheckResult:
    """Verify a kept non-dotted repository file's live bytes against its frozen SHA-256 digest."""
    normalized = code_path(path, repository)
    if (
        digests is None
        or not normalized
        or normalized not in kept
        or dotted(normalized)
        or normalized not in digests
    ):
        return SourceCheckResult(status="source_unavailable", path=normalized or path)
    try:
        root_real = Path(os.path.realpath(repository))
        candidate = Path(os.path.realpath(root_real / normalized))
        resolved = candidate.relative_to(root_real).as_posix()
    except OSError, RuntimeError, ValueError:
        return SourceCheckResult(status="source_unavailable", path=normalized)
    if resolved not in kept or dotted(resolved):
        return SourceCheckResult(status="source_unavailable", path=normalized)
    return _read_and_verify_candidate(root_real, candidate, digests[normalized], normalized)


def load_frozen_digests(
    graph_file: Path,
    *,
    expected_sha256: str | None = None,
) -> dict[str, str] | None:
    """Load the frozen `digests.json` sidecar beside `graph_file`, failing closed (`None`)
    whenever the sidecar is missing, unreadable, malformed, or mismatches `expected_sha256`."""
    digests_file = graph_file.with_name(DIGESTS_FILE)
    try:
        st = digests_file.stat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    key = (
        os.path.realpath(digests_file),
        st.st_ino,
        st.st_mtime_ns,
        st.st_size,
        expected_sha256,
    )
    with _DIGEST_LOCK:
        cached = _DIGEST_CACHE.get(key)
        if cached is not None:
            return dict(cached)
    try:
        raw_bytes = digests_file.read_bytes()
        if expected_sha256 is not None and hashlib.sha256(raw_bytes).hexdigest() != expected_sha256:
            return None
        parsed: object = json.loads(raw_bytes.decode("utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    entries = cast(dict[object, object], parsed)
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in entries.items()):
        return None
    loaded = {cast(str, k): cast(str, v) for k, v in entries.items()}
    with _DIGEST_LOCK:
        existing = _DIGEST_CACHE.get(key)
        if existing is not None:
            return dict(existing)
        _DIGEST_CACHE.put(key, loaded)
    return dict(loaded)


def raw_to_code_graph(raw: RawGraph) -> CodeGraph:
    """Convert a `RawGraph` read from `graph.json` into a core `CodeGraph`."""
    return CodeGraph(
        tuple(
            GraphNode(
                id=n.id,
                label=n.label,
                kind=n.kind,
                language=n.language,
                file=n.file,
                line=n.line,
                end_line=n.end_line,
                exits=n.exits,
                observations=n.observations,
            )
            for n in raw.nodes
        ),
        tuple(
            GraphRelation(
                r.source,
                r.target,
                r.relation,
                confidence=r.confidence,
                confidence_score=r.confidence_score,
                source_location=r.source_location,
            )
            for r in raw.relations
        ),
    )


def read_graph_safe(graph_file: Path) -> RawGraph | None:
    """Read `graph_file` when present and readable; an unreadable graph returns `None`."""
    try:
        return read_graph(graph_file)
    except Exception:
        return None


def format_source_snippet(
    path: str,
    lines: Sequence[str],
    *,
    start: int = 1,
    end: int | None = None,
    max_chars: int = MAX_SNIPPET_CHARS,
) -> str | None:
    """Render 1-based line slice `start..end` of `lines`, capped at `max_chars`."""
    if not lines:
        return None
    lo = max(1, start)
    hi = min(len(lines), max(lo, len(lines) if end is None else end))
    numbered = "".join(f"{n}\t{lines[n - 1]}\n" for n in range(lo, hi + 1))
    if len(numbered) > max_chars:
        numbered = numbered[:max_chars].rstrip("\n") + "\n... (truncated)"
    return f"Source ({path}:{lo}-{hi}):\n````\n{numbered.rstrip(chr(10))}\n````"


def verified_node_snippet(
    repository: Path,
    kept: Collection[str],
    digests: Mapping[str, str] | None,
    graph: LoadedGraph,
    node_id: str,
    path: str,
    *,
    is_file: bool,
    max_chars: int = MAX_SNIPPET_CHARS,
) -> str | None:
    """Read and format a SHA-256-verified source snippet for `node_id` in `path`.

    Never serves unverified live bytes: returns an explicit `source_changed` or
    `source_unavailable` marker whenever verification fails.
    """
    checked = verify_kept_source(repository, kept, digests, path)
    if checked.status == "source_changed":
        return f"Source ({path}): source_changed (live bytes do not match frozen SHA-256 digest)."
    if checked.status == "source_unavailable":
        return f"Source ({path}): source_unavailable (verified frozen source cannot be read)."
    lines = checked.lines
    if not lines:
        return None
    if is_file:
        start, end = 1, len(lines)
    else:
        extents = node_extents(CodeGraph(tuple(graph.nodes), graph.relations))
        first, limit = extents.get(node_id, (1, len(lines) + 1))
        start = max(1, first)
        end = min(len(lines), max(start, limit - 1))
    return format_source_snippet(path, lines, start=start, end=end, max_chars=max_chars)
