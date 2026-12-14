"""Test support for the `RepositoryStore` port: an in-memory fake and the contract every store
meets.

Each adapter's tests subclass `RepositoryStoreContract` as `Test<Adapter>Contract` and override the
`store` fixture.
"""

from datetime import UTC, datetime

import pytest

from mage_core.repositories import (
    Repository,
    RepositoryAlreadyAdded,
    RepositoryNotFound,
    RepositoryStore,
)


class FakeRepositoryStore:
    """A `RepositoryStore` that keeps repositories in a dict, in insertion order."""

    def __init__(self) -> None:
        self._repositories: dict[str, Repository] = {}

    async def add(self, repository: Repository) -> None:
        existing = await self.get_by_path(repository.path)
        if existing is not None:
            raise RepositoryAlreadyAdded(existing.id, repository.path)
        self._repositories[repository.id] = repository

    async def get(self, repository_id: str) -> Repository | None:
        return self._repositories.get(repository_id)

    async def get_by_path(self, path: str) -> Repository | None:
        return next((r for r in self._repositories.values() if r.path == path), None)

    async def list_all(self) -> list[Repository]:
        return list(self._repositories.values())

    async def remove(self, repository_id: str) -> None:
        if repository_id not in self._repositories:
            raise RepositoryNotFound(repository_id)
        del self._repositories[repository_id]


def _repository(repository_id: str, path: str, minute: int) -> Repository:
    return Repository(
        id=repository_id,
        name=path.rsplit("/", 1)[-1],
        path=path,
        added_at=datetime(2026, 10, 28, 9, minute, tzinfo=UTC),
    )


class RepositoryStoreContract:
    """Behaviour every `RepositoryStore` must show."""

    @pytest.fixture
    def store(self) -> RepositoryStore:
        raise NotImplementedError("override with an empty store")

    async def test_added_repository_can_be_read_back(self, store: RepositoryStore) -> None:
        repository = _repository("repo_a", "/work/alpha", 0)

        await store.add(repository)

        assert await store.get("repo_a") == repository

    async def test_an_unknown_repository_is_none(self, store: RepositoryStore) -> None:
        assert await store.get("repo_missing") is None

    async def test_lists_repositories_in_the_order_added(self, store: RepositoryStore) -> None:
        # ids and paths sort differently from the order added, so sorting by either would fail
        first = _repository("repo_z", "/work/zulu", 0)
        second = _repository("repo_m", "/work/mike", 1)
        third = _repository("repo_a", "/work/alpha", 2)
        for repository in (first, second, third):
            await store.add(repository)

        assert await store.list_all() == [first, second, third]

    async def test_finds_a_repository_by_path(self, store: RepositoryStore) -> None:
        repository = _repository("repo_a", "/work/alpha", 0)
        await store.add(repository)

        assert await store.get_by_path("/work/alpha") == repository
        assert await store.get_by_path("/work/beta") is None

    async def test_adding_the_same_path_twice_raises_already_added(
        self, store: RepositoryStore
    ) -> None:
        await store.add(_repository("repo_a", "/work/alpha", 0))

        with pytest.raises(RepositoryAlreadyAdded) as raised:
            await store.add(_repository("repo_b", "/work/alpha", 1))

        assert raised.value.repository_id == "repo_a"
        assert raised.value.path == "/work/alpha"
        assert [r.id for r in await store.list_all()] == ["repo_a"]

    async def test_removing_an_unknown_repository_raises_not_found(
        self, store: RepositoryStore
    ) -> None:
        with pytest.raises(RepositoryNotFound) as raised:
            await store.remove("repo_missing")

        assert raised.value.repository_id == "repo_missing"

    async def test_removed_repository_is_gone(self, store: RepositoryStore) -> None:
        await store.add(_repository("repo_a", "/work/alpha", 0))
        await store.add(_repository("repo_b", "/work/beta", 1))

        await store.remove("repo_a")

        assert await store.get("repo_a") is None
        assert await store.get_by_path("/work/alpha") is None
        assert [r.id for r in await store.list_all()] == ["repo_b"]
