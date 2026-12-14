import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import cast

import pytest
from mage_core.events import EventFeed, EventType, NewEvent, RunEventLog
from mage_core.runs import RunNotFound
from mage_core.testing.events import FakeEventFeed, RunEventLogContract
from mage_infra.db.sqlite import SqliteDatabase
from mage_infra.stores.events import SqliteRunEventLog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


def _progress(done: int) -> NewEvent:
    return NewEvent(
        run_id="run_a",
        repository_id="repo_a",
        type=EventType.STEP_PROGRESS,
        payload={"step": "hash", "done": done, "total": 100},
        dedupe_key=f"step.progress:run_a:hash:{done}",
    )


class _LateToLeave:
    """A writer whose transactions each take a set time to finish after they commit.

    The first transaction to commit takes `delays[0]`, the second `delays[1]`, and so on. A log
    that publishes once its transaction has finished, without holding a lock from before the
    transaction began, publishes the later commits first: SQLite itself hands out the write lock
    one transaction at a time, so no commit can overtake another, but what follows a commit can.
    """

    def __init__(self, writer: AsyncEngine, delays: list[float]) -> None:
        self._writer = writer
        self._delays = delays

    @asynccontextmanager
    async def begin(self) -> AsyncGenerator[AsyncConnection]:
        async with self._writer.begin() as connection:
            yield connection
        await asyncio.sleep(self._delays.pop(0))


class TestSqliteRunEventLogContract(RunEventLogContract):
    @pytest.fixture
    def make_log(self, migrated_database: SqliteDatabase) -> Callable[[EventFeed], RunEventLog]:
        return lambda feed: SqliteRunEventLog(migrated_database, feed)

    @pytest.fixture
    def seed_run(
        self, insert_run: Callable[[str, str], Awaitable[None]]
    ) -> Callable[[str, str], Awaitable[None]]:
        return insert_run

    async def test_appending_to_a_removed_run_raises_run_not_found_and_records_nothing(
        self, log: RunEventLog, feed: EventFeed
    ) -> None:
        subscription = feed.subscribe()
        event = NewEvent("run_gone", "repo_a", EventType.RUN_STARTED, {}, "run.started:run_gone")

        with pytest.raises(RunNotFound) as raised:
            await log.append(event)

        assert raised.value.run_id == "run_gone"
        assert await log.last_id() == 0
        assert await subscription.next(timeout_s=0.05) is None


async def test_concurrent_appends_publish_in_id_order_whatever_follows_each_commit(
    migrated_database: SqliteDatabase, insert_run: Callable[[str, str], Awaitable[None]]
) -> None:
    await insert_run("run_a", "repo_a")
    feed = FakeEventFeed()
    late = _LateToLeave(migrated_database.writer, delays=[0.3, 0.2, 0.1, 0.0])
    database = SqliteDatabase(reader=migrated_database.reader, writer=cast(AsyncEngine, late))
    log = SqliteRunEventLog(database, feed)
    subscription = feed.subscribe()

    appended = await asyncio.gather(*(log.append(_progress(done)) for done in range(4)))

    received = [await subscription.next(timeout_s=1) for _ in appended]
    assert received == sorted(appended, key=lambda event: event.id)
