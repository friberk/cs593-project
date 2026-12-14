"""`GET /api/events`: subscribe, replay after `Last-Event-ID`, then live events, never twice.

The stream never ends, so nothing here goes through httpx's `ASGITransport` (it waits for the
whole body). Stream behaviour is read from `stream_events` itself; the route is driven by a raw
ASGI harness (`open_stream`), and the wire by uvicorn on a port-0 socket (`serve`). Every wait has
a deadline.
"""

import asyncio
import contextlib
import gc
import json
import socket
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from dataclasses import dataclass, replace

import anyio
import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.sse import ServerSentEvent
from mage_core.events import EventFeed, EventType, NewEvent, RunEvent, Subscription
from mage_core.testing.app import REPOSITORY, FakeApp
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.index.worker import PHASES
from mage_core.usecases import AppPorts, add_repository
from mage_engine.api.app import create_app
from mage_engine.api.config import AppConfig
from mage_engine.api.sse import stream_events
from starlette.types import Message

WAIT_S = 5.0
SLOW_S = 30.0  # a heartbeat that never comes within a test


def added(repository_id: str) -> NewEvent:
    return NewEvent(
        None,
        repository_id,
        EventType.REPOSITORY_ADDED,
        {"repository_id": repository_id},
        f"repository.added:{repository_id}",
    )


async def append(ports: AppPorts, count: int) -> list[int]:
    """Record `count` events (repository events, whose payloads are valid) and return their ids."""
    start = await ports.events.last_id()
    for index in range(count):
        await ports.events.append(added(f"repo_{start + index:04d}"))
    return [event.id for event in await ports.events.after(start, limit=count)]


async def take(frames: AsyncIterator[ServerSentEvent], count: int) -> list[ServerSentEvent]:
    async with asyncio.timeout(WAIT_S):
        return [await anext(frames) for _ in range(count)]


def ids(frames: list[ServerSentEvent]) -> list[int]:
    return [int(frame.id) for frame in frames if frame.id is not None]


@contextlib.asynccontextmanager
async def stream(
    ports: AppPorts, last_event_id: int | None = None, heartbeat_s: float = SLOW_S
) -> AsyncGenerator[AsyncIterator[ServerSentEvent]]:
    """`stream_events`, past its `connected` comment: subscribed, ready to replay."""
    async with contextlib.aclosing(
        stream_events(ports, last_event_id=last_event_id, heartbeat_s=heartbeat_s)
    ) as frames:
        (connected,) = await take(frames, 1)
        assert connected.comment == "connected"
        yield frames


@pytest.fixture
def ports(world: FakeApp) -> AppPorts:
    return world.ports


def over(ports: AppPorts, feed: EventFeed, events: FakeRunEventLog | None = None) -> AppPorts:
    """`ports` with another event feed, and a log that publishes to it."""
    return replace(ports, feed=feed, events=events or FakeRunEventLog(feed))


# --- the stream ---------------------------------------------------------------------------------


class AppendingDuringReplay(FakeRunEventLog):
    """A log that records `late` at the start of the next replay: after the stream subscribed,
    so it is in the subscription, and before the page is read, so it is in the replay too."""

    def __init__(self, feed: EventFeed) -> None:
        super().__init__(feed)
        self.late: NewEvent | None = None

    async def after(self, last_id: int, *, limit: int = 500) -> list[RunEvent]:
        if self.late is not None:
            event, self.late = self.late, None
            await self.append(event)
        return await super().after(last_id, limit=limit)


async def test_stream_sends_live_events_after_the_replay_without_duplicates(
    world: FakeApp,
) -> None:
    feed = FakeEventFeed()
    log = AppendingDuringReplay(feed)
    ports = over(world.ports, feed, log)
    before = await append(ports, 3)
    log.late = added("repo_late")

    async with stream(ports, last_event_id=0, heartbeat_s=0.05) as frames:
        replayed = await take(frames, 4)
        live = await append(ports, 1)
        after = await take(frames, 2)

    assert ids(replayed) == [*before, before[-1] + 1]  # the late event, once
    assert ids(after[:1]) == live
    assert after[1].comment == "heartbeat"  # and nothing else was waiting


class RecordingFeed(FakeEventFeed):
    def __init__(self, *, buffer: int = 1000) -> None:
        super().__init__(buffer=buffer)
        self.subscriptions: list[Subscription] = []

    def subscribe(self) -> Subscription:
        self.subscriptions.append(super().subscribe())
        return self.subscriptions[-1]


async def test_lagged_subscriber_catches_up_from_the_log(world: FakeApp) -> None:
    feed = RecordingFeed(buffer=2)
    ports = over(world.ports, feed)
    async with stream(ports) as frames:

        async def next_frame() -> ServerSentEvent:
            return await anext(frames)

        waiting = asyncio.create_task(next_frame())  # the stream waits on its subscription
        first = await append(ports, 1)
        assert ids([await asyncio.wait_for(waiting, WAIT_S)]) == first
        # while the stream is held at that frame, more arrive than its buffer holds
        burst = await append(ports, 5)

        caught_up = await take(frames, 5)

    assert ids(caught_up) == burst
    assert len(feed.subscriptions) == 2  # the lagged one was replaced
    await append(ports, 1)
    for subscription in feed.subscriptions:  # and neither is left behind
        assert await subscription.next(0.05) is None


async def test_stream_sends_a_heartbeat_comment(ports: AppPorts) -> None:
    async with stream(ports, heartbeat_s=0.05) as frames:
        beats = await take(frames, 2)

    assert [(frame.comment, frame.id, frame.data) for frame in beats] == [
        ("heartbeat", None, None),
        ("heartbeat", None, None),
    ]


async def test_replay_reads_the_log_in_pages(ports: AppPorts) -> None:
    recorded = await append(ports, 1201)  # three pages of 500

    async with stream(ports, last_event_id=0) as frames:
        replayed = await take(frames, 1201)

    assert ids(replayed) == recorded


async def test_a_frame_carries_its_event_as_run_event_out(world: FakeApp) -> None:
    ports = world.ports
    async with stream(ports, last_event_id=0) as frames:
        added = await add_repository(ports, REPOSITORY)
        repository_id = added.repository.id
        await world.until(lambda: not world.indexers.idle)
        await world.settle()
        recorded = await ports.events.after(0)
        sent = await take(frames, len(recorded))

    assert [(frame.event, frame.id) for frame in sent] == [
        (str(event.type), str(event.id)) for event in recorded
    ]
    # every type the recorder writes during an add and its index fits its member of the union
    assert {frame.event for frame in sent} == {
        "repository.added",
        "repository.index_progress",
        "repository.index_changed",
    }
    first = sent[0].data.model_dump(mode="json")
    assert first == {
        "id": recorded[0].id,
        "run_id": None,
        "repository_id": repository_id,
        "at": first["at"],
        "payload": {"repository_id": repository_id},
        "type": "repository.added",
    }
    assert first["at"].endswith("Z")


async def test_index_changed_events_reach_the_stream_with_the_new_version(
    world: FakeApp,
) -> None:
    repository = await world.index()
    first = await world.indexes.get(repository.id)
    assert first is not None
    async with stream(world.ports) as frames:
        world.disk.write(f"{REPOSITORY}/README.md", b"# alpha, edited\n")
        await world.pass_quiet_period()
        sent = await take(frames, len(PHASES) + 1)

    latest = await world.indexes.get(repository.id)
    assert latest is not None
    frame = sent[-1]
    out = frame.data.model_dump(mode="json")
    assert (frame.event, frame.id) == ("repository.index_changed", str(out["id"]))
    assert (out["run_id"], out["repository_id"]) == (None, repository.id)
    assert out["payload"]["state"] == "ready"
    assert out["payload"]["version_label"] == latest.version_label != first.version_label


async def test_model_changed_events_reach_the_stream(world: FakeApp) -> None:
    repository = await world.store()
    async with stream(world.ports) as frames:
        await world.ports.recorder.model_changed(repository.id, "rev_1")
        (frame,) = await take(frames, 1)

    out = frame.data.model_dump(mode="json")
    assert (frame.event, frame.id) == ("repository.model_changed", str(out["id"]))
    assert (out["run_id"], out["repository_id"]) == (None, repository.id)
    assert out["payload"] == {"repository_id": repository.id, "version_id": "rev_1"}


async def test_closing_the_stream_unsubscribes(world: FakeApp) -> None:
    feed = RecordingFeed()
    ports = over(world.ports, feed)
    async with stream(ports):
        assert len(feed.subscriptions) == 1

    await append(ports, 1)

    assert await feed.subscriptions[0].next(0.05) is None  # closed: nothing is delivered


# --- the route, over a raw ASGI harness ---------------------------------------------------------


@dataclass
class RawStream:
    status: int
    headers: dict[str, str]
    messages: asyncio.Queue[Message]
    buffer: bytes = b""

    async def frames(self, count: int) -> list[dict[str, str]]:
        """The next `count` frames, each as {field: value}; a comment's field is `:`."""
        async with asyncio.timeout(WAIT_S):
            while self.buffer.count(b"\n\n") < count:
                message = await self.messages.get()
                self.buffer += message.get("body", b"")
        *complete, self.buffer = self.buffer.split(b"\n\n", count)
        return [fields(frame.decode()) for frame in complete]


def fields(frame: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in frame.split("\n"):
        name, _, value = line.partition(": ")
        parsed[name or ":"] = value
    return parsed


@contextlib.asynccontextmanager
async def open_stream(
    app: FastAPI,
    config: AppConfig,
    *,
    last_event_id: str | None = None,
    stall_after: int | None = None,
) -> AsyncGenerator[RawStream]:
    """`GET /api/events` straight into the ASGI app; leaving the block disconnects the client.

    With `stall_after`, the client stops reading after that many body messages: every later
    send blocks until it is cancelled."""
    disconnected = asyncio.Event()
    never = asyncio.Event()
    messages: asyncio.Queue[Message] = asyncio.Queue()
    requested = False
    bodies = 0

    async def receive() -> Message:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        nonlocal bodies
        if message["type"] == "http.response.body":
            bodies += 1
            if stall_after is not None and bodies > stall_after:
                await never.wait()
        await messages.put(message)

    headers = [
        (b"host", f"127.0.0.1:{config.port}".encode()),
        (b"authorization", f"Bearer {config.token}".encode()),
    ]
    if last_event_id is not None:
        headers.append((b"last-event-id", last_event_id.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/api/events",
        "raw_path": b"/api/events",
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", config.port),
    }
    task = asyncio.create_task(app(scope, receive, send))
    try:
        async with asyncio.timeout(WAIT_S):
            start = await messages.get()
        response_headers = {k.decode(): v.decode() for k, v in start.get("headers", [])}
        yield RawStream(start["status"], response_headers, messages)
    finally:
        disconnected.set()
        async with asyncio.timeout(WAIT_S):
            await task  # the route noticed the client go


@pytest.fixture
def app(config: AppConfig, world: FakeApp) -> FastAPI:
    return create_app(config, [], ports=world.ports)


def event_ids(frames: list[dict[str, str]]) -> list[int]:
    return [int(frame["id"]) for frame in frames if "id" in frame]


async def test_stream_replays_after_last_event_id(
    app: FastAPI, config: AppConfig, ports: AppPorts
) -> None:
    recorded = await append(ports, 5)

    async with open_stream(app, config, last_event_id=str(recorded[1])) as raw:
        connected, *replayed = await raw.frames(4)

    assert raw.status == 200
    assert raw.headers["content-type"].startswith("text/event-stream")
    assert connected == {":": "connected"}
    assert event_ids(replayed) == recorded[2:]
    assert [frame["event"] for frame in replayed] == ["repository.added"] * 3
    assert json.loads(replayed[0]["data"])["id"] == recorded[2]


async def test_reconnect_with_last_event_id_misses_nothing(
    app: FastAPI, config: AppConfig, ports: AppPorts
) -> None:
    recorded = await append(ports, 3)
    async with open_stream(app, config, last_event_id="0") as raw:
        _, *first = await raw.frames(3)  # two of the three; then the connection drops
    later = await append(ports, 2)

    async with open_stream(app, config, last_event_id=str(event_ids(first)[-1])) as raw:
        _, *rest = await raw.frames(4)

    assert event_ids(first) + event_ids(rest) == recorded + later


async def test_no_last_event_id_streams_live_events_only(
    app: FastAPI, config: AppConfig, ports: AppPorts
) -> None:
    await append(ports, 3)

    async with open_stream(app, config) as raw:
        (connected,) = await raw.frames(1)
        live = await append(ports, 2)
        sent = await raw.frames(2)

    assert connected == {":": "connected"}
    assert event_ids(sent) == live


async def test_a_last_event_id_beyond_the_log_streams_live_events_only(
    app: FastAPI, config: AppConfig, ports: AppPorts
) -> None:
    # A client of an older data folder remembers ids this log never reached.
    await append(ports, 3)

    async with open_stream(app, config, last_event_id="9999") as raw:
        await raw.frames(1)
        live = await append(ports, 1)
        sent = await raw.frames(1)

    assert event_ids(sent) == live


async def test_the_route_heartbeats_at_the_configured_interval(
    config: AppConfig, ports: AppPorts
) -> None:
    quick = create_app(replace(config, sse_heartbeat_s=0.05), [], ports=ports)

    async with open_stream(quick, config) as raw:
        frames = await raw.frames(3)

    assert frames == [{":": "connected"}, {":": "heartbeat"}, {":": "heartbeat"}]


def test_the_heartbeat_defaults_to_15_seconds(config: AppConfig) -> None:
    assert config.sse_heartbeat_s == 15.0


async def test_a_malformed_last_event_id_is_a_problem(app: FastAPI, config: AppConfig) -> None:
    async with open_stream(app, config, last_event_id="soon") as raw:
        async with asyncio.timeout(WAIT_S):
            body = json.loads((await raw.messages.get())["body"])

    assert raw.status == 422
    assert raw.headers["content-type"] == "application/problem+json"
    assert body["type"] == "urn:magetk:problem:validation-error"


async def test_a_stalled_client_that_goes_away_is_unsubscribed_at_once(
    config: AppConfig, world: FakeApp
) -> None:
    # The client reads the `connected` comment and then nothing: more events than FastAPI
    # buffers are replayed, so its producer blocks in its own send and the generator waits at a
    # `yield`, where cancelling the producer cannot reach it. Garbage collection must not be what
    # unsubscribes it.
    feed = FakeEventFeed()
    ports = over(world.ports, feed)
    await append(ports, 10)
    app = create_app(config, [], ports=ports)
    gc.disable()
    try:
        try:
            async with open_stream(app, config, last_event_id="0", stall_after=1) as raw:
                await raw.frames(1)
                assert feed.subscriber_count == 1
        except* anyio.BrokenResourceError:
            # FastAPI 0.162's own keepalive task: it is blocked sending to the stream the
            # request closes, and `except anyio.EndOfStream` does not cover that. Not ours.
            pass

        assert feed.subscriber_count == 0  # at once, with nothing collected yet
    finally:
        gc.enable()


async def test_the_stream_changes_nothing(app: FastAPI, config: AppConfig, world: FakeApp) -> None:
    ports = world.ports
    await add_repository(ports, REPOSITORY)
    await world.until(lambda: not world.indexers.idle)
    await world.settle()

    async def state() -> tuple[object, ...]:
        repositories = await ports.repositories.list_all()
        return (
            repositories,
            world.worker.runs,
            await ports.runs.list_all(),
            await ports.events.after(0),
        )

    before = await state()
    recorded = await ports.events.after(0)
    async with open_stream(app, config, last_event_id="0") as raw:
        await raw.frames(1 + len(recorded))

    assert await state() == before


# --- the wire, through uvicorn ------------------------------------------------------------------


def shorten_fastapi_ping(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """FastAPI pings an idle stream every `fastapi.routing._PING_INTERVAL` seconds (15). The name
    is private, so only this helper touches it."""
    monkeypatch.setattr("fastapi.routing._PING_INTERVAL", seconds)


@pytest.fixture
def listening_socket() -> Iterator[socket.socket]:
    """A 127.0.0.1 socket on a port the OS picked, already listening: a client may connect
    before uvicorn serves on it."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    yield sock
    sock.close()


@contextlib.asynccontextmanager
async def serve(app: FastAPI, sock: socket.socket) -> AsyncGenerator[str]:
    """uvicorn on `sock`, stopped within its graceful-shutdown deadline even with a stream
    open."""
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", lifespan="off", timeout_graceful_shutdown=1)
    )
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        async with asyncio.timeout(WAIT_S * 2):
            await task


async def test_the_stream_on_the_wire(
    monkeypatch: pytest.MonkeyPatch,
    config: AppConfig,
    ports: AppPorts,
    listening_socket: socket.socket,
) -> None:
    # Our heartbeat is slower than FastAPI's ping, so both appear: a duplicate comment is harmless.
    shorten_fastapi_ping(monkeypatch, 0.2)
    port = listening_socket.getsockname()[1]
    wire = replace(config, port=port, sse_heartbeat_s=0.5)
    recorded = await append(ports, 1)
    lines: list[str] = []

    async with (
        serve(create_app(wire, [], ports=ports), listening_socket) as url,
        httpx.AsyncClient(base_url=url, timeout=WAIT_S) as client,
    ):
        refused = await client.get("/api/events")
        auth = {"Authorization": f"Bearer {wire.token}", "Last-Event-ID": "0"}
        async with client.stream("GET", "/api/events", headers=auth) as response:
            async with asyncio.timeout(WAIT_S):
                async for line in response.aiter_lines():
                    lines.append(line)
                    if ": heartbeat" in lines and ": ping" in lines:
                        break

    assert refused.status_code == 401
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert lines[:2] == [": connected", ""]
    event, data, event_id = lines[2:5]  # on the wire: event, data, id
    assert (event, event_id) == ("event: repository.added", f"id: {recorded[0]}")
    assert json.loads(data.removeprefix("data: "))["id"] == recorded[0]
