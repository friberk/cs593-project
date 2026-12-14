import logging
from collections.abc import Callable
from dataclasses import replace
from http.cookies import SimpleCookie

import httpx
import pytest
from mage_engine.api.app import create_app
from mage_engine.api.config import AppConfig
from starlette.types import ASGIApp, Message, Scope
from starlette.websockets import WebSocket

MakeClient = Callable[..., httpx.AsyncClient]


def _bearer(config: AppConfig) -> dict[str, str]:
    return {"Authorization": f"Bearer {config.token}"}


def _session_cookie(config: AppConfig) -> dict[str, str]:
    return {"Cookie": f"mage_session_{config.port}={config.token}"}


async def test_health_requires_the_token(make_client: MakeClient, config: AppConfig) -> None:
    response = await make_client(config).get("/api/health")

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}
    assert response.headers["www-authenticate"] == "Bearer"


async def test_health_accepts_the_bearer_token(make_client: MakeClient, config: AppConfig) -> None:
    response = await make_client(config, headers=_bearer(config)).get("/api/health")

    assert response.status_code == 200


@pytest.mark.parametrize(
    "authorization",
    [
        "Bearer " + "x" * 43,
        "Bearer short",
        "Bearer ",
        "Basic " + "t" * 43,
        "t" * 43,
    ],
)
async def test_wrong_bearer_token_is_rejected(
    make_client: MakeClient, config: AppConfig, authorization: str
) -> None:
    client = make_client(config, headers={"Authorization": authorization})

    response = await client.get("/api/health")

    assert response.status_code == 401


async def test_session_cookie_authenticates_api_requests(
    make_client: MakeClient, config: AppConfig
) -> None:
    response = await make_client(config, headers=_session_cookie(config)).get("/api/health")

    assert response.status_code == 200


async def test_wrong_session_cookie_is_rejected(make_client: MakeClient, config: AppConfig) -> None:
    client = make_client(config, headers={"Cookie": f"mage_session_{config.port}={'x' * 43}"})

    response = await client.get("/api/health")

    assert response.status_code == 401


async def test_session_cookie_of_another_port_is_ignored(
    make_client: MakeClient, config: AppConfig
) -> None:
    client = make_client(config, headers={"Cookie": f"mage_session_1={config.token}"})

    response = await client.get("/api/health")

    assert response.status_code == 401


async def test_token_in_an_api_query_does_not_authenticate(
    make_client: MakeClient, config: AppConfig
) -> None:
    response = await make_client(config).get("/api/health", params={"token": config.token})

    assert response.status_code == 401


async def test_openapi_schema_requires_the_token(
    make_client: MakeClient, config: AppConfig
) -> None:
    response = await make_client(config).get("/api/openapi.json")

    assert response.status_code == 401


async def test_token_exchange_sets_an_httponly_strict_cookie_and_strips_the_token(
    make_client: MakeClient, config: AppConfig
) -> None:
    response = await make_client(config).get(f"/repos/x?token={config.token}&a=1")

    assert response.status_code == 303
    assert response.headers["location"] == "/repos/x?a=1"
    cookie = SimpleCookie(response.headers["set-cookie"])[f"mage_session_{config.port}"]
    assert cookie.value == config.token
    assert cookie["httponly"] is True
    assert cookie["samesite"].lower() == "strict"
    assert cookie["path"] == "/"
    assert cookie["max-age"] == ""
    assert cookie["expires"] == ""
    assert cookie["secure"] == ""


@pytest.mark.parametrize(
    ("query", "location"),
    [
        ("token={t}", "/x"),
        ("a=1&token={t}&b=2", "/x?a=1&b=2"),
        ("token={t}&a=%2F&a=2", "/x?a=%2F&a=2"),
    ],
)
async def test_token_exchange_removes_only_the_token_parameter(
    make_client: MakeClient, config: AppConfig, query: str, location: str
) -> None:
    response = await make_client(config).get("/x?" + query.format(t=config.token))

    assert response.headers["location"] == location


@pytest.mark.parametrize(
    ("path", "location"),
    [
        ("/%2Fevil.example/x", "/evil.example/x"),
        ("/%5Cevil.example", "/%5Cevil.example"),
    ],
)
async def test_token_exchange_never_redirects_to_another_site(
    make_client: MakeClient, config: AppConfig, path: str, location: str
) -> None:
    response = await make_client(config).get(f"{path}?token={config.token}")

    assert response.headers["location"] == location


async def test_token_exchange_response_is_not_cached_or_referred(
    make_client: MakeClient, config: AppConfig
) -> None:
    response = await make_client(config).get(f"/?token={config.token}")

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


async def test_token_exchange_with_a_wrong_token_is_refused(
    make_client: MakeClient, config: AppConfig
) -> None:
    wrong = "x" * 43

    response = await make_client(config).get(f"/repos/x?token={wrong}")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "MAGE: invalid or expired token. Run `mage ui` again."
    assert "set-cookie" not in response.headers
    assert wrong not in str(response.headers) + response.text


async def test_token_exchange_logs_nothing_with_the_token(
    make_client: MakeClient, config: AppConfig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = make_client(config)

    await client.get(f"/repos/x?token={config.token}")
    await client.get(f"/repos/x?token={'x' * 43}")

    # httpx logs the request URL of the *test client*; only the engine's records matter here.
    engine_log = "\n".join(
        record.getMessage()
        for record in caplog.records
        if not record.name.startswith(("httpx", "httpcore"))
    )
    assert config.token not in engine_log
    assert "x" * 43 not in engine_log


@pytest.mark.parametrize("origin", ["http://127.0.0.1:9999", "http://localhost:9999", None])
async def test_cookie_auth_refuses_unsafe_methods_from_another_origin(
    make_client: MakeClient, config: AppConfig, origin: str | None
) -> None:
    headers = _session_cookie(config) | ({"Origin": origin} if origin else {})

    response = await make_client(config, headers=headers).post("/api/health")

    assert response.status_code == 403


@pytest.mark.parametrize("origin", ["http://127.0.0.1:43123", "http://localhost:43123"])
async def test_cookie_auth_allows_unsafe_methods_from_the_engines_own_origin(
    make_client: MakeClient, config: AppConfig, origin: str
) -> None:
    headers = _session_cookie(config) | {"Origin": origin}

    response = await make_client(config, headers=headers).post("/api/health")

    assert response.status_code == 405


async def test_cookie_auth_allows_safe_methods_from_another_origin(
    make_client: MakeClient, config: AppConfig
) -> None:
    headers = _session_cookie(config) | {"Origin": "http://127.0.0.1:9999"}

    response = await make_client(config, headers=headers).get("/api/health")

    assert response.status_code == 200


async def test_cookie_auth_refuses_a_null_origin(
    make_client: MakeClient, config: AppConfig
) -> None:
    headers = _session_cookie(config) | {"Origin": "null"}

    response = await make_client(config, headers=headers).post("/api/health")

    assert response.status_code == 403


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("site", ["same-site", "cross-site"])
async def test_cookie_auth_refuses_requests_from_another_site_or_port(
    make_client: MakeClient, config: AppConfig, site: str, method: str
) -> None:
    headers = _session_cookie(config) | {
        "Sec-Fetch-Site": site,
        "Origin": f"http://127.0.0.1:{config.port}",
    }

    response = await make_client(config, headers=headers).request(method, "/api/health")

    assert response.status_code == 403


@pytest.mark.parametrize("site", ["same-origin", "none"])
async def test_cookie_auth_accepts_same_origin_fetch_metadata(
    make_client: MakeClient, config: AppConfig, site: str
) -> None:
    headers = _session_cookie(config) | {"Sec-Fetch-Site": site}

    response = await make_client(config, headers=headers).get("/api/health")

    assert response.status_code == 200


async def test_bearer_auth_ignores_fetch_metadata(
    make_client: MakeClient, config: AppConfig
) -> None:
    headers = _bearer(config) | {"Sec-Fetch-Site": "cross-site"}

    response = await make_client(config, headers=headers).get("/api/health")

    assert response.status_code == 200


async def test_bearer_auth_is_not_subject_to_the_origin_rule(
    make_client: MakeClient, config: AppConfig
) -> None:
    headers = _bearer(config) | {"Origin": "tauri://localhost"}

    response = await make_client(config, headers=headers).post("/api/health")

    assert response.status_code == 405


async def test_unknown_host_is_rejected_even_with_a_valid_token(
    make_client: MakeClient, config: AppConfig
) -> None:
    headers = _bearer(config) | {"Host": f"evil.example:{config.port}"}

    response = await make_client(config, headers=headers).get("/api/health")

    assert response.status_code == 400


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:1", "127.0.0.1", "localhost", "127.0.0.1:43123.evil.example", "[::1]:43123"],
)
async def test_host_with_another_port_or_shape_is_rejected(
    make_client: MakeClient, config: AppConfig, host: str
) -> None:
    headers = _bearer(config) | {"Host": host}

    response = await make_client(config, headers=headers).get("/api/health")

    assert response.status_code == 400


@pytest.mark.parametrize("host", ["localhost:43123", "LocalHost:43123"])
async def test_localhost_host_is_accepted(
    make_client: MakeClient, config: AppConfig, host: str
) -> None:
    headers = _bearer(config) | {"Host": host}

    response = await make_client(config, headers=headers).get("/api/health")

    assert response.status_code == 200


async def test_host_is_checked_before_the_token_exchange(
    make_client: MakeClient, config: AppConfig
) -> None:
    client = make_client(config, headers={"Host": "evil.example:43123"})

    response = await client.get(f"/?token={config.token}")

    assert response.status_code == 400
    assert "set-cookie" not in response.headers


async def test_request_without_a_host_header_is_rejected(config: AppConfig) -> None:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "http",
        "http_version": "1.0",
        "method": "GET",
        "scheme": "http",
        "path": "/api/health",
        "raw_path": b"/api/health",
        "query_string": b"",
        "headers": [(b"authorization", f"Bearer {config.token}".encode())],
    }
    await create_app(config, [])(scope, receive, send)

    assert sent[0]["status"] == 400


def _preflight(origin: str) -> dict[str, str]:
    return {
        "Origin": origin,
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization",
    }


async def test_preflight_from_tauri_origin_is_allowed_without_a_token(
    make_client: MakeClient, config: AppConfig
) -> None:
    client = make_client(config)

    response = await client.options("/api/health", headers=_preflight("tauri://localhost"))

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "tauri://localhost"
    assert "access-control-allow-credentials" not in response.headers


async def test_preflight_allows_the_documented_methods_and_headers(
    make_client: MakeClient, config: AppConfig
) -> None:
    headers = _preflight("tauri://localhost") | {
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "authorization, content-type, last-event-id",
    }

    response = await make_client(config).options("/api/health", headers=headers)

    assert response.status_code == 200
    assert "PATCH" in response.headers["access-control-allow-methods"]


async def test_preflight_from_an_unknown_origin_is_refused(
    make_client: MakeClient, config: AppConfig
) -> None:
    client = make_client(config)

    response = await client.options("/api/health", headers=_preflight("https://evil.example"))

    assert "access-control-allow-origin" not in response.headers


async def test_dev_origin_is_allowed_only_when_configured(
    make_client: MakeClient, config: AppConfig
) -> None:
    dev_origin = "http://localhost:5173"
    with_dev = replace(config, allowed_origins=(*config.allowed_origins, dev_origin))

    refused = await make_client(config).options("/api/health", headers=_preflight(dev_origin))
    allowed = await make_client(with_dev).options("/api/health", headers=_preflight(dev_origin))

    assert "access-control-allow-origin" not in refused.headers
    assert allowed.headers["access-control-allow-origin"] == dev_origin


async def _first_websocket_message(app: ASGIApp, headers: dict[str, str]) -> Message:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "websocket",
        "path": "/api/ws",
        "raw_path": b"/api/ws",
        "query_string": b"",
        "scheme": "ws",
        "headers": [(name.lower().encode(), value.encode()) for name, value in headers.items()],
        "subprotocols": [],
    }
    await app(scope, receive, send)
    return sent[0]


def _app_with_a_websocket_route(config: AppConfig) -> ASGIApp:
    """The engine has no websocket route today; this proves the gates hold for a future one."""

    async def echo(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.close()

    app = create_app(config, [])
    app.router.add_websocket_route("/api/ws", echo)
    return app


async def test_websocket_with_the_token_reaches_the_route(config: AppConfig) -> None:
    headers = _bearer(config) | {"Host": f"127.0.0.1:{config.port}"}

    message = await _first_websocket_message(_app_with_a_websocket_route(config), headers)

    assert message["type"] == "websocket.accept"


async def test_websocket_with_an_unknown_host_is_closed(config: AppConfig) -> None:
    headers = _bearer(config) | {"Host": "evil.example:43123"}

    message = await _first_websocket_message(_app_with_a_websocket_route(config), headers)

    assert message["type"] == "websocket.close"


async def test_websocket_without_the_token_is_closed(config: AppConfig) -> None:
    headers = {"Host": f"127.0.0.1:{config.port}"}

    message = await _first_websocket_message(_app_with_a_websocket_route(config), headers)

    assert message["type"] == "websocket.close"
