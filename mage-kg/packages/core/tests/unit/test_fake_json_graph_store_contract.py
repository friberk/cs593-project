from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.index.graph import (
    GraphDigestMismatch,
    GraphStore,
    IndexSupersededError,
)
from mage_core.index.model import VersionLabel
from mage_core.testing.index.graph import (
    EMPTY_GRAPH,
    SMALL_GRAPH,
    FakeGraphStore,
    GraphStoreContract,
)

_SMALL = Path("small/graph.json")
_EMPTY = Path("empty/graph.json")


class TestFakeGraphStoreContract(GraphStoreContract):
    @pytest.fixture
    async def store(self) -> AsyncIterator[GraphStore]:
        store = FakeGraphStore(files={_SMALL: SMALL_GRAPH, _EMPTY: EMPTY_GRAPH})
        yield store
        await store.close()

    @pytest.fixture
    def graph_file(self) -> Path:
        return _SMALL

    @pytest.fixture
    def empty_graph_file(self) -> Path:
        return _EMPTY


async def test_fake_graph_store_detects_stat_stamp_drift_and_digest_match() -> None:
    store = FakeGraphStore(
        files={_SMALL: SMALL_GRAPH},
        digests={_SMALL: "a" * 64},
        stamps={_SMALL: (100, 200)},
    )
    await store.load("r1", VersionLabel("v1"), _SMALL, expected_sha256="a" * 64)
    snap = await store.snapshot("r1")
    assert snap is not None
    assert snap.stat_stamp == (100, 200)
    found = await store.search_snapshot(snap, "charge", limit=5)
    assert found is not None
    assert found[0].label == "charge()"

    with pytest.raises(GraphDigestMismatch):
        await store.load("r1", VersionLabel("v2"), _SMALL, expected_sha256="b" * 64)

    store.stamps[_SMALL] = (101, 200)
    assert await store.search_snapshot(snap, "charge", limit=5) is None
    with pytest.raises(IndexSupersededError):
        await store.search("r1", "charge", limit=5)
