import hashlib
import os
import threading
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.index.graph import (
    GraphDigestMismatch,
    GraphSnapshot,
    GraphStore,
    IndexSupersededError,
)
from mage_core.index.model import VersionLabel
from mage_core.testing.index.graph import GraphStoreContract, write_small_repository
from mage_indexing.graphify_adapter import (
    GRAPH_FILE,
    GraphTooLarge,
    RawGraph,
    build_index,
    read_graph,
)
from mage_infra.index.graph_store import JsonGraphStore

# graphify keeps one word-count index per process, bound to the first cache root it sees, and warns
# when a later call names another (graphify.cache._ensure_stat_index); each test indexes its own.
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


def index(folder: Path, out: Path) -> Path:
    build_index(folder, out, on_phase=lambda phase: None)
    return out / GRAPH_FILE


@pytest.fixture
async def json_store() -> AsyncIterator[JsonGraphStore]:
    store = JsonGraphStore()
    yield store
    await store.close()


@pytest.fixture
def small_graph_file(tmp_path: Path) -> Path:
    return index(write_small_repository(tmp_path / "repo"), tmp_path / "out")


class TestJsonGraphStoreContract(GraphStoreContract):
    @pytest.fixture
    def store(self, json_store: JsonGraphStore) -> GraphStore:
        return json_store

    @pytest.fixture
    def graph_file(self, small_graph_file: Path) -> Path:
        return small_graph_file

    @pytest.fixture
    def empty_graph_file(self, tmp_path: Path) -> Path:
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
        return index(tmp_path / "docs", tmp_path / "empty-out")


async def test_a_load_that_fails_keeps_the_graph_before_it(
    json_store: JsonGraphStore,
    small_graph_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await json_store.load("r1", VersionLabel("v1"), small_graph_file)
    monkeypatch.setattr("mage_indexing.graphify_adapter.MAX_GRAPH_BYTES", 10)

    with pytest.raises(GraphTooLarge):
        await json_store.load("r1", VersionLabel("v2"), small_graph_file)

    assert await json_store.version("r1") == VersionLabel("v1")


async def test_loads_run_on_one_worker_thread(
    json_store: JsonGraphStore, small_graph_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []

    def recording_read(graph_file: Path) -> RawGraph:
        threads.append(threading.current_thread())
        return read_graph(graph_file)

    monkeypatch.setattr("mage_infra.index.graph_store.read_graph", recording_read)

    await json_store.load("r1", VersionLabel("v1"), small_graph_file)
    await json_store.load("r2", VersionLabel("v1"), small_graph_file)

    assert len(threads) == 2
    assert threads[0] is threads[1]
    # the store's own worker, not a pool the event loop shares
    assert threads[0].name.startswith("graph-store")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stat_stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


def _drift_file(path: Path) -> None:
    st = path.stat()
    path.write_bytes(path.read_bytes() + b"\n")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))


async def test_load_verifies_expected_sha256_and_refuses_mismatch(
    json_store: JsonGraphStore, small_graph_file: Path
) -> None:
    actual = _file_sha256(small_graph_file)

    await json_store.load("r1", VersionLabel("v1"), small_graph_file, expected_sha256=actual)
    assert await json_store.version("r1") == VersionLabel("v1")

    with pytest.raises(GraphDigestMismatch):
        await json_store.load("r1", VersionLabel("v2"), small_graph_file, expected_sha256="0" * 64)
    assert await json_store.version("r1") == VersionLabel("v1")

    with pytest.raises(GraphDigestMismatch):
        await json_store.load("r2", VersionLabel("v2"), small_graph_file, expected_sha256="0" * 64)
    assert await json_store.snapshot("r2") is None


async def test_snapshot_and_search_snapshot_detect_stat_stamp_drift_and_preserve_provenance(
    json_store: JsonGraphStore, small_graph_file: Path
) -> None:
    await json_store.load("r1", VersionLabel("v1"), small_graph_file)
    snap = await json_store.snapshot("r1")
    assert isinstance(snap, GraphSnapshot)
    assert snap.stat_stamp == _stat_stamp(small_graph_file)
    assert snap.graph_path == small_graph_file
    assert snap.version_label == VersionLabel("v1")

    out_rels, _ = snap.loaded_graph.detailed_relations("app_main_run")
    assert any(
        rel.relation == "calls"
        and rel.confidence == "EXTRACTED"
        and rel.source_location == "L5"
        and target.id == "app_pay_charge"
        for rel, target in out_rels
    )

    found = await json_store.search_snapshot(snap, "charge", limit=5)
    assert found is not None
    assert found[0].label == "charge()"

    _drift_file(small_graph_file)

    assert await json_store.search_snapshot(snap, "charge", limit=5) is None
    with pytest.raises(IndexSupersededError):
        await json_store.search("r1", "charge", limit=5)
