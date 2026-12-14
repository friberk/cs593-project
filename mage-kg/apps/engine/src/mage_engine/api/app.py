"""FastAPI application factory."""

from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI
from mage_core.health import HealthProbe
from mage_core.usecases import AppPorts
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import Route
from starlette.types import ASGIApp, Lifespan

from mage_engine.api.config import AppConfig
from mage_engine.api.problems import (
    InternalErrorMiddleware,
    install_problem_handlers,
    problem_json_only,
)
from mage_engine.api.routes import browse, codemap, events, health, models, repositories, runs
from mage_engine.api.security import HostAllowlistMiddleware, TokenAuthMiddleware
from mage_engine.api.spa import add_spa_routes

# Printed in the header of every generated file, so a release must not move it.
OPENAPI_VERSION = "0.1.0"


class _EngineApi(FastAPI):
    def openapi(self) -> dict[str, Any]:
        """The document, with every problem answer as `application/problem+json` alone: the
        same for `/api/openapi.json` and for `mage_engine.api.openapi`'s export."""
        if self.openapi_schema is None:
            self.openapi_schema = problem_json_only(super().openapi())
        return self.openapi_schema


def create_app(
    config: AppConfig,
    probes: Sequence[HealthProbe],
    *,
    ports: AppPorts | None = None,
    lifespan: Lifespan[FastAPI] | None = None,
    mcp: tuple[str, ASGIApp] | None = None,
) -> FastAPI:
    """The engine's app. Routes reach the use cases through `app.state.ports`: `ports`, or
    what a `lifespan` sets there before serving. `mcp`, the path and the app of MAGE's MCP
    server, is served outside `/api`: it checks its own tokens (a session's for the work tools,
    the engine's for the model tools), and no work token opens anything under `/api`."""
    # The schema lives under /api so the token covers it; the interactive docs are not served.
    app = _EngineApi(
        title="mage-toolkit",
        version=OPENAPI_VERSION,
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url=None,
        redoc_url=None,
        # A trailing-slash redirect would answer 307 where /api paths must answer 404.
        redirect_slashes=False,
    )
    app.state.probes = list(probes)
    app.state.ports = ports
    app.state.config = config
    install_problem_handlers(app)
    for module in (health, repositories, codemap, models, runs, browse, events):
        app.include_router(module.router, prefix="/api")
    if mcp is not None:
        path, server = mcp
        app.router.routes.append(Route(path, server, include_in_schema=False))
    add_spa_routes(app, config.web_dist)  # last: its catch-all must not shadow the routers
    # add_middleware makes the last one added the outermost, so the request meets CORS first
    # (preflights carry no token), then the Host allowlist, then the token check, and last the
    # catch-all for unexpected errors, whose answer CORS then sees like any other.
    app.add_middleware(InternalErrorMiddleware)
    app.add_middleware(TokenAuthMiddleware, token=config.token, port=config.port)
    app.add_middleware(HostAllowlistMiddleware, port=config.port)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.allowed_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
        allow_credentials=False,
    )
    return app
