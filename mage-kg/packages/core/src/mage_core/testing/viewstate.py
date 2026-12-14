"""Test support for the `CodeMapViewStore` port: `FakeCodeMapViewStore`, and
`CodeMapViewStoreContract` (fixtures `store`, `seed_repository` and `remove_repository`).

Each adapter's tests subclass `CodeMapViewStoreContract` as `Test<Adapter>Contract` and override
the fixtures.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest

from mage_core.repositories import RepositoryId, RepositoryNotFound, RepositoryStore
from mage_core.viewstate import CodeMapView, CodeMapViewStore

type Seed = Callable[[str], Awaitable[None]]


class FakeCodeMapViewStore:
    """A `CodeMapViewStore` that keeps views in a dict. A repository is known when `repositories`
    holds it (the foreign key a database store enforces)."""

    def __init__(self, repositories: RepositoryStore) -> None:
        self._repositories = repositories
        self._views: dict[RepositoryId, CodeMapView] = {}

    async def get(self, repository_id: RepositoryId) -> CodeMapView | None:
        return self._views.get(repository_id)

    async def put(self, view: CodeMapView) -> None:
        if await self._repositories.get(view.repository_id) is None:
            raise RepositoryNotFound(view.repository_id)
        self._views[view.repository_id] = view

    def remove_repository(self, repository_id: RepositoryId) -> None:
        """What the database's cascade does when a repository row is deleted. Not part of the
        port."""
        self._views.pop(repository_id, None)


_VIEW_A = '{"version":1,"positions":{"py:mod:shop.a":[12,32]}}'
_VIEW_B = '{"version":1,"expanded":["dir:src"]}'
_AT = datetime(2026, 11, 1, 9, 0, 0, 123456, tzinfo=UTC)


def a_view(
    repository_id: str = "repo_a", document: str = _VIEW_A, *, minute: int = 0
) -> CodeMapView:
    """A view for seeding and comparing."""
    return CodeMapView(repository_id, document, _AT.replace(minute=minute))


class CodeMapViewStoreContract:
    """Behaviour every `CodeMapViewStore` must show.

    `seed_repository` makes a repository known to the store (the fake's repository store, SQLite's
    `repositories` row) and `remove_repository` removes one the way removal does (the fake's
    cascade, SQLite's delete). Seeding a repository again after removing it makes it known anew.
    """

    @pytest.fixture
    def store(self) -> CodeMapViewStore:
        raise NotImplementedError("override with an empty store")

    @pytest.fixture
    def seed_repository(self) -> Seed:
        raise NotImplementedError("override with how a repository becomes known to the store")

    @pytest.fixture
    def remove_repository(self) -> Seed:
        raise NotImplementedError("override with how a repository is removed")

    async def test_get_is_none_until_a_view_is_put(
        self, store: CodeMapViewStore, seed_repository: Seed
    ) -> None:
        await seed_repository("repo_a")

        assert await store.get("repo_a") is None

    async def test_put_then_get_reads_the_document_back_exactly(
        self, store: CodeMapViewStore, seed_repository: Seed
    ) -> None:
        await seed_repository("repo_a")
        view = a_view()

        await store.put(view)

        read = await store.get("repo_a")
        assert read == view
        assert read is not None
        assert read.document == _VIEW_A
        assert read.updated_at == _AT

    async def test_a_second_put_replaces_the_first(
        self, store: CodeMapViewStore, seed_repository: Seed
    ) -> None:
        await seed_repository("repo_a")
        await store.put(a_view(document=_VIEW_A))
        second = a_view(document=_VIEW_B, minute=5)

        await store.put(second)

        assert await store.get("repo_a") == second

    async def test_views_are_kept_per_repository(
        self, store: CodeMapViewStore, seed_repository: Seed
    ) -> None:
        await seed_repository("repo_a")
        await seed_repository("repo_b")
        first = a_view("repo_a", _VIEW_A)
        second = a_view("repo_b", _VIEW_B, minute=5)

        await store.put(first)
        await store.put(second)

        assert await store.get("repo_a") == first
        assert await store.get("repo_b") == second

    async def test_put_for_an_unknown_repository_is_repository_not_found_and_writes_nothing(
        self, store: CodeMapViewStore, seed_repository: Seed
    ) -> None:
        with pytest.raises(RepositoryNotFound) as raised:
            await store.put(a_view("repo_a"))

        assert raised.value.repository_id == "repo_a"
        await seed_repository("repo_a")
        assert await store.get("repo_a") is None

    async def test_removing_the_repository_removes_its_view(
        self, store: CodeMapViewStore, seed_repository: Seed, remove_repository: Seed
    ) -> None:
        await seed_repository("repo_a")
        await seed_repository("repo_b")
        kept = a_view("repo_b", _VIEW_B)
        await store.put(a_view("repo_a"))
        await store.put(kept)

        await remove_repository("repo_a")

        await seed_repository("repo_a")
        assert await store.get("repo_a") is None
        assert await store.get("repo_b") == kept

    async def test_a_document_with_non_ascii_ids_round_trips(
        self, store: CodeMapViewStore, seed_repository: Seed
    ) -> None:
        await seed_repository("repo_a")
        document = (
            '{"version":1,"positions":{"py:mod:café.naïve":[1.5,-2]},"pins":{"dir:日本":null}}'
        )

        await store.put(a_view(document=document))

        read = await store.get("repo_a")
        assert read is not None
        assert read.document == document
