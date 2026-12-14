"""Serve the built single-page app (browser mode), confined to the build directory."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Match
from starlette.types import Scope

from mage_engine.api.security import is_api_path

_IMMUTABLE = "public, max-age=31536000, immutable"
_NOT_BUILT = "The MAGE UI is not built. Run `pnpm -C apps/web build`."


def _file_inside(root: Path, relative: str) -> Path | None:
    """Return the regular file at `relative` under `root`, or None for anything else.

    The path is resolved first (following symlinks and `..`), then required to stay inside
    `root`, so no encoding of the request path can reach a file outside the build.
    """
    try:
        candidate = (root / relative).resolve()
    except ValueError, OSError:  # embedded NUL byte, over-long name
        return None
    if candidate.is_relative_to(root) and candidate.is_file():
        return candidate
    return None


class _SpaRoute(APIRoute):
    """A route that never matches `/api` paths.

    Were it to match them, an unknown API path would answer 405 (for non-GET methods) or the
    SPA (for GET) instead of the router's own 404, and the 405 would hide real 404s.
    """

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if is_api_path(scope["path"]):
            return Match.NONE, {}
        return super().matches(scope)


def add_spa_routes(app: FastAPI, web_dist: Path | None) -> None:
    """Add the catch-all `GET` route for everything outside `/api`."""
    root = web_dist.resolve() if web_dist is not None else None

    async def serve_spa(path: str) -> Response:
        if root is None or not (root / "index.html").is_file():
            return PlainTextResponse(_NOT_BUILT, status_code=503)
        file = _file_inside(root, path)
        if file is None:
            return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
        is_hashed_asset = file.is_relative_to((root / "assets").resolve())
        return FileResponse(
            file, headers={"Cache-Control": _IMMUTABLE if is_hashed_asset else "no-cache"}
        )

    app.router.add_api_route(
        "/{path:path}",
        serve_spa,
        methods=["GET"],
        include_in_schema=False,
        route_class_override=_SpaRoute,
    )
