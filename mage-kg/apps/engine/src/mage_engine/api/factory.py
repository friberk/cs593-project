"""Composition root for the API: settings, paths and the token in, a wired FastAPI app out."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI
from mage_core.runs import WORKFLOW_REVISION
from mage_infra.agents.work import WorkRegistry
from mage_infra.mcp import server
from mage_infra.mcp.model_tools import model_tools
from mage_infra.mcp.tools import WORK_TOOLS
from starlette.types import ASGIApp, Message

from mage_engine import __version__
from mage_engine.api.app import create_app
from mage_engine.api.config import AppConfig
from mage_engine.runtime.logs import configure_logging
from mage_engine.runtime.paths import EnginePaths, Profile, repo_root
from mage_engine.services import WorkAccess, open_services
from mage_engine.settings import EngineSettings

_TAURI_ORIGIN = "tauri://localhost"


def application_version() -> str:
    """The version DBOS records on every job: a job resumes only under the same engine version
    and workflow revision."""
    return f"{__version__}+wf{WORKFLOW_REVISION}"


def cors_origins(profile: Profile, web_port: int) -> tuple[str, ...]:
    """The desktop window's origin, plus the Vite dev server's in the dev profile."""
    if profile == "dev":
        return (_TAURI_ORIGIN, f"http://localhost:{web_port}")
    return (_TAURI_ORIGIN,)


@asynccontextmanager
async def running(application: ASGIApp) -> AsyncGenerator[None]:
    """`application`'s ASGI lifespan, run around the block, as a server runs a mounted app's
    (Starlette runs none of a route's): started before the block, shut down after it."""
    to_app: asyncio.Queue[Message] = asyncio.Queue()
    from_app: asyncio.Queue[Message] = asyncio.Queue()
    scope: dict[str, Any] = {"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}

    async def run() -> None:
        await application(scope, to_app.get, from_app.put)

    lifespan = asyncio.create_task(run())

    async def answer(asked: str) -> None:
        await to_app.put({"type": f"lifespan.{asked}"})
        answered = asyncio.ensure_future(from_app.get())
        await asyncio.wait({answered, lifespan}, return_when=asyncio.FIRST_COMPLETED)
        if not answered.done():
            answered.cancel()
            lifespan.result()  # its error, if it raised
            raise RuntimeError(f"an app's lifespan ended at its {asked}")
        if answered.result()["type"] != f"lifespan.{asked}.complete":
            raise RuntimeError(f"an app's lifespan {asked} failed")

    async def ended() -> None:
        lifespan.cancel()
        with suppress(asyncio.CancelledError):
            await lifespan

    try:
        await answer("startup")
    except BaseException:
        await ended()
        raise
    try:
        yield
    finally:
        try:
            await answer("shutdown")
        finally:
            await ended()


def build_engine_app(
    settings: EngineSettings,
    paths: EnginePaths,
    token: str,
    port: int,
) -> FastAPI:
    """The engine's app. Its lifespan owns the services (`open_services`), inside the lifespan of
    MAGE's MCP server, which the app serves at `server.PATH`: the work tools to the agent's
    sessions, which reach it through the bridge (`app.state.work`), and the model tools to the
    engine's own token, which `mage mcp` holds for the user's own agent. Migrations ran before
    binding."""
    # imported here: `mage ui` and `mage status` never load the bridge (test_cli_is_light.py)
    from mage_infra.mcp.bridge import command

    registry = WorkRegistry()
    tools = (*WORK_TOOLS, *model_tools(lambda: app.state.ports))
    mcp = server.app(tools, server.engine_callers(token, registry))
    work = WorkAccess(registry, f"http://127.0.0.1:{port}{server.PATH}", command())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with (
            running(mcp),
            open_services(
                settings, paths, application_version=application_version(), work=work
            ) as services,
        ):
            app.state.ports = services.ports
            app.state.probes = services.probes
            yield

    config = AppConfig(
        port=port,
        token=token,
        allowed_origins=cors_origins(settings.profile, settings.web_port),
        web_dist=settings.web_dist,
    )
    app = create_app(config, [], lifespan=lifespan, mcp=(server.PATH, mcp))
    app.state.work = work
    return app


def create_app_from_env() -> FastAPI:
    """uvicorn's factory in reload mode: each server child rebuilds the app from `MAGE_*`.

    The reloader parent exported the resolved data folder, bound port and token before it
    started the first child, so every child serves the same URL with the same token.
    """
    settings = EngineSettings()
    if settings.engine_token is None or settings.data_dir is None or settings.port == 0:
        raise RuntimeError("create_app_from_env runs only under `mage daemon --reload`")
    paths = EnginePaths.resolve(settings.profile, repo_root(), settings.data_dir)
    token = settings.engine_token.get_secret_value()
    configure_logging(paths.log_file, settings.log_level, token)
    return build_engine_app(settings, paths, token, settings.port)
