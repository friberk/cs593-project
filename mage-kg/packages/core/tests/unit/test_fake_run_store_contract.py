from collections.abc import Awaitable, Callable

import pytest
from mage_core.runs import RunStore
from mage_core.testing.runs import FakeRunStore, RunStoreContract


class TestFakeRunStoreContract(RunStoreContract):
    @pytest.fixture
    def store(self) -> RunStore:
        return FakeRunStore()

    @pytest.fixture
    def seed_repository(self) -> Callable[[str], Awaitable[None]]:
        async def seed(repository_id: str) -> None:
            """The fake has no parent rows to create."""

        return seed
