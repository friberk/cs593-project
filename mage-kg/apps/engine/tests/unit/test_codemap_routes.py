"""The code map's routes, by repository and version label, over the fakes (`fake_app`'s world):
the map, a node, a search, an excerpt, and the Rescan that asks for a fresh index."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from mage_core.repositories import Repository
from mage_core.testing.app import FILES, FakeApp
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]
OLD = "0" * 16


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig) -> httpx.AsyncClient:
    return make_client(config, headers={"Authorization": f"Bearer {config.token}"})


@pytest.fixture
async def indexed(world: FakeApp) -> tuple[Repository, str]:
    """The world's repository, indexed once, and its version label."""
    repository = await world.index()
    index = await world.indexes.get(repository.id)
    assert index is not None
    return repository, index.version_label


def ok(response: httpx.Response) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


async def test_index_answers_202_and_asks_for_a_fresh_index(
    client: httpx.AsyncClient, world: FakeApp, indexed: tuple[Repository, str]
) -> None:
    repository, _ = indexed

    response = await client.post(f"/api/repositories/{repository.id}/index")
    await world.settle()

    assert response.status_code == 202
    assert response.content == b""
    assert world.worker.runs == 2


async def test_index_of_an_unknown_repository_is_a_404_problem(client: httpx.AsyncClient) -> None:
    body = problem(await client.post("/api/repositories/repo_missing/index"), 404)

    assert body["type"] == "urn:magetk:problem:repository-not-found"


async def test_the_code_map_of_the_current_version(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = ok(
        await client.get(f"/api/repositories/{repository.id}/code-map", params={"version": label})
    )

    assert body["version_label"] == label
    assert body["folders"] == ["app", "web"]
    files = {node["file"] for node in body["nodes"] if node["kind"] == "file"}
    assert files == {"app/main.py", "app/pay.py", "web/view.ts"}
    assert body["imports"] == [{"source": "app/main.py", "target": "app/pay.py", "count": 2}]
    assert body["counts"] == {"file": 3, "class": 1, "function": 4, "symbol": 0, "external": 0}
    assert body["cycles"] == []
    assert body["levels"] == {"app/main.py": 1, "app/pay.py": 0, "web/view.ts": 0}
    pay = next(node for node in body["nodes"] if node["id"] == "app_pay_card")
    assert pay == {
        "id": "app_pay_card",
        "label": "Card",
        "kind": "class",
        "language": "python",
        "file": "app/pay.py",
        "line": 5,
    }


async def test_the_superseded_answer_is_a_409_problem_with_the_current_label(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = problem(
        await client.get(f"/api/repositories/{repository.id}/code-map", params={"version": OLD}),
        409,
    )

    assert body["type"] == "urn:magetk:problem:index-superseded"
    assert body["current"] == label
    assert OLD in body["detail"]
    assert label in body["detail"]


async def test_the_code_map_of_a_repository_not_indexed_is_a_409_problem(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    repository = await world.store()

    body = problem(
        await client.get(f"/api/repositories/{repository.id}/code-map", params={"version": OLD}),
        409,
    )

    assert body["type"] == "urn:magetk:problem:repository-not-indexed"
    assert "current" not in body


async def test_the_code_map_needs_a_version(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, _ = indexed

    body = problem(await client.get(f"/api/repositories/{repository.id}/code-map"), 422)

    assert body["type"] == "urn:magetk:problem:validation-error"


async def test_a_code_node_lists_what_it_contains_and_its_relations(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = ok(
        await client.get(
            f"/api/repositories/{repository.id}/code-node",
            params={"version": label, "node_id": "app_pay_card"},
        )
    )

    assert body["node"]["label"] == "Card"
    assert body["contains"] == []
    assert [(r["relation"], r["node"]["id"]) for r in body["relations_out"]] == [
        ("method", "app_pay_card_valid")
    ]
    assert [(r["relation"], r["node"]["id"]) for r in body["relations_in"]] == [
        ("contains", "app_pay")
    ]


async def test_an_unknown_code_node_is_a_404_problem(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = problem(
        await client.get(
            f"/api/repositories/{repository.id}/code-node",
            params={"version": label, "node_id": "nowhere"},
        ),
        404,
    )

    assert body["type"] == "urn:magetk:problem:node-not-found"


async def test_a_search_lists_the_nodes_best_first(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = ok(
        await client.get(
            f"/api/repositories/{repository.id}/code-search",
            params={"version": label, "q": "charge", "limit": 5},
        )
    )

    assert [node["id"] for node in body] == ["app_pay_charge"]


async def test_a_search_needs_text_and_a_limit_from_1_to_100(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed
    path = f"/api/repositories/{repository.id}/code-search"

    for params in ({"version": label, "q": ""}, {"version": label, "q": "a", "limit": 0}):
        problem(await client.get(path, params=params), 422)


async def test_an_excerpt_starts_at_the_nodes_line(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = ok(
        await client.get(
            f"/api/repositories/{repository.id}/code-excerpt",
            params={"version": label, "node_id": "app_pay_card", "lines": 1},
        )
    )

    assert body == {"file": "app/pay.py", "start_line": 5, "text": "class Card:\n"}


async def test_an_excerpt_has_40_lines_unless_asked(
    client: httpx.AsyncClient, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed

    body = ok(
        await client.get(
            f"/api/repositories/{repository.id}/code-excerpt",
            params={"version": label, "node_id": "app_main"},
        )
    )

    assert body["text"] == FILES["app/main.py"].decode()


async def test_an_excerpt_of_a_node_without_source_is_a_404_problem(
    client: httpx.AsyncClient, world: FakeApp, indexed: tuple[Repository, str]
) -> None:
    repository, label = indexed
    world.disk.remove(f"{repository.path}/app/pay.py")

    body = problem(
        await client.get(
            f"/api/repositories/{repository.id}/code-excerpt",
            params={"version": label, "node_id": "app_pay_card"},
        ),
        404,
    )

    assert body["type"] == "urn:magetk:problem:node-not-found"
    assert body["detail"] == f"app_pay_card has no source in {repository.id}."
