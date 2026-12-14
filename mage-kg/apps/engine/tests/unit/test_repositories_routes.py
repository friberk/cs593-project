"""`/api/repositories`: add, list, get and remove repositories read in place, over the fakes
(`fake_app`'s world)."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from mage_core.browse import DirectoryUnreadable, Place
from mage_core.events import EventType
from mage_core.index.model import IndexFailure
from mage_core.testing.app import (
    BARE_REPOSITORY,
    DATA_FOLDER,
    DATA_PARENT,
    IN_PLACE_ROOT,
    LINK_TO_REPOSITORY,
    LOG_FOLDER,
    PLAIN_FOLDER,
    REPOSITORY,
    SUBFOLDER,
    FakeApp,
    world_folders,
)
from mage_core.testing.browse import FakeDirectoryBrowser
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig) -> httpx.AsyncClient:
    return make_client(config, headers={"Authorization": f"Bearer {config.token}"})


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


async def add(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    response = await client.post("/api/repositories", json={"path": path})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def add_indexed(client: httpx.AsyncClient, world: FakeApp, path: str) -> dict[str, Any]:
    """Add the folder and wait for its first index; return the repository as the API then shows
    it."""
    added = await add(client, path)
    await world.settle()
    response = await client.get(f"/api/repositories/{added['id']}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_add_returns_201_with_the_repository_and_starts_its_index(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    world.worker.hold()

    added = await add(client, REPOSITORY)

    assert (added["name"], added["path"], added["updates"]) == ("alpha", REPOSITORY, "live")
    assert added["last_run"] is None
    await world.worker.until_held()
    assert [request.folder for request in world.worker.requests] == [REPOSITORY]
    world.worker.release()


async def test_a_repository_reports_its_index_state(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    repository = await add_indexed(client, world, REPOSITORY)
    index = await world.indexes.get(repository["id"])
    assert index is not None

    assert repository["index"] == {
        "status": "ready",
        "version_label": index.version_label,
        "indexed_at": index.indexed_at.isoformat().replace("+00:00", "Z"),
        "counts": {
            "files": 4,
            "code_files": 4,
            "nodes": 8,
            "relations": 8,
            "relations_dropped": 0,
            "rationale_stripped": 0,
            "failed_sources": 0,
            "skipped_sources": 0,
        },
        "diagnostics": {
            "unclassified": [],
            "sensitive": [],
            "ignored": [],
            "pruned_dirs": [],
            "walk_errors": [],
        },
        "error": None,
    }


async def test_a_repository_reports_its_index_running_and_its_last_failure(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    repository = await add_indexed(client, world, REPOSITORY)
    label = repository["index"]["version_label"]
    world.worker.hold()
    world.worker.script(IndexFailure("timed-out", "the index did not finish within 600 s"))
    world.ports.indexers.want(repository["id"])
    await world.worker.until_held()

    running = (await client.get(f"/api/repositories/{repository['id']}")).json()["index"]
    world.worker.release()
    await world.settle()
    failed = (await client.get(f"/api/repositories/{repository['id']}")).json()["index"]

    assert (running["status"], running["version_label"]) == ("indexing", label)
    assert (failed["status"], failed["version_label"]) == ("failed", label)
    assert failed["error"] == {
        "type": "timed-out",
        "detail": "the index did not finish within 600 s",
    }


async def test_a_repository_never_indexed_has_no_index(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    repository = await world.store()

    body = (await client.get(f"/api/repositories/{repository.id}")).json()

    assert body["index"] is None


@pytest.mark.parametrize(
    ("path", "name"),
    [(PLAIN_FOLDER, "plain"), (SUBFOLDER, "app"), (BARE_REPOSITORY, "bare.git")],
    ids=["a folder without git", "a subfolder of a repository", "a bare repository"],
)
async def test_add_any_folder(client: httpx.AsyncClient, path: str, name: str) -> None:
    added = await add(client, path)

    assert (added["name"], added["path"]) == (name, path)


async def test_add_refuses_the_filesystem_root_as_folder_not_allowed(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/api/repositories", json={"path": "/"})

    assert problem(response, 422) == {
        "type": "urn:magetk:problem:folder-not-allowed",
        "title": "MAGE cannot add this folder",
        "status": 422,
        "detail": "/ is the filesystem root.",
        "instance": "/api/repositories",
    }
    assert (await client.get("/api/repositories")).json() == []


@pytest.mark.parametrize(
    ("path", "detail"),
    [
        (DATA_FOLDER, f"{DATA_FOLDER} is MAGE's own data folder."),
        (LOG_FOLDER, f"{LOG_FOLDER} is inside MAGE's own data folder."),
        (f"{IN_PLACE_ROOT}/elsewhere/mage", f"{DATA_FOLDER} is MAGE's own data folder."),
    ],
    ids=["the data folder", "the log folder inside it", "through a symlink"],
)
async def test_add_refuses_the_data_folder_as_folder_not_allowed(
    client: httpx.AsyncClient, path: str, detail: str
) -> None:
    response = await client.post("/api/repositories", json={"path": path})

    body = problem(response, 422)
    assert (body["type"], body["detail"]) == ("urn:magetk:problem:folder-not-allowed", detail)
    assert (await client.get("/api/repositories")).json() == []


async def test_add_a_folder_holding_the_data_folder_never_watches_it(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    added = await add(client, DATA_PARENT)
    await world.settle()
    world.disk.write(f"{DATA_FOLDER}/repositories/{added['id']}/index/graph.json", b"{}")
    await world.pass_quiet_period()

    assert added["path"] == DATA_PARENT
    assert world.worker.runs == 1


async def test_add_rejects_a_known_path_with_409_naming_the_repository(
    client: httpx.AsyncClient,
) -> None:
    first = await add(client, REPOSITORY)

    again = await client.post("/api/repositories", json={"path": REPOSITORY})
    through_link = await client.post("/api/repositories", json={"path": LINK_TO_REPOSITORY})

    for response in (again, through_link):
        body = problem(response, 409)
        assert body["type"] == "urn:magetk:problem:repository-already-added"
        assert body["repository_id"] == first["id"]


async def test_add_rejects_a_relative_path_as_path_not_found(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/repositories", json={"path": "alpha"})

    assert problem(response, 404)["type"] == "urn:magetk:problem:path-not-found"
    assert (await client.get("/api/repositories")).json() == []


class DeniedBrowser(FakeDirectoryBrowser):
    """A browser whose `resolve` is refused by the operating system, as a macOS privacy (TCC)
    denial refuses a `stat`."""

    async def resolve(self, path: str) -> str:
        raise DirectoryUnreadable(path)


async def test_add_rejects_a_folder_the_system_will_not_let_mage_read(
    make_client: MakeClient, config: AppConfig, world: FakeApp
) -> None:
    denied = DeniedBrowser(
        start=IN_PLACE_ROOT, places=(Place("Home", IN_PLACE_ROOT),), tree=world_folders()
    )
    client = make_client(
        config,
        headers={"Authorization": f"Bearer {config.token}"},
        ports=replace(world.ports, browser=denied),
    )

    response = await client.post("/api/repositories", json={"path": REPOSITORY})

    body = problem(response, 403)
    assert body["type"] == "urn:magetk:problem:directory-unreadable"
    assert body["detail"] == f"MAGE cannot read {REPOSITORY}."
    assert (await client.get("/api/repositories")).json() == []


async def test_list_and_get_repositories(client: httpx.AsyncClient, world: FakeApp) -> None:
    first = await add_indexed(client, world, REPOSITORY)
    second = await add_indexed(client, world, PLAIN_FOLDER)

    listed = (await client.get("/api/repositories")).json()

    assert [repository["id"] for repository in listed] == [first["id"], second["id"]]
    assert listed == [first, second]


async def test_list_and_get_never_start_an_index(client: httpx.AsyncClient, world: FakeApp) -> None:
    repository = await add_indexed(client, world, REPOSITORY)

    await client.get("/api/repositories")
    await client.get(f"/api/repositories/{repository['id']}")
    await world.settle()

    assert world.worker.runs == 1


async def test_get_unknown_repository_is_a_404_problem(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/repositories/repo_missing")

    assert problem(response, 404) == {
        "type": "urn:magetk:problem:repository-not-found",
        "title": "Repository not found",
        "status": 404,
        "detail": "There is no repository repo_missing.",
        "instance": "/api/repositories/repo_missing",
    }


async def test_remove_answers_204_and_forgets_the_repository_keeping_its_index(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    repository = await add_indexed(client, world, REPOSITORY)
    world.folders.seed(repository["id"])

    response = await client.delete(f"/api/repositories/{repository['id']}")

    assert response.status_code == 204
    assert (await client.get(f"/api/repositories/{repository['id']}")).status_code == 404
    assert await world.indexes.get(repository["id"]) is not None
    assert await world.graphs.version(repository["id"]) is None
    assert not world.folders.holds(repository["id"])
    assert not world.watcher.watches(Path(REPOSITORY))
    events = [e.type for e in await world.ports.events.after(0)]
    assert events[-1] is EventType.REPOSITORY_REMOVED


async def test_remove_an_unknown_repository_is_a_404_problem(client: httpx.AsyncClient) -> None:
    response = await client.delete("/api/repositories/repo_missing")

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


async def test_the_scan_route_is_gone(client: httpx.AsyncClient, world: FakeApp) -> None:
    repository = await world.store()

    response = await client.post(f"/api/repositories/{repository.id}/scan")

    assert response.status_code == 404
