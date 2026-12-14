"""Token authentication for the engine API (pure ASGI middleware).

Every `/api/*` request must prove it holds the per-launch token, either as
`Authorization: Bearer <token>` (the desktop window) or as the session cookie that a browser
obtains by visiting `/?token=<token>` once.
"""

import hmac
from urllib.parse import quote, unquote_plus

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from mage_engine.api.config import session_cookie_name

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_FOREIGN_FETCH_SITES = frozenset({"same-site", "cross-site"})
_INVALID_TOKEN_MESSAGE = "MAGE: invalid or expired token. Run `mage ui` again."


def is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _tokens_match(candidate: str, expected: str) -> bool:
    return hmac.compare_digest(candidate.encode(), expected.encode())


def _own_origins(port: int) -> frozenset[str]:
    return frozenset({f"http://127.0.0.1:{port}", f"http://localhost:{port}"})


def _query_without_token(query_string: str) -> tuple[str | None, str]:
    """Return the first `token` value and the raw query with every `token` pair removed."""
    token: str | None = None
    kept: list[str] = []
    for pair in query_string.split("&"):
        key, _, value = pair.partition("=")
        if unquote_plus(key) == "token":
            if token is None:
                token = unquote_plus(value)
            continue
        if pair:
            kept.append(pair)
    return token, "&".join(kept)


async def _deny(response: Response, scope: Scope, receive: Receive, send: Send) -> None:
    """Send the refusal: the HTTP response, or a policy-violation close for a websocket."""
    if scope["type"] == "websocket":
        await WebSocketClose(code=1008)(scope, receive, send)
    else:
        await response(scope, receive, send)


class HostAllowlistMiddleware:
    """Reject any request whose Host header is not this engine's own address (DNS rebinding).

    The full header is compared, port included: a page on another local port, or a rebound
    hostname, must not reach the engine even when it holds a valid token.
    """

    def __init__(self, app: ASGIApp, *, port: int) -> None:
        self._app = app
        self._hosts = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "lifespan":
            host = HTTPConnection(scope).headers.get("host", "").lower()
            if host not in self._hosts:
                await _deny(
                    PlainTextResponse("Invalid host header", status_code=400), scope, receive, send
                )
                return
        await self._app(scope, receive, send)


class TokenAuthMiddleware:
    def __init__(self, app: ASGIApp, *, token: str, port: int) -> None:
        self._app = app
        self._token = token
        self._cookie_name = session_cookie_name(port)
        self._origins = _own_origins(port)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        connection = HTTPConnection(scope)
        if scope["type"] == "websocket":
            # Fail closed: a websocket on any path needs the token, and a cookie-authenticated
            # handshake counts as an unsafe request (cross-site websocket hijacking).
            denial = self._authenticate_api(connection, "WEBSOCKET")
        elif is_api_path(scope["path"]):
            denial = self._authenticate_api(connection, scope["method"])
        elif scope["method"] == "GET" and "token" in connection.query_params:
            denial = self._exchange_token(connection, scope["path"])
        else:
            denial = None
        if denial is not None:
            await _deny(denial, scope, receive, send)
            return
        await self._app(scope, receive, send)

    def _authenticate_api(self, connection: HTTPConnection, method: str) -> Response | None:
        """Return the refusal for an unauthenticated request, or None to let it through."""
        if self._bearer_matches(connection):
            return None
        if not self._cookie_matches(connection):
            return JSONResponse(
                {"detail": "Not authenticated"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        # A cookie rides along on every request from any local port (SameSite ignores ports).
        # Browsers label such requests `same-site`/`cross-site` in Sec-Fetch-Site; refuse them
        # whatever the method. Older browsers omit the header, so the Origin rule stays: a
        # cookie-authenticated mutation must come from the engine's own origin.
        refused = JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
        if connection.headers.get("sec-fetch-site") in _FOREIGN_FETCH_SITES:
            return refused
        if method not in _SAFE_METHODS and connection.headers.get("origin") not in self._origins:
            return refused
        return None

    def _bearer_matches(self, connection: HTTPConnection) -> bool:
        scheme, _, credentials = connection.headers.get("authorization", "").partition(" ")
        return scheme.lower() == "bearer" and _tokens_match(credentials, self._token)

    def _cookie_matches(self, connection: HTTPConnection) -> bool:
        cookie = connection.cookies.get(self._cookie_name)
        return cookie is not None and _tokens_match(cookie, self._token)

    def _exchange_token(self, connection: HTTPConnection, path: str) -> Response:
        """Trade `?token=` for the session cookie. Never echoes or logs the token."""
        presented, query = _query_without_token(connection.url.query)
        if presented is None or not _tokens_match(presented, self._token):
            return PlainTextResponse(_INVALID_TOKEN_MESSAGE, status_code=401)
        # A single leading slash and an escaped backslash keep the Location on this origin.
        location = "/" + quote(path.lstrip("/"), safe="/")
        if query:
            location = f"{location}?{query}"
        response = RedirectResponse(location, status_code=303)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.set_cookie(
            self._cookie_name, self._token, httponly=True, samesite="strict", path="/"
        )
        return response
