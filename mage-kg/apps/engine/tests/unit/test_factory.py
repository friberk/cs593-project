import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from mage_core.runs import WORKFLOW_REVISION
from mage_engine import __version__
from mage_engine.api.factory import (
    application_version,
    build_engine_app,
    cors_origins,
    create_app_from_env,
    running,
)
from mage_engine.api.security import is_api_path
from mage_engine.runtime.paths import EnginePaths
from mage_engine.services import WorkAccess
from mage_engine.settings import EngineSettings
from mage_infra.mcp.bridge import command
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from mage_infra.mcp.server import PATH
from mage_infra.mcp.tools import WORK_TOOLS
from mage_infra.testing.acp_harness import piece
from starlette.routing import Route

TOKEN = "factory-token-0123456789-abcdefghijklmnopq"
PORT = 43178


def test_prod_and_e2e_allow_only_the_tauri_origin() -> None:
    assert cors_origins("prod", 5173) == ("tauri://localhost",)
    assert cors_origins("e2e", 5173) == ("tauri://localhost",)


def test_dev_adds_the_vite_origin_on_the_web_port() -> None:
    assert cors_origins("dev", 5200) == ("tauri://localhost", "http://localhost:5200")


def test_create_app_from_env_refuses_to_run_outside_reload_mode() -> None:
    # The autouse fixture removed every MAGE_* variable: no reloader parent exported them.
    with pytest.raises(RuntimeError, match="mage daemon --reload"):
        create_app_from_env()


def test_application_version_names_the_workflow_revision() -> None:
    """Revision 23 completes Wave B (`--until` per-step resume, superset `derive_waiting`, verified
    checkpoints, early `views`, and HTTP/MCP/dev-runner integration); Revision 24 switches
    `ModelStore` to `SqliteModelStore` (`current`, `published_for_run`, drops `latest`, `remove`,
    and `bookkeeping`); Revision 25 adds part-scoped incremental derivation: DBOS resumes no
    workflow an engine of an earlier revision left (`WORKFLOW_REVISION` lists what each one
    changed)."""
    assert application_version() == f"{__version__}+wf{WORKFLOW_REVISION}" == "0.1.0+wf25"


def _engine_app(tmp_path: Path) -> FastAPI:
    """The daemon's app, its lifespan not entered: the routes and the middleware answer without
    the services."""
    data = tmp_path / "data"
    settings = EngineSettings(data_dir=data, web_dist=None)
    return build_engine_app(settings, EnginePaths.resolve("prod", None, data), TOKEN, PORT)


def _client(app: FastAPI, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=f"http://127.0.0.1:{PORT}",
        headers={"Authorization": f"Bearer {token}"},
    )


def test_the_daemon_serves_the_work_tools_at_its_own_mcp_route_for_its_sessions(
    tmp_path: Path,
) -> None:
    app = _engine_app(tmp_path)

    work = app.state.work
    assert isinstance(work, WorkAccess)
    assert work.url == f"http://127.0.0.1:{PORT}{PATH}"
    assert work.bridge == command()
    outside_api = {
        route.path
        for route in app.routes
        if isinstance(route, Route) and not is_api_path(route.path)
    }
    assert outside_api == {PATH, "/{path:path}"}


async def test_a_work_token_is_refused_by_every_api_route(tmp_path: Path) -> None:
    """A session's token opens its own piece of work's tools and nothing of the engine's."""
    app = _engine_app(tmp_path)
    given = piece(tmp_path / "work", app.state.work.registry, "behavior/Shop/behavior.after.0")
    operations = [
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    ]

    async with _client(app, given.token) as client:
        answers = {
            (method, path): (
                await client.request(method, re.sub(r"\{[^}]+\}", "x", path))
            ).status_code
            for method, path in [*operations, ("GET", "/api/openapi.json")]
        }

    assert len(answers) > 20
    assert all(is_api_path(path) for _method, path in answers)
    assert set(answers.values()) == {401}


LISTING = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
STREAMED = {"Accept": "application/json, text/event-stream"}


@asynccontextmanager
async def _mcp_serving(app: FastAPI) -> AsyncGenerator[None]:
    """The MCP route's own lifespan, without the services': listing needs none of them."""
    (route,) = [r for r in app.routes if isinstance(r, Route) and r.path == PATH]
    async with running(route.endpoint):
        yield


def _answer(text: str) -> dict[str, Any]:
    """The JSON-RPC answer in a streamed MCP response (its one `data:` line)."""
    (data,) = [
        line.removeprefix("data: ") for line in text.splitlines() if line.startswith("data: ")
    ]
    return json.loads(data)


async def _ask(client: httpx.AsyncClient, method: str, **params: Any) -> dict[str, Any]:
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    answer = await client.post(PATH, json=request, headers=STREAMED)
    assert answer.status_code == 200, answer.text
    return _answer(answer.text)["result"]


async def test_the_engines_token_lists_the_model_tools_and_no_work_tool(tmp_path: Path) -> None:
    app = _engine_app(tmp_path)

    async with _mcp_serving(app), _client(app, TOKEN) as client:
        listed = await _ask(client, "tools/list")

    assert tuple(tool["name"] for tool in listed["tools"]) == MODEL_TOOL_NAMES
    assert not {tool.name for tool in WORK_TOOLS} & set(MODEL_TOOL_NAMES)


async def test_a_work_token_lists_no_model_tool_and_cannot_call_one(tmp_path: Path) -> None:
    app = _engine_app(tmp_path)
    given = piece(tmp_path / "work", app.state.work.registry, "behavior/Shop/behavior.after.0")

    async with _mcp_serving(app), _client(app, given.token) as client:
        listed = await _ask(client, "tools/list")
        called = await _ask(client, "tools/call", name="repositories", arguments={})

    names = {tool["name"] for tool in listed["tools"]}
    assert names
    assert not names & set(MODEL_TOOL_NAMES)
    assert called["isError"] is True
    assert "Unknown tool" in called["content"][0]["text"]


async def test_an_unknown_token_is_refused_at_the_mcp_route(tmp_path: Path) -> None:
    app = _engine_app(tmp_path)

    async with _mcp_serving(app), _client(app, "nobody-registered-this-token") as client:
        answer = await client.post(PATH, json=LISTING, headers=STREAMED)

    assert answer.status_code == 401
    assert "tools" not in answer.text
