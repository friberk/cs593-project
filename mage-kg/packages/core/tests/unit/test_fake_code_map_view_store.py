from datetime import UTC, datetime

import pytest
from mage_core.repositories import Repository
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.testing.viewstate import CodeMapViewStoreContract, FakeCodeMapViewStore, Seed
from mage_core.viewstate import CodeMapViewStore


@pytest.fixture
def repositories() -> FakeRepositoryStore:
    return FakeRepositoryStore()


@pytest.fixture
def fake(repositories: FakeRepositoryStore) -> FakeCodeMapViewStore:
    return FakeCodeMapViewStore(repositories)


class TestFakeCodeMapViewStoreContract(CodeMapViewStoreContract):
    @pytest.fixture
    def store(self, fake: FakeCodeMapViewStore) -> CodeMapViewStore:
        return fake

    @pytest.fixture
    def seed_repository(self, repositories: FakeRepositoryStore) -> Seed:
        async def seed(repository_id: str) -> None:
            if await repositories.get(repository_id) is None:
                await repositories.add(
                    Repository(
                        repository_id,
                        repository_id,
                        f"/work/{repository_id}",
                        datetime(2026, 10, 28, 9, 0, tzinfo=UTC),
                    )
                )

        return seed

    @pytest.fixture
    def remove_repository(
        self, repositories: FakeRepositoryStore, fake: FakeCodeMapViewStore
    ) -> Seed:
        async def remove(repository_id: str) -> None:
            await repositories.remove(repository_id)
            fake.remove_repository(repository_id)

        return remove
