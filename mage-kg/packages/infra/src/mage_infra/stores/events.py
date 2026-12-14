"""The SQLite `RunEventLog`."""

import asyncio
import copy
from datetime import UTC, datetime
from typing import Any

from mage_core.events import EventFeed, EventType, NewEvent, RunEvent
from mage_core.runs import RunNotFound
from sqlalchemy import Row, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError

from mage_infra.db.schema import run_events
from mage_infra.db.sqlite import SqliteDatabase, violated_foreign_key


def _event(row: Row[*tuple[Any, ...]]) -> RunEvent:
    return RunEvent(
        id=row.id,
        run_id=row.run_id,
        repository_id=row.repository_id,
        type=EventType(row.type),
        payload=row.payload,
        at=row.at,
    )


class SqliteRunEventLog:
    """Records events in `run_events` and publishes each new one to `feed`.

    `append` commits and publishes under one lock, so subscribers see events in id order: SQLite
    hands out ids one write transaction at a time, but nothing else orders what follows a commit.
    The lock belongs to the event loop that calls `append`, which is the engine's one loop.
    """

    def __init__(self, database: SqliteDatabase, feed: EventFeed) -> None:
        self._database = database
        self._feed = feed
        self._lock = asyncio.Lock()

    async def append(self, event: NewEvent) -> RunEvent:
        async with self._lock:
            recorded, is_new = await self._record(event)
            if is_new:
                self._feed.publish(recorded)
            return recorded

    async def _record(self, event: NewEvent) -> tuple[RunEvent, bool]:
        """The event as recorded, and whether this call recorded it (not an earlier one)."""
        at = datetime.now(UTC)
        payload = copy.deepcopy(event.payload)
        try:
            async with self._database.writer.begin() as connection:
                new_id = await connection.scalar(
                    insert(run_events)
                    .values(
                        run_id=event.run_id,
                        repository_id=event.repository_id,
                        type=event.type.value,
                        payload=payload,
                        at=at,
                        dedupe_key=event.dedupe_key,
                    )
                    .on_conflict_do_nothing(index_elements=["dedupe_key"])
                    .returning(run_events.c.id)
                )
                if new_id is not None:
                    recorded = RunEvent(
                        new_id, event.run_id, event.repository_id, event.type, payload, at
                    )
                    return recorded, True
                first = await connection.execute(
                    select(run_events).where(run_events.c.dedupe_key == event.dedupe_key)
                )
                return _event(first.one()), False
        except IntegrityError as error:
            if event.run_id is not None and violated_foreign_key(error):
                raise RunNotFound(event.run_id) from error
            raise

    async def after(self, last_id: int, *, limit: int = 500) -> list[RunEvent]:
        async with self._database.reader.connect() as connection:
            result = await connection.execute(
                select(run_events)
                .where(run_events.c.id > last_id)
                .order_by(run_events.c.id)
                .limit(limit)
            )
            return [_event(row) for row in result]

    async def last_id(self) -> int:
        """The newest event's id. `MAX(id)` is enough: `AUTOINCREMENT` never reuses an id, and a
        `Last-Event-ID` above it (events deleted with their run) streams live only anyway."""
        async with self._database.reader.connect() as connection:
            newest = await connection.scalar(select(func.max(run_events.c.id)))
            return newest or 0
