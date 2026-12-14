"""`JsonGraphStore`: the `GraphStore` that serves each repository's code graph from its
`graph.json`, held in memory.

A load reads the file through the graphify adapter (`read_graph`) and builds the code map once
(`LoadedGraph`); a failed load keeps the graph before it. Search ranks with graphify's own scoring
over the file the graph was loaded from. Reading and searching run on one worker thread, so the
event loop never waits on them and two of them never run at once.
"""

import asyncio
import hashlib
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mage_core.index.graph import (
    CodeMap,
    GraphDigestMismatch,
    GraphNode,
    GraphRelation,
    GraphSnapshot,
    IndexSupersededError,
    LoadedGraph,
    NodeDetails,
)
from mage_core.index.model import VersionLabel
from mage_core.repositories import RepositoryId
from mage_indexing.graphify_adapter import read_graph, search

_STABLE_READ_ATTEMPTS = 2


class JsonGraphStore:
    def __init__(self) -> None:
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="graph-store")
        self._lock = threading.Lock()
        self._snapshots: dict[RepositoryId, GraphSnapshot] = {}

    async def load(
        self,
        repository_id: RepositoryId,
        version_label: VersionLabel,
        graph_file: Path,
        *,
        expected_sha256: str | None = None,
    ) -> None:
        snap = await self._on_worker(
            lambda: _load(repository_id, version_label, graph_file, expected_sha256)
        )
        with self._lock:
            self._snapshots[repository_id] = snap

    async def snapshot(self, repository_id: RepositoryId) -> GraphSnapshot | None:
        with self._lock:
            return self._snapshots.get(repository_id)

    async def version(self, repository_id: RepositoryId) -> VersionLabel | None:
        snap = await self.snapshot(repository_id)
        return snap.version_label if snap else None

    async def code_map(self, repository_id: RepositoryId) -> CodeMap | None:
        snap = await self.snapshot(repository_id)
        return snap.loaded_graph.code_map if snap else None

    async def node(self, repository_id: RepositoryId, node_id: str) -> NodeDetails | None:
        snap = await self.snapshot(repository_id)
        return snap.loaded_graph.node(node_id) if snap else None

    async def search(
        self, repository_id: RepositoryId, text: str, *, limit: int
    ) -> tuple[GraphNode, ...]:
        snap = await self.snapshot(repository_id)
        if snap is None:
            return ()
        found = await self.search_snapshot(snap, text, limit=limit)
        if found is None:
            raise IndexSupersededError(repository_id, snap.version_label, snap.graph_path)
        return found

    async def search_snapshot(
        self, snapshot: GraphSnapshot, text: str, *, limit: int
    ) -> tuple[GraphNode, ...] | None:
        return await self._on_worker(lambda: _search_snapshot(snapshot, text, limit))

    async def drop(self, repository_id: RepositoryId) -> None:
        with self._lock:
            self._snapshots.pop(repository_id, None)

    async def close(self) -> None:
        with self._lock:
            self._snapshots.clear()
        await asyncio.to_thread(self._worker.shutdown)

    async def _on_worker[T](self, work: Callable[[], T]) -> T:
        return await asyncio.wrap_future(self._worker.submit(work))


def _stat_identity(st: os.stat_result) -> tuple[int, int, int]:
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _stat_stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _search_snapshot(
    snapshot: GraphSnapshot, text: str, limit: int
) -> tuple[GraphNode, ...] | None:
    if _stat_stamp(snapshot.graph_path) != snapshot.stat_stamp:
        return None
    ids = search(snapshot.graph_path, text, limit=limit)
    if _stat_stamp(snapshot.graph_path) != snapshot.stat_stamp:
        return None
    return snapshot.loaded_graph.nodes_of(ids)


def _load(
    repository_id: RepositoryId,
    version_label: VersionLabel,
    graph_file: Path,
    expected_sha256: str | None = None,
) -> GraphSnapshot:
    for _ in range(_STABLE_READ_ATTEMPTS):
        st_before = graph_file.stat()
        raw = read_graph(graph_file)
        with graph_file.open("rb") as handle:
            st_read = os.fstat(handle.fileno())
            if _stat_identity(st_read) != _stat_identity(st_before):
                continue
            actual_sha256 = hashlib.file_digest(handle, "sha256").hexdigest()
        if expected_sha256 is not None and actual_sha256 != expected_sha256:
            raise GraphDigestMismatch(repository_id, graph_file, expected_sha256, actual_sha256)
        loaded = LoadedGraph(
            version_label,
            (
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
            (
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
        return GraphSnapshot(
            version_label=version_label,
            loaded_graph=loaded,
            graph_path=graph_file,
            stat_stamp=(st_read.st_mtime_ns, st_read.st_size),
        )
    raise GraphDigestMismatch(repository_id, graph_file, expected_sha256 or "", "unstable-read")
