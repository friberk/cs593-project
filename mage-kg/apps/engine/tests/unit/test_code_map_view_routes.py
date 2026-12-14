"""`/api/repositories/{repository_id}/code-map-view`: the saved view of a repository's code map,
over the fakes (`fake_app`'s world)."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from mage_core.testing.app import REPOSITORY, FakeApp
from mage_core.viewstate import CODE_MAP_VIEW_MAX_BYTES
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]
UNKNOWN = "repo_unknown"
VIEW: dict[str, Any] = {
    "version": 1,
    "expanded": ["dir:src", "py:pkg:shop"],
    "positions": {"py:mod:café": [12, 32.5]},
    "viewport": {"x": -40, "y": 12, "zoom": 0.85},
}


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig) -> httpx.AsyncClient:
    return make_client(config, headers={"Authorization": f"Bearer {config.token}"})


@pytest.fixture
async def repository_id(world: FakeApp) -> str:
    return (await world.store()).id


def path_of(repository_id: str) -> str:
    return f"/api/repositories/{repository_id}/code-map-view"


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


async def test_get_code_map_view_204_when_nothing_is_saved(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    response = await client.get(path_of(repository_id))

    assert response.status_code == 204
    assert response.content == b""


async def test_put_then_get_code_map_view_round_trips_the_document(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    saved = await client.put(path_of(repository_id), json=VIEW)

    response = await client.get(path_of(repository_id))

    assert saved.status_code == 204
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == VIEW
    # the compact encoding with `version` first, then the other keys in the order sent;
    # not ASCII-escaped
    assert response.text == json.dumps(VIEW, separators=(",", ":"), ensure_ascii=False)


async def test_put_code_map_view_204_and_replaces_the_last(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    await client.put(path_of(repository_id), json=VIEW)

    response = await client.put(path_of(repository_id), json={"version": 1})

    assert response.status_code == 204
    assert response.content == b""
    assert (await client.get(path_of(repository_id))).json() == {"version": 1}


@pytest.mark.parametrize("method", ["GET", "PUT"])
async def test_code_map_view_404_for_an_unknown_repository(
    client: httpx.AsyncClient, method: str
) -> None:
    response = await client.request(
        method, path_of(UNKNOWN), json={"version": 1} if method == "PUT" else None
    )

    assert problem(response, 404) == {
        "type": "urn:magetk:problem:repository-not-found",
        "title": "Repository not found",
        "status": 404,
        "detail": f"There is no repository {UNKNOWN}.",
        "instance": path_of(UNKNOWN),
    }


async def test_put_code_map_view_413_over_one_mebibyte(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    await client.put(path_of(repository_id), json={"version": 1})
    padding = CODE_MAP_VIEW_MAX_BYTES - len(b'{"version":1,"pad":""}') + 1
    body = {"version": 1, "pad": "x" * padding}

    response = await client.put(path_of(repository_id), json=body)

    assert problem(response, 413) == {
        "type": "urn:magetk:problem:view-too-large",
        "title": "This view is too large to save",
        "status": 413,
        "detail": (
            f"The code map view of {repository_id} is {CODE_MAP_VIEW_MAX_BYTES + 1} bytes, "
            "over the 1 MiB limit."
        ),
        "instance": path_of(repository_id),
    }
    assert (await client.get(path_of(repository_id))).json() == {"version": 1}


async def test_put_code_map_view_422_without_a_version(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    response = await client.put(path_of(repository_id), json={"expanded": []})

    body = problem(response, 422)
    assert body["type"] == "urn:magetk:problem:validation-error"
    assert body["errors"] == [{"loc": "body.version", "msg": "Field required", "type": "missing"}]
    assert (await client.get(path_of(repository_id))).status_code == 204


@pytest.mark.parametrize("version", ["1", 1.5, True])
async def test_put_code_map_view_422_when_version_is_not_an_integer(
    client: httpx.AsyncClient, repository_id: str, version: object
) -> None:
    response = await client.put(path_of(repository_id), json={"version": version})

    body = problem(response, 422)
    assert body["type"] == "urn:magetk:problem:validation-error"
    assert [error["loc"] for error in body["errors"]] == ["body.version"]
    assert (await client.get(path_of(repository_id))).status_code == 204


async def test_put_code_map_view_422_when_version_is_below_one(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    response = await client.put(path_of(repository_id), json={"version": 0})

    assert problem(response, 422)["errors"][0]["loc"] == "body.version"


async def test_put_code_map_view_stores_version_first_then_the_keys_in_the_order_sent(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    body = b'{"zoom":0.5,"positions":{"b":[1,2],"a":[3,4]},"version":1}'

    saved = await client.put(
        path_of(repository_id), content=body, headers={"Content-Type": "application/json"}
    )

    assert saved.status_code == 204
    assert (await client.get(path_of(repository_id))).text == (
        '{"version":1,"zoom":0.5,"positions":{"b":[1,2],"a":[3,4]}}'
    )


async def _refused_as_unstorable(client: httpx.AsyncClient, repository_id: str, body: str) -> None:
    response = await client.put(
        path_of(repository_id), content=body, headers={"Content-Type": "application/json"}
    )

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"
    assert (await client.get(path_of(repository_id))).status_code == 204


async def test_put_code_map_view_422_for_a_lone_surrogate(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    """Valid JSON, but its text cannot be encoded as UTF-8."""
    await _refused_as_unstorable(client, repository_id, '{"version":1,"x":"\\ud800"}')


async def test_put_code_map_view_422_when_nested_too_deep(
    client: httpx.AsyncClient, repository_id: str
) -> None:
    depth = 5000
    await _refused_as_unstorable(
        client, repository_id, '{"version":1,"x":' + "[" * depth + "]" * depth + "}"
    )


async def test_removing_a_repository_forgets_its_code_map_view(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    added = (await client.post("/api/repositories", json={"path": REPOSITORY})).json()
    repository_id = added["id"]
    await world.settle()
    await client.put(path_of(repository_id), json=VIEW)

    assert (await client.delete(f"/api/repositories/{repository_id}")).status_code == 204

    assert await world.ports.code_map_views.get(repository_id) is None
    problem(await client.get(path_of(repository_id)), 404)
    readded = (await client.post("/api/repositories", json={"path": REPOSITORY})).json()
    await world.settle()
    assert (await client.get(path_of(readded["id"]))).status_code == 204


def cookie_headers(config: AppConfig, origin: str) -> dict[str, str]:
    return {"Cookie": f"mage_session_{config.port}={config.token}", "Origin": origin}


async def test_put_code_map_view_refuses_a_cookie_request_from_another_origin(
    make_client: MakeClient, config: AppConfig, world: FakeApp, repository_id: str
) -> None:
    client = make_client(config, headers=cookie_headers(config, "http://127.0.0.1:9999"))

    response = await client.put(path_of(repository_id), json=VIEW)

    assert response.status_code == 403
    assert await world.ports.code_map_views.get(repository_id) is None


async def test_put_code_map_view_accepts_a_cookie_request_from_the_engines_own_origin(
    make_client: MakeClient, config: AppConfig, repository_id: str
) -> None:
    client = make_client(config, headers=cookie_headers(config, f"http://127.0.0.1:{config.port}"))

    response = await client.put(path_of(repository_id), json=VIEW)

    assert response.status_code == 204
    assert (await client.get(path_of(repository_id))).json() == VIEW
