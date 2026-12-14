"""`/api/runs`: list and cancel runs, over the fakes (`fake_app`'s world). The runs here are of a
held `derive` job (`HeldJob`): no use case of this build starts one."""

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from mage_core.repositories import Repository
from mage_core.runs import Run
from mage_core.testing.app import PLAIN_FOLDER, WAIT_S, FakeApp, HeldJob, start_run
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig) -> httpx.AsyncClient:
    return make_client(config, headers={"Authorization": f"Bearer {config.token}"})


@pytest.fixture
async def held(world: FakeApp) -> AsyncIterator[HeldJob]:
    job = HeldJob()
    await world.ports.jobs.define(job.definition)
    yield job
    job.release()


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


async def finished_run(world: FakeApp, held: HeldJob, repository: Repository) -> Run:
    held.release()
    run = await start_run(world.ports, repository.id)
    await world.ports.jobs.wait(run.id, timeout_s=WAIT_S)
    return run


async def test_list_runs_filters_by_repository_newest_first(
    client: httpx.AsyncClient, world: FakeApp, held: HeldJob
) -> None:
    alpha = await world.store()
    plain = await world.store(PLAIN_FOLDER)
    first = await finished_run(world, held, alpha)
    second = await finished_run(world, held, plain)
    third = await finished_run(world, held, alpha)

    every = (await client.get("/api/runs")).json()
    of_alpha = (await client.get("/api/runs", params={"repository_id": alpha.id})).json()
    newest = (await client.get("/api/runs", params={"limit": 1})).json()

    assert [run["id"] for run in every] == [third.id, second.id, first.id]
    assert [run["id"] for run in of_alpha] == [third.id, first.id]
    assert [run["id"] for run in newest] == [third.id]


async def test_a_run_shows_its_kind_trigger_and_steps(
    client: httpx.AsyncClient, world: FakeApp, held: HeldJob
) -> None:
    run = await finished_run(world, held, await world.store())

    (shown,) = (await client.get("/api/runs")).json()

    assert (shown["id"], shown["kind"], shown["trigger"], shown["status"]) == (
        run.id,
        "derive",
        "manual",
        "succeeded",
    )
    assert [(step["name"], step["status"]) for step in shown["steps"]] == [
        ("system", "succeeded"),
        ("structure", "succeeded"),
        ("behavior", "succeeded"),
        ("verification", "succeeded"),
        ("requirements", "succeeded"),
        ("specification", "succeeded"),
        ("verdicts", "succeeded"),
        ("views", "succeeded"),
    ]


@pytest.mark.parametrize("limit", [0, 201, "many"])
async def test_list_runs_refuses_a_limit_outside_1_to_200(
    client: httpx.AsyncClient, limit: int | str
) -> None:
    response = await client.get("/api/runs", params={"limit": limit})

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_cancel_run_answers_202_and_the_run_ends_cancelled(
    client: httpx.AsyncClient, world: FakeApp, held: HeldJob
) -> None:
    run = await start_run(world.ports, (await world.store()).id)
    await held.until_entered()

    response = await client.post(f"/api/runs/{run.id}/cancel")
    held.release()
    await world.ports.jobs.wait(run.id, timeout_s=WAIT_S)

    assert response.status_code == 202
    assert (response.json()["id"], response.json()["status"]) == (run.id, "cancelled")
    (shown,) = (await client.get("/api/runs")).json()
    assert shown["status"] == "cancelled"


async def test_cancel_a_finished_run_is_409(
    client: httpx.AsyncClient, world: FakeApp, held: HeldJob
) -> None:
    run = await finished_run(world, held, await world.store())

    response = await client.post(f"/api/runs/{run.id}/cancel")

    assert problem(response, 409) == {
        "type": "urn:magetk:problem:run-not-cancellable",
        "title": "The run has already finished",
        "status": 409,
        "detail": f"Run {run.id} has already finished (succeeded).",
        "instance": f"/api/runs/{run.id}/cancel",
    }


async def test_cancel_an_unknown_run_is_a_404_problem(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/runs/run_missing/cancel")

    assert problem(response, 404) == {
        "type": "urn:magetk:problem:run-not-found",
        "title": "Run not found",
        "status": 404,
        "detail": "There is no run run_missing.",
        "instance": "/api/runs/run_missing/cancel",
    }
