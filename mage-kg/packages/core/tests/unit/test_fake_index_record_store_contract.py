import pytest
from mage_core.index.store import IndexStore
from mage_core.testing.index.store import FakeIndexStore, IndexStoreContract


class TestFakeIndexStoreContract(IndexStoreContract):
    @pytest.fixture
    def store(self) -> IndexStore:
        return FakeIndexStore()
