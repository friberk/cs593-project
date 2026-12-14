"""`FsRunFiles`: a derivation run's files under `WorkLayout` and live index reads from
`RepoMageLayout`.

The grader's objections to the turns it refused (ruling R38) are one JSON object in the run's
folder, `objections.json`: `{"<turn>": {"ending": "<ending>", "objections": ["<round 1>", ...]}}`,
the turns sorted, replaced whole on each write."""

import asyncio
import hashlib
import json
import shutil
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, cast, get_args
from urllib.parse import quote

from mage_core.agents import TurnEnding
from mage_core.cache import LruCache
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.index.model import Index
from mage_core.index.store import IndexStore
from mage_core.json import JsonValue
from mage_core.modelstore import ModelVersionId
from mage_core.repositories import RepositoryId, RepositoryNotIndexed
from mage_core.runfiles import (
    NOT_USES,
    Crossing,
    FileNodes,
    FrozenIndex,
    FrozenIndexMismatchError,
    NotesSnapshotNotFound,
    PairRelations,
    RelationExample,
    TurnObjections,
    fold_crossings,
    fold_file_nodes,
    fold_relations,
    model_file_targets,
)
from mage_core.runs import RunId
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument
from mage_indexing.graphify_adapter import (
    GRAPH_FILE,
    MANIFEST_FILE,
    REPORT_FILE,
    GraphTooLarge,
    RawGraph,
    is_test_path,
    read_graph,
)

from mage_infra.fs.layout import RepoMageLayout, RunWorkLayout, WorkLayout
from mage_infra.fs.threads import in_thread

DIGESTS_FILE = "digests.json"
_FROZEN_FILE = "frozen.json"
_STAGING = ".freezing"
_NOTES_STAGING = ".seeding-notes"
_MEMORY_SNAPSHOTS = "memory-snapshots"
OBJECTIONS = "objections.json"
_FREEZE_ATTEMPTS = 3
_FREEZE_RETRY_DELAY_S = 0.05
_GRAPH_CACHE_MAXSIZE = 16


class _FreezeMismatch(Exception):
    """Copied freeze artifacts did not match the index record's SHA-256 digests."""


@dataclass(frozen=True)
class _FileFacts:
    relations: tuple[RelationExample, ...]  # every use of one file by another, with labels
    uses: frozenset[tuple[str, str]]  # `(user file, used file)`, of those
    nodes: tuple[tuple[str, str, int | None], ...]  # `(file, kind, community)` of each node


@dataclass(frozen=True)
class _CachedGraph:
    facts: _FileFacts
    code_graph: CodeGraph


class FsRunFiles:
    def __init__(
        self,
        work_root: Path,
        indexes: IndexStore,
        repo_dir: Callable[[RepositoryId], Awaitable[Path]],
    ) -> None:
        self._work_root = work_root
        self._indexes = indexes
        self._repo_dir = repo_dir
        self._graph_cache: LruCache[tuple[str, int, int], _CachedGraph] = LruCache(
            _GRAPH_CACHE_MAXSIZE
        )
        self._cache_lock = threading.Lock()
        self._freezing = asyncio.Lock()
        self._noting = asyncio.Lock()
        self._objecting = asyncio.Lock()  # one write of `objections.json` at a time

    async def frozen(self, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex | None:
        run = WorkLayout(self._work_root, repository_id).run(run_id).root
        return await in_thread(_read_frozen_if_complete, run, repository_id, run_id)

    async def live_index(self, repository_id: RepositoryId) -> FrozenIndex | None:
        try:
            index = await self._indexes.get(repository_id)
        except OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError:
            return None
        if index is None:
            return None
        repo_layout = RepoMageLayout(await self._repo_dir(repository_id))
        return await in_thread(_read_live_index, repo_layout, index)

    async def freeze(self, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex:
        run = WorkLayout(self._work_root, repository_id).run(run_id).root
        if not await in_thread(_is_frozen, run):
            async with self._freezing:  # one copy at a time; the later calls find it made
                if not await in_thread(_is_frozen, run):
                    for attempt in range(1, _FREEZE_ATTEMPTS + 1):
                        index = await self._indexes.get(repository_id)
                        if index is None:
                            raise RepositoryNotIndexed(repository_id=repository_id)
                        repo_layout = RepoMageLayout(await self._repo_dir(repository_id))
                        try:
                            await in_thread(_freeze_into, repo_layout, run, index)
                            break
                        except _FreezeMismatch:
                            if attempt == _FREEZE_ATTEMPTS:
                                raise FrozenIndexMismatchError(
                                    repository_id=repository_id,
                                    run_id=run_id,
                                    attempts=_FREEZE_ATTEMPTS,
                                ) from None
                            await asyncio.sleep(_FREEZE_RETRY_DELAY_S)
        return await in_thread(_read_frozen, run, repository_id, run_id)

    async def fresh_notes(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        run_work = WorkLayout(self._work_root, repository_id).run(run_id)
        async with self._noting:
            return await in_thread(_fresh_notes, run_work)

    async def snapshot_notes(
        self, repository_id: RepositoryId, run_id: RunId, version_id: ModelVersionId
    ) -> None:
        if not version_id:
            raise ValueError("version_id must not be empty")
        work = WorkLayout(self._work_root, repository_id)
        async with self._noting:
            await in_thread(_snapshot_notes, work, run_id, version_id)

    async def seed_notes(
        self, repository_id: RepositoryId, run_id: RunId, seed_version: ModelVersionId
    ) -> Path:
        if not seed_version:
            raise ValueError("seed_version must not be empty")
        work = WorkLayout(self._work_root, repository_id)
        async with self._noting:
            return await in_thread(_seed_notes, work, repository_id, run_id, seed_version)

    async def run_dir(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        return await in_thread(self._run_dir, repository_id, run_id)

    async def keep_objections(
        self,
        repository_id: RepositoryId,
        run_id: RunId,
        turn: str,
        ending: TurnEnding,
        objections: Sequence[str],
    ) -> None:
        run = await self.run_dir(repository_id, run_id)
        kept = TurnObjections(ending, tuple(objections))
        async with self._objecting:
            await in_thread(_keep_objections, run / OBJECTIONS, turn, kept)

    async def objections(
        self, repository_id: RepositoryId, run_id: RunId
    ) -> Mapping[str, TurnObjections]:
        file = WorkLayout(self._work_root, repository_id).run(run_id).objections
        return await in_thread(_read_objections, file)

    async def uses(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> frozenset[tuple[str, str]]:
        file_uses = (await in_thread(self._file_facts, frozen.graph_file)).uses
        groups_of: dict[str, list[str]] = {}
        for group, group_files in groups.items():
            for file in group_files:
                groups_of.setdefault(file, []).append(group)
        return frozenset(
            (user, used)
            for user_file, used_file in file_uses
            for user in groups_of.get(user_file, ())
            for used in groups_of.get(used_file, ())
            if user != used
        )

    async def relations(
        self, frozen: FrozenIndex, groups: Mapping[str, frozenset[str]]
    ) -> tuple[PairRelations, ...]:
        facts = await in_thread(self._file_facts, frozen.graph_file)
        return fold_relations(facts.relations, groups)

    async def crossings(
        self, frozen: FrozenIndex, inside: frozenset[str], outside: Mapping[str, frozenset[str]]
    ) -> tuple[Crossing, ...]:
        facts = await in_thread(self._file_facts, frozen.graph_file)
        return fold_crossings(facts.relations, inside, outside)

    async def nodes(self, frozen: FrozenIndex) -> tuple[FileNodes, ...]:
        facts = await in_thread(self._file_facts, frozen.graph_file)
        return fold_file_nodes(facts.nodes, frozen.code)

    async def notes_files(self, folder: Path) -> tuple[str, ...]:
        return await in_thread(_notes_files, folder)

    def _file_facts(self, graph_file: Path) -> _FileFacts:
        """The frozen graph's relations between two files, read once per cache key."""
        return self._cached_graph(graph_file).facts

    def _cached_graph(self, graph_file: Path) -> _CachedGraph:
        stat = graph_file.stat()
        key = (str(graph_file), stat.st_mtime_ns, stat.st_size)
        with self._cache_lock:
            cached = self._graph_cache.get(key)
            if cached is not None:
                return cached
        raw = read_graph(graph_file)
        built = _CachedGraph(facts=_build_file_facts(raw), code_graph=_to_code_graph(raw))
        with self._cache_lock:
            existing = self._graph_cache.get(key)
            if existing is not None:
                return existing
            self._graph_cache.put(key, built)
        return built

    async def model_files(self, folder: Path) -> tuple[SysmlDocument, ...]:
        return await in_thread(_model_files, folder)

    async def texts(self, folder: Path, suffixes: tuple[str, ...]) -> tuple[SpecFile, ...]:
        return await in_thread(_texts, folder, suffixes)

    async def code_graph(self, frozen: FrozenIndex) -> CodeGraph:
        return await in_thread(self._code_graph, frozen.graph_file)

    def _code_graph(self, graph_file: Path) -> CodeGraph:
        return self._cached_graph(graph_file).code_graph

    async def write_model_files(self, folder: Path, documents: Sequence[SysmlDocument]) -> None:
        targets = model_file_targets(folder, documents)  # refused before anything is written
        await in_thread(_write_model_files, targets)

    def _run_dir(self, repository_id: RepositoryId, run_id: RunId) -> Path:
        folder = WorkLayout(self._work_root, repository_id).run(run_id).root
        folder.mkdir(parents=True, exist_ok=True)
        return folder


def _read_objections(file: Path) -> dict[str, TurnObjections]:
    if not file.is_file():
        return {}
    kept: dict[str, dict[str, Any]] = json.loads(file.read_text(encoding="utf-8"))
    return {turn: _turn_objections(entry) for turn, entry in kept.items()}


def _turn_objections(entry: Mapping[str, Any]) -> TurnObjections:
    ending = entry["ending"]
    if ending not in get_args(TurnEnding):
        raise ValueError(f"{OBJECTIONS} holds an ending MAGE does not know: {ending!r}")
    return TurnObjections(ending, tuple(str(objection) for objection in entry["objections"]))


def _keep_objections(file: Path, turn: str, kept: TurnObjections) -> None:
    """Add `turn`'s objections to `file`, written beside it first and then moved over it, so a
    kill leaves either the old object or the new one, whole."""
    every = _read_objections(file) | {turn: kept}
    written = {
        name: {"ending": entry.ending, "objections": list(entry.objections)}
        for name, entry in sorted(every.items())
    }
    staged = file.with_name(f".{file.name}.writing")
    staged.write_text(json.dumps(written, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    staged.replace(file)


def _is_frozen(run: Path) -> bool:
    return (run / "index").is_dir()


def _is_complete_frozen(run: Path) -> bool:
    index_dir = run / "index"
    return (
        index_dir.is_dir()
        and (index_dir / _FROZEN_FILE).is_file()
        and (index_dir / GRAPH_FILE).is_file()
        and (index_dir / MANIFEST_FILE).is_file()
        and (run / "overview" / REPORT_FILE).is_file()
    )


def _read_frozen_if_complete(
    run: Path, repository_id: RepositoryId, run_id: RunId
) -> FrozenIndex | None:
    if not _is_complete_frozen(run):
        return None
    return _read_frozen(run, repository_id, run_id)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _artifacts_match(
    index: Index,
    *,
    report: Path,
    manifest: Path,
    digests: Path,
    graph: Path,
) -> str | None:
    digests_sha = getattr(index, "digests_sha256", None)
    graph_sha = getattr(index, "graph_sha256", None)
    if (
        not isinstance(digests_sha, str)
        or not digests_sha
        or not isinstance(graph_sha, str)
        or not graph_sha
    ):
        return None
    try:
        if not digests.is_file() or _sha256_file(digests) != digests_sha:
            return None
        if not graph.is_file() or _sha256_file(graph) != graph_sha:
            return None
        expected = (
            (report, getattr(index, "report_sha256", None)),
            (manifest, getattr(index, "manifest_sha256", None)),
        )
        for path, sha in expected:
            if sha is not None and (not path.is_file() or _sha256_file(path) != sha):
                return None
    except OSError:
        return None
    return graph_sha


def _verify_staged_artifacts(
    index: Index,
    *,
    report: Path,
    manifest: Path,
    digests: Path,
    graph: Path,
    staging: Path,
) -> str:
    graph_sha = _artifacts_match(
        index,
        report=report,
        manifest=manifest,
        digests=digests,
        graph=graph,
    )
    if graph_sha is None:
        _remove(staging)
        raise _FreezeMismatch()
    return graph_sha


def _code_and_tests(
    kept: frozenset[str], graph_file: Path
) -> tuple[frozenset[str], frozenset[str]]:
    graphed = {node.file for node in read_graph(graph_file).nodes}
    code = kept & graphed
    tests = frozenset(path for path in code if is_test_path(path))
    return code, tests


def _load_digests(digests_file: Path) -> dict[str, str] | None:
    if not digests_file.is_file():
        return None
    try:
        raw_digests: Any = json.loads(digests_file.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(raw_digests, dict):
        return None
    entries = cast(dict[object, object], raw_digests)
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in entries.items()):
        return None
    return {cast(str, k): cast(str, v) for k, v in entries.items()}


def _read_live_index(layout: RepoMageLayout, index: Index) -> FrozenIndex | None:
    if not (
        layout.report.is_file()
        and layout.manifest.is_file()
        and layout.digests.is_file()
        and layout.graph.is_file()
    ):
        return None
    graph_sha = _artifacts_match(
        index,
        report=layout.report,
        manifest=layout.manifest,
        digests=layout.digests,
        graph=layout.graph,
    )
    if graph_sha is None:
        return None
    digests = _load_digests(layout.digests)
    if digests is None:
        return None
    try:
        raw_manifest: Any = json.loads(layout.manifest.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(raw_manifest, dict):
        return None
    kept = frozenset(index.kept)
    try:
        code, tests = _code_and_tests(kept, layout.graph)
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        GraphTooLarge,
        KeyError,
        TypeError,
        ValueError,
    ):
        return None
    # Re-verify after reading graph/digests to catch a re-index landing mid-check.
    if (
        _artifacts_match(
            index,
            report=layout.report,
            manifest=layout.manifest,
            digests=layout.digests,
            graph=layout.graph,
        )
        != graph_sha
    ):
        return None
    return FrozenIndex(
        version_label=index.version_label,
        kept=kept,
        code=code,
        graph_file=layout.graph,
        report_file=layout.report,
        manifest=cast(Mapping[str, JsonValue], raw_manifest),
        tests=tests,
        digests=digests,
        graph_sha256=graph_sha,
    )


def _freeze_into(layout: RepoMageLayout, run: Path, index: Index) -> None:
    """Copy the index into `run`, safe to run again after a kill between any two file operations.

    The copy is built in `.freezing`, then its two folders are moved into place, `index` last:
    the run has a frozen copy exactly when `index` exists, and it appears whole. What a kill
    leaves before that (`.freezing`, or an `overview` without its `index`) is cleared here and the
    copy made again, from the index as it is then. After the commit only an empty `.freezing`
    can remain, which nothing reads.
    """
    staging = run / _STAGING
    _remove(staging)
    _remove(run / "overview")
    (staging / "index").mkdir(parents=True)
    (staging / "overview").mkdir()
    staged_report = staging / "overview" / REPORT_FILE
    staged_manifest = staging / "index" / MANIFEST_FILE
    staged_digests = staging / "index" / DIGESTS_FILE
    staged_graph = staging / "index" / GRAPH_FILE
    shutil.copyfile(layout.report, staged_report)
    shutil.copyfile(layout.manifest, staged_manifest)
    live_digests = layout.digests
    if not live_digests.is_file():
        _remove(staging)
        raise _FreezeMismatch()
    shutil.copyfile(live_digests, staged_digests)
    shutil.copyfile(layout.graph, staged_graph)
    graph_sha = _verify_staged_artifacts(
        index,
        report=staged_report,
        manifest=staged_manifest,
        digests=staged_digests,
        graph=staged_graph,
        staging=staging,
    )
    kept = frozenset(index.kept)
    code, tests = _code_and_tests(kept, staged_graph)
    facts = {
        "version_label": index.version_label,
        "kept": sorted(kept),
        "code": sorted(code),
        "tests": sorted(tests),
        "graph_sha256": graph_sha,
    }
    (staging / "index" / _FROZEN_FILE).write_text(json.dumps(facts), encoding="utf-8")
    (staging / "overview").rename(run / "overview")
    (staging / "index").rename(run / "index")  # the commit
    staging.rmdir()


def _remove(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)


def _read_frozen(run: Path, repository_id: RepositoryId, run_id: RunId) -> FrozenIndex:
    facts = json.loads((run / "index" / _FROZEN_FILE).read_text(encoding="utf-8"))
    manifest = json.loads((run / "index" / MANIFEST_FILE).read_text(encoding="utf-8"))
    digests = _load_digests(run / "index" / DIGESTS_FILE)
    if digests is None:
        raise FrozenIndexMismatchError(repository_id=repository_id, run_id=run_id, attempts=1)
    graph_sha = facts.get("graph_sha256")
    graph_file = run / "index" / GRAPH_FILE
    if (
        not isinstance(graph_sha, str)
        or not graph_sha
        or not graph_file.is_file()
        or _sha256_file(graph_file) != graph_sha
    ):
        raise FrozenIndexMismatchError(repository_id=repository_id, run_id=run_id, attempts=1)
    return FrozenIndex(
        version_label=facts["version_label"],
        kept=frozenset(facts["kept"]),
        code=frozenset(facts["code"]),
        graph_file=graph_file,
        report_file=run / "overview" / REPORT_FILE,
        manifest=manifest,
        tests=frozenset(facts.get("tests", ())),
        digests=digests,
        graph_sha256=graph_sha,
    )


def _fresh_notes(run_work: RunWorkLayout) -> Path:
    """Ensure the run's isolated notes folder exists without disturbing any earlier run."""
    run_work.memory.mkdir(parents=True, exist_ok=True)
    return run_work.memory


def _snapshot_dir(work: WorkLayout, version_id: ModelVersionId) -> Path:
    return work.root / _MEMORY_SNAPSHOTS / f"v-{quote(version_id, safe='')}"


def _copy_notes_tree(source: Path, destination: Path) -> None:
    """Copy non-dotted files from `source` to `destination`, preserving relative paths."""
    if not source.is_dir():
        return
    for rel in _notes_files(source):
        parts = PurePosixPath(rel).parts
        dst = destination.joinpath(*parts)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source.joinpath(*parts), dst)


def _snapshot_notes(work: WorkLayout, run_id: RunId, version_id: ModelVersionId) -> None:
    """Capture an immutable snapshot of `run_id`'s notes folder under `version_id` via atomic
    rename."""
    target = _snapshot_dir(work, version_id)
    if target.is_dir():
        return
    staging = target.parent / f".staging-{quote(version_id, safe='')}"
    _remove(staging)
    staging.mkdir(parents=True, exist_ok=True)
    _copy_notes_tree(work.run(run_id).memory, staging)
    staging.rename(target)


def _seed_notes(
    work: WorkLayout,
    repository_id: RepositoryId,
    run_id: RunId,
    seed_version: ModelVersionId,
) -> Path:
    """Restore the immutable `seed_version` notes snapshot into `run_id`'s notes folder."""
    run_work = work.run(run_id)
    if run_work.memory.is_dir():
        return run_work.memory
    snapshot = _snapshot_dir(work, seed_version)
    if not snapshot.is_dir():
        raise NotesSnapshotNotFound(repository_id=repository_id, version_id=seed_version)
    staging = run_work.root / _NOTES_STAGING
    _remove(staging)
    staging.mkdir(parents=True, exist_ok=True)
    _copy_notes_tree(snapshot, staging)
    staging.rename(run_work.memory)
    return run_work.memory


def _notes_files(folder: Path) -> tuple[str, ...]:
    relatives = (path.relative_to(folder) for path in folder.rglob("*") if path.is_file())
    return tuple(
        sorted(
            relative.as_posix()
            for relative in relatives
            if not any(part.startswith(".") for part in relative.parts)
        )
    )


def _write_model_files(targets: Sequence[tuple[Path, str]]) -> None:
    for path, text in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _model_files(folder: Path) -> tuple[SysmlDocument, ...]:
    found = {
        path.relative_to(folder).as_posix(): path
        for path in folder.rglob("*.sysml")
        if path.is_file()
    }
    return tuple(
        SysmlDocument(name, found[name].read_text(encoding="utf-8")) for name in sorted(found)
    )


def _texts(folder: Path, suffixes: tuple[str, ...]) -> tuple[SpecFile, ...]:
    found = {
        path.relative_to(folder).as_posix(): path
        for path in folder.rglob("*")
        if path.is_file()
        and path.name.endswith(suffixes)
        and not any(part.startswith(".") for part in path.relative_to(folder).parts)
    }
    return tuple(
        SysmlDocument(name, found[name].read_text(encoding="utf-8")) for name in sorted(found)
    )


def _build_file_facts(raw: RawGraph) -> _FileFacts:
    node_of = {node.id: node for node in raw.nodes}
    found: list[RelationExample] = []
    for relation in raw.relations:
        source = node_of.get(relation.source)
        target = node_of.get(relation.target)
        if (
            relation.relation not in NOT_USES
            and source is not None
            and target is not None
            and source.file is not None
            and target.file is not None
            and source.file != target.file
        ):
            found.append(
                RelationExample(
                    source.file,
                    source.label,
                    relation.relation,
                    target.file,
                    target.label,
                    target.kind,
                )
            )
    nodes = tuple(
        (node.file, node.kind, node.community) for node in raw.nodes if node.file is not None
    )
    return _FileFacts(tuple(found), frozenset((r.source_file, r.target_file) for r in found), nodes)


def _to_code_graph(raw: RawGraph) -> CodeGraph:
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
