import json
import os
import threading
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from mage_core.health import HealthProbe
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.health import FakeHealthProbe
from mage_core.usecases import AppPorts
from mage_engine.api.app import create_app
from mage_engine.api.config import AppConfig
from mage_engine.runtime.discovery import Discovery


@pytest.fixture(autouse=True)
def _isolate_from_ambient_mage_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's shell may export MAGE_* variables; unit tests must not see them."""
    for name in [name for name in os.environ if name.startswith("MAGE_")]:
        monkeypatch.delenv(name)


TOKEN = "f" * 43

type Respond = Callable[[BaseHTTPRequestHandler], None]


def _send_json(handler: BaseHTTPRequestHandler, status: int) -> None:
    body = json.dumps({"status": "ok", "components": []}).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _serve(respond: Respond) -> Iterator[tuple[int, list[tuple[str, str | None]]]]:
    """A stdlib HTTP server on 127.0.0.1 that records (path, Authorization) per request."""
    seen: list[tuple[str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append((self.path, self.headers.get("Authorization")))
            respond(self)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield server.server_address[1], seen
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _discovery(port: int) -> Discovery:
    return Discovery(
        url=f"http://127.0.0.1:{port}",
        port=port,
        pid=os.getpid(),
        token=TOKEN,
        version="0.1.0",
        started_at="2026-10-27T12:00:00Z",
        repo_root=None,
        profile="prod",
    )


def _serve_health(status: int) -> Iterator[Discovery]:
    """A stand-in engine: `/api/health` answers `status` to the Bearer token."""

    def respond(handler: BaseHTTPRequestHandler) -> None:
        if handler.path != "/api/health":
            handler.send_error(404)
        elif handler.headers.get("Authorization") != f"Bearer {TOKEN}":
            handler.send_error(401)
        else:
            _send_json(handler, status)

    for port, _seen in _serve(respond):
        yield _discovery(port)


@pytest.fixture
def fake_engine() -> Iterator[Discovery]:
    yield from _serve_health(200)


@pytest.fixture
def degraded_engine() -> Iterator[Discovery]:
    yield from _serve_health(503)


type Recorded = tuple[str, list[tuple[str, str | None]]]


@pytest.fixture
def recorder() -> Iterator[Recorded]:
    """(url, requests): answers every request with 200 JSON and records its path and auth header.

    A stand-in for a proxy or a redirect target that must never see the token.
    """
    for port, seen in _serve(lambda handler: _send_json(handler, 200)):
        yield f"http://127.0.0.1:{port}", seen


@pytest.fixture
def redirecting_engine(recorder: Recorded) -> Iterator[Discovery]:
    """An engine whose health URL redirects to the recorder."""
    target, _requests = recorder

    def respond(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(307)
        handler.send_header("Location", f"{target}/api/health")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    for port, _seen in _serve(respond):
        yield _discovery(port)


@pytest.fixture
def config() -> AppConfig:
    return AppConfig(
        port=43123,
        token="t" * 43,
        allowed_origins=("tauri://localhost",),
        web_dist=None,
    )


@pytest.fixture
async def world() -> AsyncIterator[FakeApp]:
    """The fakes over `mage_core.testing.app`'s world, wired with its indexers, and a runner that
    runs real jobs. Its clock moves only when a test advances it."""
    async with fake_app() as world:
        yield world


@pytest.fixture
async def make_client(world: FakeApp) -> AsyncIterator[Callable[..., httpx.AsyncClient]]:
    """Build clients that talk to a fresh app over ASGI, as if from 127.0.0.1:<port>. The app
    serves the world's ports unless given others."""
    clients: list[httpx.AsyncClient] = []

    def make(
        config: AppConfig,
        probes: Sequence[HealthProbe] = (FakeHealthProbe("sqlite"),),
        headers: dict[str, str] | None = None,
        ports: AppPorts | None = None,
    ) -> httpx.AsyncClient:
        app = create_app(config, probes, ports=ports or world.ports)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=f"http://127.0.0.1:{config.port}",
            headers=headers,
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()
