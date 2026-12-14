"""Test support for the `RunEventLog` and `EventFeed` ports: in-memory fakes and the contracts every
log and feed meet.

Each adapter's tests subclass `RunEventLogContract` (overriding `make_log` and `seed_run`) or
`EventFeedContract` (overriding `make_feed`) as `Test<Adapter>Contract`.
"""

import asyncio
import copy
import json
import threading
import time
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime

import pytest

from mage_core.events import EventFeed, EventType, NewEvent, RunEvent, RunEventLog, Subscription
from mage_core.json import JsonValue

_AT = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


class _FakeSubscription:
    """A bounded queue on the event loop that subscribed. A publish from that loop delivers at
    once; one from any other thread is handed over with `call_soon_threadsafe`."""

    def __init__(self, buffer: int, on_close: Callable[[_FakeSubscription], None]) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[RunEvent] = asyncio.Queue(maxsize=buffer)
        self._on_close = on_close
        self._lagged = False

    @property
    def lagged(self) -> bool:
        return self._lagged

    def offer(self, event: RunEvent) -> None:
        if _running_loop() is self._loop:
            self._deliver(event)
        else:
            self._loop.call_soon_threadsafe(self._deliver, event)

    def _deliver(self, event: RunEvent) -> None:
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._lagged = True
        except asyncio.QueueShutDown:
            pass  # closed while the event was on its way from another thread

    def close(self) -> None:
        self._on_close(self)
        self._queue.shutdown(immediate=True)

    async def next(self, timeout_s: float) -> RunEvent | None:
        try:
            async with asyncio.timeout(timeout_s):
                return await self._queue.get()
        except TimeoutError, asyncio.QueueShutDown:
            return None

    def __aiter__(self) -> _FakeSubscription:
        return self

    async def __anext__(self) -> RunEvent:
        try:
            return await self._queue.get()
        except asyncio.QueueShutDown:
            raise StopAsyncIteration from None


class FakeEventFeed:
    """An `EventFeed` with a bounded buffer of `buffer` events per subscriber. A full buffer marks
    that subscription lagged and drops the event, so a slow subscriber never blocks a publisher."""

    def __init__(self, *, buffer: int = 1000) -> None:
        self._buffer = buffer
        self._lock = threading.Lock()
        self._subscriptions: dict[_FakeSubscription, None] = {}

    def publish(self, event: RunEvent) -> None:
        with self._lock:
            subscriptions = list(self._subscriptions)
        for subscription in subscriptions:
            subscription.offer(event)

    @property
    def subscriber_count(self) -> int:
        """How many subscriptions are open. Not part of the port."""
        with self._lock:
            return len(self._subscriptions)

    def subscribe(self) -> Subscription:
        subscription = _FakeSubscription(self._buffer, self._discard)
        with self._lock:
            self._subscriptions[subscription] = None
        return subscription

    def _discard(self, subscription: _FakeSubscription) -> None:
        with self._lock:
            self._subscriptions.pop(subscription, None)


class FakeRunEventLog:
    """A `RunEventLog` in a list.

    An append takes the next id from a counter that never goes back, then "commits": it yields to
    the event loop once, plus once per 64 bytes of payload, as a larger row takes longer to write.
    Only then is the event visible to `after` and published. The whole append holds one lock, so
    subscribers see events in id order and a key is recorded once, however uneven the commits.
    """

    def __init__(self, feed: EventFeed) -> None:
        self._feed = feed
        self._lock = asyncio.Lock()
        self._next_id = 1
        self._events: list[RunEvent] = []
        self._by_key: dict[str, RunEvent] = {}

    async def append(self, event: NewEvent) -> RunEvent:
        async with self._lock:
            first = self._by_key.get(event.dedupe_key)
            if first is not None:
                return first
            recorded = RunEvent(
                id=self._next_id,
                run_id=event.run_id,
                repository_id=event.repository_id,
                type=event.type,
                payload=copy.deepcopy(event.payload),
                at=datetime.now(UTC),
            )
            self._next_id += 1
            for _ in range(1 + len(json.dumps(recorded.payload)) // 64):
                await asyncio.sleep(0)
            self._events.append(recorded)
            self._by_key[event.dedupe_key] = recorded
            self._feed.publish(recorded)
            return recorded

    async def after(self, last_id: int, *, limit: int = 500) -> list[RunEvent]:
        return [event for event in self._events if event.id > last_id][:limit]

    async def last_id(self) -> int:
        return self._events[-1].id if self._events else 0

    def remove_run_events(self, run_ids: Collection[str]) -> None:
        """What the database's cascade does when runs are deleted: drop their events at once.
        Event ids are not reused. Not part of the port."""
        self._events = [event for event in self._events if event.run_id not in run_ids]
        self._by_key = {
            key: event for key, event in self._by_key.items() if event.run_id not in run_ids
        }


def _progress(done: int, *, run_id: str = "run_a", dedupe_key: str | None = None) -> NewEvent:
    return NewEvent(
        run_id=run_id,
        repository_id="repo_a",
        type=EventType.STEP_PROGRESS,
        payload={"step": "hash", "done": done, "total": 100},
        dedupe_key=dedupe_key or f"step.progress:{run_id}:hash:{done}",
    )


def _assorted() -> list[NewEvent]:
    """Events whose payloads hold strings, numbers, nulls and nested objects."""
    error: dict[str, JsonValue] = {"type": "commit-unreadable", "detail": "blob 0123abc is missing"}
    return [
        NewEvent("run_a", "repo_a", EventType.RUN_STARTED, {}, "run.started:run_a"),
        NewEvent(
            "run_a",
            "repo_a",
            EventType.STEP_STARTED,
            {"step": "list"},
            "step.started:run_a:list",
        ),
        _progress(7),
        NewEvent(
            "run_a",
            "repo_a",
            EventType.STEP_FINISHED,
            {"step": "hash", "status": "failed", "error": error},
            "step.finished:run_a:hash",
        ),
        NewEvent(
            "run_a",
            "repo_a",
            EventType.RUN_FINISHED,
            {"status": "failed", "error": error},
            "run.finished:run_a",
        ),
    ]


def _sized(done: int, size: int, *, dedupe_key: str | None = None) -> NewEvent:
    """A progress event whose payload carries `size` bytes of padding."""
    return NewEvent(
        run_id="run_a",
        repository_id="repo_a",
        type=EventType.STEP_PROGRESS,
        payload={"step": "hash", "done": done, "total": 100, "note": "x" * size},
        dedupe_key=dedupe_key or f"step.progress:run_a:hash:{done}",
    )


def _published(done: int) -> RunEvent:
    return RunEvent(
        id=done,
        run_id="run_a",
        repository_id="repo_a",
        type=EventType.STEP_PROGRESS,
        payload={"step": "hash", "done": done, "total": 100},
        at=_AT,
    )


class RunEventLogContract:
    """Behaviour every `RunEventLog` must show.

    Run events belong to a run, so a log backed by a database needs the parent rows first:
    `seed_run(run_id, repository_id)` creates them. An in-memory log makes it a no-op. The contract
    gives the log a `FakeEventFeed` and subscribes to it to see what the log publishes.

    Ordering under concurrency is only weakly observable from one event loop. The concurrent tests
    give appends uneven sizes, so a log whose commits take longer for larger events publishes out of
    id order unless it commits and publishes under one lock. A real database may still finish its
    commits in the order they were sent and so hide the fault: the SQLite adapter's own tests add
    uneven commit delays or a publish from another thread (Phase 3, Task 7).
    """

    @pytest.fixture
    def make_log(self) -> Callable[[EventFeed], RunEventLog]:
        raise NotImplementedError("override with a function that makes an empty log over a feed")

    @pytest.fixture
    def seed_run(self) -> Callable[[str, str], Awaitable[None]]:
        raise NotImplementedError("override with a function that creates a run and its repository")

    @pytest.fixture
    def feed(self) -> EventFeed:
        return FakeEventFeed()

    @pytest.fixture
    async def log(
        self,
        make_log: Callable[[EventFeed], RunEventLog],
        seed_run: Callable[[str, str], Awaitable[None]],
        feed: EventFeed,
    ) -> RunEventLog:
        await seed_run("run_a", "repo_a")
        return make_log(feed)

    async def test_last_id_is_zero_for_an_empty_log(self, log: RunEventLog) -> None:
        assert await log.last_id() == 0

    async def test_append_assigns_increasing_ids(self, log: RunEventLog) -> None:
        new_events = [_progress(done) for done in (1, 2, 3)]

        appended = [await log.append(event) for event in new_events]

        ids = [event.id for event in appended]
        assert ids == sorted(set(ids))
        assert await log.last_id() == ids[-1]
        assert [(e.run_id, e.repository_id, e.type, e.payload) for e in appended] == [
            (e.run_id, e.repository_id, e.type, e.payload) for e in new_events
        ]

    async def test_append_stamps_the_time_in_utc(self, log: RunEventLog) -> None:
        event = await log.append(_progress(1))

        assert event.at.tzinfo is UTC

    async def test_repository_events_need_no_run(self, log: RunEventLog) -> None:
        new_event = NewEvent(
            None,
            "repo_z",
            EventType.REPOSITORY_ADDED,
            {"repository_id": "repo_z"},
            "repository.added:repo_z",
        )

        event = await log.append(new_event)

        assert (event.run_id, event.repository_id) == (None, "repo_z")
        assert await log.after(0) == [event]

    async def test_duplicate_dedupe_key_returns_the_first_event(self, log: RunEventLog) -> None:
        first = await log.append(_progress(1, dedupe_key="same"))

        again = await log.append(_progress(2, dedupe_key="same"))

        assert again == first
        assert await log.after(0) == [first]

    async def test_after_returns_events_after_an_id_in_order(self, log: RunEventLog) -> None:
        appended = [await log.append(event) for event in _assorted()]

        assert await log.after(0) == appended
        assert await log.after(appended[1].id) == appended[2:]
        assert await log.after(appended[-1].id) == []

    async def test_after_honours_the_limit(self, log: RunEventLog) -> None:
        appended = [await log.append(_progress(done)) for done in (1, 2, 3)]

        assert await log.after(0, limit=2) == appended[:2]

    async def test_appended_events_are_published_in_id_order(
        self, log: RunEventLog, feed: EventFeed
    ) -> None:
        subscription = feed.subscribe()

        appended = [await log.append(event) for event in _assorted()]

        assert [await subscription.next(timeout_s=1) for _ in appended] == appended

    async def test_duplicates_are_not_published(self, log: RunEventLog, feed: EventFeed) -> None:
        subscription = feed.subscribe()

        first = await log.append(_progress(1, dedupe_key="same"))
        await log.append(_progress(2, dedupe_key="same"))

        assert await subscription.next(timeout_s=1) == first
        assert await subscription.next(timeout_s=0.05) is None

    async def test_concurrent_appends_publish_in_id_order(
        self, log: RunEventLog, feed: EventFeed
    ) -> None:
        subscription = feed.subscribe()
        # The first appends are the largest, so the slowest commits hold the lowest ids: a log that
        # published outside its lock would publish a later id first.
        new_events = [_sized(done, 64 * (50 - done)) for done in range(50)]

        appended = await asyncio.gather(*(log.append(event) for event in new_events))

        received = [await subscription.next(timeout_s=1) for _ in appended]
        assert received == sorted(appended, key=lambda event: event.id)

    async def test_concurrent_appends_of_one_key_record_and_publish_it_once(
        self, log: RunEventLog, feed: EventFeed
    ) -> None:
        subscription = feed.subscribe()

        first, second = await asyncio.gather(
            log.append(_sized(1, 640, dedupe_key="same")),
            log.append(_sized(2, 0, dedupe_key="same")),
        )

        assert first == second
        assert await log.after(0) == [first]
        assert await subscription.next(timeout_s=1) == first
        assert await subscription.next(timeout_s=0.05) is None

    async def test_the_log_keeps_each_payload_as_appended(self, log: RunEventLog) -> None:
        error: dict[str, JsonValue] = {"type": "commit-unreadable", "detail": "blob 0123abc"}
        payload: dict[str, JsonValue] = {"step": "hash", "status": "failed", "error": error}
        appended = await log.append(
            NewEvent(
                "run_a",
                "repo_a",
                EventType.STEP_FINISHED,
                payload,
                "step.finished:run_a:hash",
            )
        )

        payload["status"] = "succeeded"  # the caller reuses its objects afterwards
        error["detail"] = "changed"

        expected: dict[str, JsonValue] = {
            "step": "hash",
            "status": "failed",
            "error": {"type": "commit-unreadable", "detail": "blob 0123abc"},
        }
        assert appended.payload == expected
        assert [event.payload for event in await log.after(0)] == [expected]


class EventFeedContract:
    """Behaviour every `EventFeed` must show."""

    @pytest.fixture
    def make_feed(self) -> Callable[[int], EventFeed]:
        raise NotImplementedError(
            "override with a function that makes a feed buffering that many events per subscriber"
        )

    async def test_subscriber_receives_published_events(
        self, make_feed: Callable[[int], EventFeed]
    ) -> None:
        feed = make_feed(1000)
        subscription = feed.subscribe()
        events = [_published(done) for done in (1, 2, 3)]

        for event in events:
            feed.publish(event)

        received: list[RunEvent] = []
        async with asyncio.timeout(1):
            async for event in subscription:
                received.append(event)
                if len(received) == len(events):
                    break
        assert received == events

    async def test_closed_subscription_receives_nothing(
        self, make_feed: Callable[[int], EventFeed]
    ) -> None:
        feed = make_feed(1000)
        subscription = feed.subscribe()

        subscription.close()
        feed.publish(_published(1))

        assert await subscription.next(timeout_s=0.05) is None
        async with asyncio.timeout(1):
            assert [event async for event in subscription] == []

    async def test_closing_ends_a_waiting_iteration(
        self, make_feed: Callable[[int], EventFeed]
    ) -> None:
        subscription = make_feed(1000).subscribe()
        started = asyncio.Event()

        async def drain() -> list[RunEvent]:
            started.set()
            return [event async for event in subscription]

        drained = asyncio.create_task(drain())
        await started.wait()  # by now `drain` waits for the next event
        subscription.close()

        async with asyncio.timeout(1):
            assert await drained == []

    async def test_next_returns_none_after_its_timeout(
        self, make_feed: Callable[[int], EventFeed]
    ) -> None:
        subscription = make_feed(1000).subscribe()

        assert await subscription.next(timeout_s=0.01) is None

    async def test_a_slow_subscriber_is_marked_lagged_not_blocking(
        self, make_feed: Callable[[int], EventFeed]
    ) -> None:
        feed = make_feed(2)
        slow = feed.subscribe()
        fast = feed.subscribe()

        for done in range(1, 6):  # more than the slow subscriber's buffer holds
            feed.publish(_published(done))
            assert await fast.next(timeout_s=1) == _published(done)

        assert slow.lagged
        assert not fast.lagged

    async def test_publish_from_another_thread_is_delivered(
        self, make_feed: Callable[[int], EventFeed]
    ) -> None:
        feed = make_feed(1000)
        subscription = feed.subscribe()
        events = [_published(done) for done in (1, 2, 3)]

        def publish_all() -> None:
            # Not synchronisation: a correct feed passes without this pause. It lets the loop go
            # idle first, which is when a hand-over that skips `call_soon_threadsafe` goes unseen.
            time.sleep(0.05)
            for event in events:
                feed.publish(event)

        publisher = threading.Thread(target=publish_all)
        first = asyncio.create_task(subscription.next(timeout_s=2))
        await asyncio.sleep(0)  # `first` now waits on the otherwise idle loop
        started = time.monotonic()
        publisher.start()
        received = [await first]
        waited_s = time.monotonic() - started
        await asyncio.to_thread(publisher.join)
        received += [await subscription.next(timeout_s=1) for _ in events[1:]]

        assert received == events
        # A hand-over without `call_soon_threadsafe` never wakes the idle loop, so the event would
        # only surface when the subscription's own timeout fires.
        assert waited_s < 1.0
