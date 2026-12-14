"""An async client of a real engine process, for the integration tests: its API with the fixed
token, and its event stream read with a deadline.

`EngineClient` talks to one running engine. `wait_for_event` reads `GET /api/events` from the
start of the log (or from after an event it returned earlier), so an event recorded before the
call is found too, and nothing is missed between two calls.
"""

import asyncio
import json
import signal
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

import httpx

from mage_engine.testing.daemon import DEADLINE_S, POLL_S, TOKEN, Engine, EngineLauncher

type Json = Any


class EventPayload(dict[str, Any]):
    """An event's payload, as `wait_for_event` found it, that also knows the event's id and type,
    so a later wait can start after it (`after=`)."""

    def __init__(self, event_id: int, event_type: str, payload: dict[str, Any]) -> None:
        super().__init__(payload)
        self.event_id = event_id
        self.event_type = event_type


@dataclass(frozen=True)
class _Frame:
    event_id: int
    event_type: str
    data: dict[str, Any]


class EngineClient:
    """The API of the engine at `url`, with the token. `get` and `post` return the JSON of a
    successful answer and fail the test on any other; `get_raw` returns the answer as it is."""

    def __init__(self, url: str, *, token: str = TOKEN) -> None:
        self.url = url
        self._client = httpx.AsyncClient(
            base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=DEADLINE_S
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, **kwargs: Any) -> Json:
        return _ok(await self._client.get(path, **kwargs))

    async def post(self, path: str, **kwargs: Any) -> Json:
        return _ok(await self._client.post(path, **kwargs))

    async def delete(self, path: str, **kwargs: Any) -> Json:
        return _ok(await self._client.delete(path, **kwargs))

    async def get_raw(self, path: str, **kwargs: Any) -> httpx.Response:
        return await self._client.get(path, **kwargs)

    async def wait_for_event(
        self,
        event_type: str,
        *,
        after: EventPayload | None = None,
        deadline_s: float = DEADLINE_S,
        **fields: Any,
    ) -> EventPayload:
        """The payload of the first event of `event_type` whose payload holds every one of
        `fields`, among the events after `after` (or every event recorded). Fails the test with
        `AssertionError` when none comes within `deadline_s`."""
        last_id = 0 if after is None else after.event_id
        try:
            async with asyncio.timeout(deadline_s):
                async for frame in self._frames(last_id):
                    if frame.event_type == event_type and all(
                        frame.data["payload"].get(key) == value for key, value in fields.items()
                    ):
                        return EventPayload(frame.event_id, frame.event_type, frame.data["payload"])
        except TimeoutError:
            pass
        raise AssertionError(
            f"no {event_type} event with {fields} after event {last_id} within {deadline_s}s"
        )

    async def _frames(self, last_id: int) -> AsyncIterator[_Frame]:
        headers = {"Last-Event-ID": str(last_id)}
        async with self._client.stream(
            "GET", "/api/events", headers=headers, timeout=None
        ) as response:
            _ok_status(response)
            fields: dict[str, str] = {}
            async for line in response.aiter_lines():
                if line == "":
                    if "data" in fields:
                        yield _Frame(int(fields["id"]), fields["event"], json.loads(fields["data"]))
                    fields = {}
                elif not line.startswith(":"):
                    name, _, value = line.partition(":")
                    fields[name] = value.removeprefix(" ")


async def until[T](
    condition: Callable[[], Awaitable[T | None]], what: str, deadline_s: float = DEADLINE_S
) -> T:
    """Polls `condition` until it returns something other than None or False, with a deadline;
    fails the test with `AssertionError` when the deadline passes."""
    try:
        async with asyncio.timeout(deadline_s):
            while True:
                result = await condition()
                if result is not None and result is not False:
                    return result
                await asyncio.sleep(POLL_S)
    except TimeoutError:
        raise AssertionError(f"timed out after {deadline_s}s waiting for {what}") from None


def _ok_status(response: httpx.Response) -> None:
    if not response.is_success:
        raise AssertionError(
            f"{response.request.method} {response.request.url.path} answered {response.status_code}"
        )


def _ok(response: httpx.Response) -> Json:
    if not response.is_success:
        raise AssertionError(
            f"{response.request.method} {response.request.url.path} answered "
            f"{response.status_code}: {response.text}"
        )
    return response.json() if response.content else None


class LiveEngine:
    """An engine process started by `launcher`, and its client. `restart` stops it gracefully
    and starts another on the same data folder; `stop` is safe to call twice. The launcher kills
    whatever is still running when it exits."""

    def __init__(self, launcher: EngineLauncher, /, **start: Any) -> None:
        self._launcher = launcher
        self._start = start
        self._engine: Engine | None = None
        self._client: EngineClient | None = None

    @property
    def process(self) -> Engine:
        assert self._engine is not None, "the engine is not running"
        return self._engine

    @property
    def client(self) -> EngineClient:
        assert self._client is not None, "the engine is not running"
        return self._client

    async def start(self, **start: Any) -> None:
        """Starts an engine with the arguments given here, or else those given at construction,
        and waits until it answers."""
        engine = self._launcher.start(**(start or self._start))
        discovery = await asyncio.to_thread(engine.wait_ready)
        self._engine = engine
        self._client = EngineClient(discovery.url)

    async def stop(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._engine is not None:
            engine, self._engine = self._engine, None
            if engine.process.poll() is None:
                await asyncio.to_thread(engine.stop)

    async def restart(self, **start: Any) -> None:
        await self.stop()
        await self.start(**start)

    async def kill(self) -> None:
        """Kills the engine with SIGKILL, as a crash would, and waits for it to be gone; `start`
        starts another on the same data folder."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._engine is not None:
            engine, self._engine = self._engine, None
            await asyncio.to_thread(engine.stop, signal.SIGKILL)

    async def get(self, path: str, **kwargs: Any) -> Json:
        return await self.client.get(path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Json:
        return await self.client.post(path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Json:
        return await self.client.delete(path, **kwargs)

    async def get_raw(self, path: str, **kwargs: Any) -> httpx.Response:
        return await self.client.get_raw(path, **kwargs)

    async def add_indexed(self, folder: Path, *, deadline_s: float = DEADLINE_S) -> Json:
        """Adds the folder and waits until its first index is ready; returns the repository as
        the API then shows it."""
        added = await self.post("/api/repositories", json={"path": str(folder)})

        async def ready() -> Json | None:
            found = await self.get(f"/api/repositories/{added['id']}")
            index = found["index"]
            return found if index is not None and index["status"] == "ready" else None

        return await until(ready, f"the index of {folder}", deadline_s)

    async def run(self, run_id: str) -> Json | None:
        """The run as `/api/runs` shows it, or None when it is not listed."""
        runs = await self.get("/api/runs", params={"limit": 200})
        return next((run for run in runs if run["id"] == run_id), None)

    async def wait_for_run(self, run_id: str, *, deadline_s: float = DEADLINE_S) -> str:
        """Waits until the run has finished; returns how it ended (`succeeded`, `failed`, ...)."""

        async def finished() -> str | None:
            run = await self.run(run_id)
            return run["status"] if run is not None and run["finished_at"] is not None else None

        return await until(finished, f"run {run_id} to finish", deadline_s)

    async def wait_for_event(
        self,
        event_type: str,
        *,
        after: EventPayload | None = None,
        deadline_s: float = DEADLINE_S,
        **fields: Any,
    ) -> EventPayload:
        return await self.client.wait_for_event(
            event_type, after=after, deadline_s=deadline_s, **fields
        )
