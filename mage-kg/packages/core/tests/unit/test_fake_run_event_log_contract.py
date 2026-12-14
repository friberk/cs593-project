from collections.abc import Awaitable, Callable

import pytest
from mage_core.events import EventFeed, RunEventLog
from mage_core.testing.events import FakeRunEventLog, RunEventLogContract


class TestFakeRunEventLogContract(RunEventLogContract):
    @pytest.fixture
    def make_log(self) -> Callable[[EventFeed], RunEventLog]:
        return FakeRunEventLog

    @pytest.fixture
    def seed_run(self) -> Callable[[str, str], Awaitable[None]]:
        async def seed(run_id: str, repository_id: str) -> None:
            """The fake has no parent rows to create."""

        return seed
