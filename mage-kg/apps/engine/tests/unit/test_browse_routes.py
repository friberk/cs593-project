"""`GET /api/browse`: any folder MAGE can read, from the start folder, with the places."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from mage_core.testing.app import DATA_FOLDER, IN_PLACE_ROOT, LINK_OUT, NOTES, REPOSITORY
from mage_core.testing.app import DATA_PARENT as OUTSIDE
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]

HOME = IN_PLACE_ROOT
"""The world's start folder and its one place."""


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig) -> httpx.AsyncClient:
    return make_client(config, headers={"Authorization": f"Bearer {config.token}"})


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


def listing(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_browse_defaults_to_the_start_folder(client: httpx.AsyncClient) -> None:
    default = listing(await client.get("/api/browse"))

    assert default == listing(await client.get("/api/browse", params={"path": HOME}))
    assert (default["path"], default["parent"]) == (HOME, "/")


async def test_browse_marks_git_repositories_and_hides_hidden_folders(
    client: httpx.AsyncClient,
) -> None:
    home = listing(await client.get("/api/browse", params={"path": HOME}))

    # a link to a folder is listed, wherever it leads
    assert [(e["name"], e["is_git_repository"]) for e in home["entries"]] == [
        ("alpha", True),
        ("alpha-link", True),
        ("bare.git", False),
        ("elsewhere", False),
        ("plain", False),
    ]
    assert home["entries"][0] == {"name": "alpha", "path": REPOSITORY, "is_git_repository": True}
    inside = listing(await client.get("/api/browse", params={"path": REPOSITORY}))
    assert (inside["parent"], inside["is_git_repository"]) == (HOME, True)
    assert [e["name"] for e in inside["entries"]] == ["app"]  # no `.git`, no file


async def test_browse_lists_a_folder_outside_home(client: httpx.AsyncClient) -> None:
    outside = listing(await client.get("/api/browse", params={"path": OUTSIDE}))

    assert (outside["path"], outside["parent"]) == (OUTSIDE, "/")
    assert [entry["name"] for entry in outside["entries"]] == ["mage"]


async def test_browse_lists_the_places(client: httpx.AsyncClient) -> None:
    for path in (HOME, OUTSIDE, "/"):
        answer = listing(await client.get("/api/browse", params={"path": path}))

        assert answer["places"] == [{"name": "Home", "path": HOME}]


async def test_parent_is_null_only_at_the_root(client: httpx.AsyncClient) -> None:
    root = listing(await client.get("/api/browse", params={"path": "/"}))
    home = listing(await client.get("/api/browse", params={"path": HOME}))

    assert (root["path"], root["parent"]) == ("/", None)
    assert home["parent"] == "/"


@pytest.mark.parametrize(
    ("query", "path"),
    [
        (f"path={HOME}/alpha/../../data", OUTSIDE),
        (f"path={HOME}/%2e%2e/data", OUTSIDE),
        (f"path={HOME}/%2E%2E%2Fdata", OUTSIDE),
        (f"path={LINK_OUT}", OUTSIDE),
        (f"path={LINK_OUT}/mage", DATA_FOLDER),
    ],
    ids=["dot dot", "encoded dots", "encoded dots and slash", "symlink", "through a symlink"],
)
async def test_dot_dot_and_encoded_dots_resolve_canonically(
    client: httpx.AsyncClient, query: str, path: str
) -> None:
    answer = listing(await client.get(f"/api/browse?{query}"))

    assert answer["path"] == path


async def test_browse_a_relative_path_is_a_404_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/browse", params={"path": "alpha"})

    assert problem(response, 404) == {
        "type": "urn:magetk:problem:path-not-found",
        "title": "No such folder",
        "status": 404,
        "detail": "There is no folder at alpha.",
        "instance": "/api/browse",
    }


async def test_browse_a_file_is_a_422_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/browse", params={"path": NOTES})

    assert problem(response, 422)["type"] == "urn:magetk:problem:not-a-directory"


async def test_browse_a_missing_folder_is_a_404_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/browse", params={"path": f"{HOME}/missing"})

    assert problem(response, 404)["type"] == "urn:magetk:problem:path-not-found"
