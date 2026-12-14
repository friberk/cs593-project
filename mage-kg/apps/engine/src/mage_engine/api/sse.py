"""The event stream: subscribe, replay from the log, then forward live events, never one twice.

Reads only: the stream changes nothing (ADR 0013's safe-`GET` rule).
"""

from collections.abc import AsyncGenerator

from fastapi.sse import ServerSentEvent
from mage_core.events import RunEvent
from mage_core.usecases import AppPorts

from mage_engine.api.schemas import event_out

REPLAY_PAGE = 500


async def stream_events(
    ports: AppPorts, *, last_event_id: int | None, heartbeat_s: float
) -> AsyncGenerator[ServerSentEvent]:
    """The frames of one connection; it never ends on its own.

    1. A `connected` comment at once, so every browser's `fetch` resolves without waiting for an
       event.
    2. With a `Last-Event-ID` the log still reaches, every event after it, read in pages. Without
       one (or with one beyond the log, from an older data folder), only what comes next: the
       client refetches its queries on every connect.
    3. Live events from the feed, dropping any id already sent. The subscription was taken
       before the replay, so nothing falls between the two. A subscription that lagged (the
       feed dropped events while this stream was slow) is replaced, and the log replayed again
       from the last id sent.
    4. A `heartbeat` comment whenever `heartbeat_s` passes without an event.
    """
    # Read before subscribing: an event recorded in between is then above the cursor and is
    # replayed, so even a live-only stream misses nothing from the moment it connected.
    newest = await ports.events.last_id()
    cursor = last_event_id if last_event_id is not None and last_event_id <= newest else newest
    subscription = ports.feed.subscribe()
    try:
        yield ServerSentEvent(comment="connected")
        while True:
            while True:
                page = await ports.events.after(cursor, limit=REPLAY_PAGE)
                for event in page:
                    yield _frame(event)
                    cursor = event.id
                if len(page) < REPLAY_PAGE:
                    break
            while not subscription.lagged:
                event = await subscription.next(timeout_s=heartbeat_s)
                if event is None:
                    yield ServerSentEvent(comment="heartbeat")
                elif event.id > cursor:
                    yield _frame(event)
                    cursor = event.id
            subscription.close()
            subscription = ports.feed.subscribe()
    finally:
        subscription.close()


def _frame(event: RunEvent) -> ServerSentEvent:
    return ServerSentEvent(data=event_out(event), id=str(event.id), event=event.type.value)
