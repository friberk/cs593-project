import pytest
from mage_core.repositories import RepositoryFolders
from mage_core.testing.folders import (
    FakeRepositoryFolders,
    Holds,
    RepositoryFoldersContract,
    Seed,
)


@pytest.fixture
def fake() -> FakeRepositoryFolders:
    return FakeRepositoryFolders()


class TestFakeRepositoryFoldersContract(RepositoryFoldersContract):
    @pytest.fixture
    def folders(self, fake: FakeRepositoryFolders) -> RepositoryFolders:
        return fake

    @pytest.fixture
    def seed(self, fake: FakeRepositoryFolders) -> Seed:
        return fake.seed

    @pytest.fixture
    def holds(self, fake: FakeRepositoryFolders) -> Holds:
        return fake.holds
