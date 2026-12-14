"""Run events: MAGE's durable, replayable record of what happened (ADR 0016), and the in-process
feed that fans new events out to live subscribers. No IO."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from mage_core.json import JsonValue
from mage_core.runs import RunId


class EventType(StrEnum):
    REPOSITORY_ADDED = "repository.added"
    REPOSITORY_REMOVED = "repository.removed"
    REPOSITORY_INDEX_CHANGED = "repository.index_changed"
    REPOSITORY_INDEX_PROGRESS = "repository.index_progress"
    REPOSITORY_MODEL_CHANGED = "repository.model_changed"
    RUN_QUEUED = "run.queued"
    RUN_STARTED = "run.started"
    STEP_STARTED = "step.started"
    STEP_PROGRESS = "step.progress"
    STEP_FINISHED = "step.finished"
    RUN_FINISHED = "run.finished"


@dataclass(frozen=True)
class RunEvent:
    """A recorded event. `id` is global and increasing, and is also the SSE id. `run_id` is `None`
    for repository events."""

    id: int
    run_id: RunId | None
    repository_id: str
    type: EventType
    payload: dict[str, JsonValue]
    at: datetime


@dataclass(frozen=True)
class NewEvent:
    """An event to append. Appending a second event with the same `dedupe_key` records nothing."""

    run_id: RunId | None
    repository_id: str
    type: EventType
    payload: dict[str, JsonValue]
    dedupe_key: str


class RunEventLog(Protocol):
    async def append(self, event: NewEvent) -> RunEvent:
        """Records `event` with the next id and the current time (UTC), then publishes it to the
        log's `EventFeed`, so subscribers see events in id order. A duplicate `dedupe_key` returns
        the event first recorded with it and publishes nothing.

        Raises `RunNotFound` when the event names a run that no longer exists (its repository was
        removed); a database log maps its foreign-key failure to it.
        """
        ...

    async def after(self, last_id: int, *, limit: int = 500) -> list[RunEvent]:
        """Up to `limit` events with an id greater than `last_id`, in id order."""
        ...

    async def last_id(self) -> int:
        """The id of the newest event, or 0 when there is none."""
        ...


class Subscription(AsyncIterator[RunEvent], Protocol):
    """Events published after `EventFeed.subscribe`, in publish order. Iteration ends once the
    subscription is closed."""

    @property
    def lagged(self) -> bool:
        """True once an event was dropped because this subscriber's buffer was full. It stays
        true: the consumer replays from the `RunEventLog` and subscribes again."""
        ...

    def close(self) -> None:
        """Stops delivery and ends any iteration, including one already waiting."""
        ...

    async def next(self, timeout_s: float) -> RunEvent | None:
        """The next event, or `None` when none arrives within `timeout_s` or the subscription is
        closed."""
        ...


class EventFeed(Protocol):
    def publish(self, event: RunEvent) -> None:
        """Hands `event` to every subscriber without blocking. Callable from any thread."""
        ...

    def subscribe(self) -> Subscription:
        """A subscription to every event published from now on. Call it on the event loop that
        will consume the subscription."""
        ...
