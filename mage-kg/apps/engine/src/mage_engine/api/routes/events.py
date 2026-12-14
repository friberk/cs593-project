"""`GET /api/events`: the one global event stream (server-sent events)."""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from mage_engine.api import sse
from mage_engine.api.config import AppConfig
from mage_engine.api.dependencies import Ports
from mage_engine.api.problems import problem_responses
from mage_engine.api.schemas import RunEventOut

router = APIRouter(tags=["events"])


async def _frames(
    request: Request,
    ports: Ports,
    last_event_id: Annotated[int | None, Header(ge=0)] = None,
) -> AsyncIterator[AsyncGenerator[ServerSentEvent]]:
    """This connection's frames, closed when the request ends.

    When a client stops reading, FastAPI's producer blocks in its own send and the frames wait at
    a `yield`; when the client then goes, FastAPI cancels the producer but never closes the
    route's generator. The request's teardown closes the frames instead, so the subscription goes
    at once rather than whenever garbage collection reaches it.
    """
    config: AppConfig = request.app.state.config
    frames = sse.stream_events(
        ports, last_event_id=last_event_id, heartbeat_s=config.sse_heartbeat_s
    )
    try:
        yield frames
    finally:
        await frames.aclose()


@router.get(
    "/events",
    operation_id="streamEvents",
    response_class=EventSourceResponse,
    responses=problem_responses(),
)
async def stream_events(
    frames: Annotated[AsyncGenerator[ServerSentEvent], Depends(_frames)],
) -> AsyncIterator[RunEventOut]:
    """Every recorded event as it happens: `id` is the event's id, `event` its type and `data` a
    `RunEventOut`. With `Last-Event-ID`, the events after it are replayed first. Comments
    (`connected`, `heartbeat`, `ping`) carry no event. The stream never ends on its own."""
    async for frame in frames:
        # The annotation names the events, so `RunEventOut` reaches the OpenAPI document; the
        # frames that carry them are `ServerSentEvent`s, which FastAPI writes as they are.
        yield frame  # pyright: ignore[reportReturnType]
