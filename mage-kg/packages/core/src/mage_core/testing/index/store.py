"""Test support for the `IndexStore` port: an in-memory fake and the contract every store meets.

Each adapter's tests subclass `IndexStoreContract` as `Test<Adapter>Contract` and override `store`.
"""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

import pytest

from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.index.store import IndexStore
from mage_core.repositories import RepositoryId


@dataclass
class FakeIndexStore:
    """An `IndexStore` that keeps the records in a dict."""

    _records: dict[RepositoryId, Index] = field(default_factory=dict)

    async def get(self, repository_id: RepositoryId) -> Index | None:
        return self._records.get(repository_id)

    async def put(self, index: Index) -> None:
        self._records[index.repository_id] = index

    async def remove(self, repository_id: RepositoryId) -> None:
        self._records.pop(repository_id, None)


def an_index(repository_id: RepositoryId = "r1", label: str = "v1") -> Index:
    return Index(
        repository_id=repository_id,
        version_label=VersionLabel(label),
        graphify_version="0.9.105",
        indexed_at=datetime(2026, 11, 17, 9, 30, tzinfo=UTC),
        counts=IndexCounts(
            files=3,
            code_files=2,
            nodes=10,
            relations=7,
            relations_dropped=1,
            rationale_stripped=0,
            failed_sources=0,
            skipped_sources=1,
        ),
        diagnostics=IndexDiagnostics(
            unclassified=("a.bin",),
            sensitive=(".env",),
            ignored=("dist",),
            pruned_dirs=("node_modules",),
            walk_errors=(),
        ),
        kept=("src/a.py", "src/b.py"),
    )


class IndexStoreContract:
    """Behaviour every `IndexStore` must show."""

    @pytest.fixture
    def store(self) -> IndexStore:
        raise NotImplementedError("override with an empty store")

    async def test_get_is_none_before_any_put(self, store: IndexStore) -> None:
        assert await store.get("r1") is None

    async def test_put_then_get_returns_the_same_index(self, store: IndexStore) -> None:
        index = an_index()

        await store.put(index)

        assert await store.get("r1") == index

    async def test_a_second_put_replaces_the_first(self, store: IndexStore) -> None:
        await store.put(an_index(label="v1"))
        second = replace(an_index(label="v2"), kept=("only.py",))

        await store.put(second)

        assert await store.get("r1") == second

    async def test_remove_forgets_the_index(self, store: IndexStore) -> None:
        await store.put(an_index())

        await store.remove("r1")

        assert await store.get("r1") is None

    async def test_remove_of_an_unknown_repository_is_quiet(self, store: IndexStore) -> None:
        await store.remove("nobody")

        assert await store.get("nobody") is None

    async def test_indexes_of_two_repositories_do_not_mix(self, store: IndexStore) -> None:
        one, two = an_index("r1", "v1"), an_index("r2", "v2")
        await store.put(one)
        await store.put(two)

        await store.remove("r1")

        assert await store.get("r1") is None
        assert await store.get("r2") == two
