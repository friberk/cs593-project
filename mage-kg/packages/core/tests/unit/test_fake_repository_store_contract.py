import pytest
from mage_core.repositories import RepositoryStore
from mage_core.testing.repositories import FakeRepositoryStore, RepositoryStoreContract


class TestFakeRepositoryStoreContract(RepositoryStoreContract):
    @pytest.fixture
    def store(self) -> RepositoryStore:
        return FakeRepositoryStore()
