import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from mage_core.events import EventFeed, EventType, RunEvent
from mage_core.testing.events import EventFeedContract
from mage_infra.events.feed import InProcessEventFeed


def _event(event_id: int) -> RunEvent:
    return RunEvent(
        id=event_id,
        run_id="run_a",
        repository_id="repo_a",
        type=EventType.RUN_STARTED,
        payload={},
        at=datetime(2026, 10, 28, 9, 0, tzinfo=UTC),
    )


class TestInProcessEventFeedContract(EventFeedContract):
    @pytest.fixture
    def make_feed(self) -> Callable[[int], EventFeed]:
        return lambda buffer: InProcessEventFeed(buffer=buffer)


async def test_closing_one_subscription_leaves_the_others_receiving() -> None:
    feed = InProcessEventFeed()
    closed = feed.subscribe()
    open_ = feed.subscribe()

    closed.close()
    feed.publish(_event(1))

    assert await open_.next(timeout_s=1) == _event(1)
    assert await closed.next(timeout_s=0.05) is None


async def test_publishing_survives_a_subscriber_whose_event_loop_has_closed() -> None:
    feed = InProcessEventFeed()

    def subscribe_on_a_loop_that_then_closes() -> None:
        async def subscribe() -> None:
            feed.subscribe()

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(subscribe())
        finally:
            loop.close()

    await asyncio.to_thread(subscribe_on_a_loop_that_then_closes)
    live = feed.subscribe()

    feed.publish(_event(1))
    feed.publish(_event(2))

    assert [await live.next(timeout_s=1) for _ in range(2)] == [_event(1), _event(2)]
