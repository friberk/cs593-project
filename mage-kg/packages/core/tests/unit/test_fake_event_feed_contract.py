from collections.abc import Callable

import pytest
from mage_core.events import EventFeed
from mage_core.testing.events import EventFeedContract, FakeEventFeed


class TestFakeEventFeedContract(EventFeedContract):
    @pytest.fixture
    def make_feed(self) -> Callable[[int], EventFeed]:
        return lambda buffer: FakeEventFeed(buffer=buffer)
