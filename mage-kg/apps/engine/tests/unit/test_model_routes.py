"""`POST /api/repositories/{id}/derive`, `GET /api/repositories/{id}/model` with its views, and
cancelling a derivation, over the fakes (`fake_app`'s world and its stand-in derive job)."""

import asyncio
import hashlib
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest
from mage_core.jobs import JobState
from mage_core.modelstore import INCREMENTAL_MIN_WORKFLOW_REVISION, CheckpointMetadata
from mage_core.repositories import Repository
from mage_core.runs import DECLARED_STEPS, DeriveRequest, RunStatus
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import PLAIN_FOLDER, REPOSITORY, WAIT_S, FakeApp
from mage_core.testing.derive import Derivations, define_derivation
from mage_core.testing.drift import FakeDriftCheck
from mage_core.testing.sysml import BOOKSHOP, DOCUMENTS, step_5, with_text
from mage_engine.api.config import AppConfig

MakeClient = Callable[..., httpx.AsyncClient]

UNASSIGNED = BOOKSHOP.replace(
    "    part def Bookshop {\n",
    '    part def Bookshop {\n        @Mage::Unassigned { path = "docs/**"; }\n',
)


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig) -> httpx.AsyncClient:
    return make_client(config, headers={"Authorization": f"Bearer {config.token}"})


@pytest.fixture
async def derivations(world: FakeApp) -> Derivations:
    held = Derivations(parts=("billing", "payments"))
    await define_derivation(world, held)
    return held  # a run still held when the test ends is cut off with the world


@pytest.fixture
async def repository(world: FakeApp) -> Repository:
    return await world.index()


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


async def publish(world: FakeApp, repository: Repository, run_id: str = "run_a") -> None:
    """What a derivation does at its end, with an unassigned pattern in its system file."""
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    documents = with_text(DOCUMENTS, "Bookshop.sysml", UNASSIGNED)
    await world.ports.models.begin_run(repository.id, run_id, seed=documents)
    await world.ports.models.publish(
        repository.id,
        run_id,
        "structure",
        code_version=index.version_label,
    )


async def test_start_derive_answers_202_with_the_queued_run(
    client: httpx.AsyncClient, derivations: Derivations, repository: Repository
) -> None:
    response = await client.post(f"/api/repositories/{repository.id}/derive")

    assert response.status_code == 202
    body = response.json()
    assert (body["repository_id"], body["kind"], body["trigger"]) == (
        repository.id,
        "derive",
        "manual",
    )
    assert (body["until"], body["include_views"]) == ("views", True)
    assert body["status"] in {"queued", "running"}
    assert [step["name"] for step in body["steps"]] == [
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
        "views",
    ]
    await derivations.until_entered(body["id"])


async def test_start_derive_of_an_unknown_repository_is_404(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/repositories/repo_nope/derive")

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


async def test_start_derive_of_a_repository_without_an_index_is_409(
    client: httpx.AsyncClient, world: FakeApp
) -> None:
    repository = await world.store(PLAIN_FOLDER)  # stored, never indexed

    response = await client.post(f"/api/repositories/{repository.id}/derive")

    assert problem(response, 409) == {
        "type": "urn:magetk:problem:repository-not-indexed",
        "title": "This repository is not indexed yet",
        "status": 409,
        "detail": f"Repository {repository.id} has no index yet.",
        "instance": f"/api/repositories/{repository.id}/derive",
    }


async def test_a_second_start_derive_answers_the_active_run(
    client: httpx.AsyncClient, derivations: Derivations, repository: Repository
) -> None:
    first = await client.post(f"/api/repositories/{repository.id}/derive")
    await derivations.until_entered(first.json()["id"])

    second = await client.post(f"/api/repositories/{repository.id}/derive")

    assert second.status_code == 202
    assert second.json()["id"] == first.json()["id"]
    assert len((await client.get("/api/runs")).json()) == 1


async def test_the_model_route_is_204_before_any_derivation(
    client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await client.get(f"/api/repositories/{repository.id}/model")

    assert response.status_code == 204
    assert response.content == b""


async def test_the_model_route_of_an_unknown_repository_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/repositories/repo_nope/model")

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


async def test_the_model_route_serves_the_published_model(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish(world, repository)
    index = await world.ports.indexes.get(repository.id)
    assert index is not None

    response = await client.get(f"/api/repositories/{repository.id}/model")

    assert response.status_code == 200
    body = response.json()
    published = await world.ports.models.current(repository.id)
    assert published is not None
    assert {key: body[key] for key in body if key != "files"} == {
        "version_id": published.version.id,
        "run_id": "run_a",
        "pass_name": "structure",
        "code_version": index.version_label,
        "derived_at": published.version.published_at.isoformat().replace("+00:00", "Z"),
        "stale": False,
        "unassigned": ["docs/**"],
    }
    assert {file["path"]: file["text"] for file in body["files"]} == {
        document.path: document.text for document in published.documents
    }
    assert [file["path"] for file in body["files"]] == sorted(
        file["path"] for file in body["files"]
    )


async def test_the_model_route_says_the_model_is_stale_once_the_code_has_changed(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish(world, repository)
    world.disk.write(f"{REPOSITORY}/added.py", b"x = 1\n")
    await world.pass_quiet_period()

    response = await client.get(f"/api/repositories/{repository.id}/model")

    assert response.json()["stale"] is True


VIEWS = SysmlDocument(
    "Views.sysml",
    "package BookshopViews {\n"
    "    view tree { expose Payments::**; render Views::asTreeDiagram; }\n"
    "    view table { expose Payments::Payments::*; render Views::asElementTable; }\n"
    "    view whole { expose Bookshop::**; render Views::asTreeDiagram; }\n"
    "}\n",
)


async def publish_documents(
    world: FakeApp, repository: Repository, documents: Sequence[SysmlDocument]
) -> None:
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    await world.ports.models.begin_run(repository.id, "run_v", seed=documents)
    await world.ports.models.publish(
        repository.id,
        "run_v",
        "views",
        code_version=index.version_label,
    )


@pytest.fixture
def views_client(make_client: MakeClient, config: AppConfig, world: FakeApp) -> httpx.AsyncClient:
    """A client of an engine over the fake world, for the routes of the views."""
    return make_client(
        config,
        headers={"Authorization": f"Bearer {config.token}"},
        ports=world.ports,
    )


async def test_the_views_route_is_204_before_any_derivation(
    views_client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await views_client.get(f"/api/repositories/{repository.id}/model/views")

    assert response.status_code == 204
    assert response.content == b""


async def test_the_views_route_of_an_unknown_repository_is_404(
    views_client: httpx.AsyncClient,
) -> None:
    response = await views_client.get("/api/repositories/repo_nope/model/views")

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


async def test_the_views_route_lists_the_views_of_the_published_model(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_documents(world, repository, step_5())

    response = await views_client.get(f"/api/repositories/{repository.id}/model/views")

    assert response.status_code == 200
    assert response.json() == [
        {"qualified_name": "BookshopViews::requirements", "name": "requirements"}
    ]


async def test_the_view_route_renders_a_view_with_the_realizations_of_what_it_draws(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_documents(world, repository, (*DOCUMENTS, VIEWS))

    response = await views_client.get(
        f"/api/repositories/{repository.id}/model/view",
        params={"name": "BookshopViews::tree"},
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["kind"]) == ("BookshopViews::tree", "tree")
    assert (body["columns"], body["rows"], body["notices"]) == ([], [], [])
    nodes = {node["qualified_name"]: node for node in body["nodes"]}
    assert nodes["Payments::Payments"]["realizations"] == ["services/payments/**"]
    assert nodes["Payments"]["realizations"] == []
    assert set(nodes["Payments::Payments"]) == {
        "id",
        "name",
        "kind",
        "type",
        "qualified_name",
        "owner",
        "ports",
        "realizations",
    }


async def test_the_view_route_serves_the_edges_of_a_view(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_documents(world, repository, (*DOCUMENTS, VIEWS))

    response = await views_client.get(
        f"/api/repositories/{repository.id}/model/view",
        params={"name": "BookshopViews::whole"},
    )

    body = response.json()
    nodes = {node["qualified_name"]: node["id"] for node in body["nodes"]}
    assert body["edges"] == [
        {
            "source": nodes["Bookshop::Bookshop"],
            "target": nodes["Bookshop::Bookshop::payments"],
            "kind": "composition",
            "label": None,
            "source_port": None,
            "target_port": None,
        }
    ]


async def test_the_view_route_serves_a_table_as_columns_and_rows(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_documents(world, repository, (*DOCUMENTS, VIEWS))

    response = await views_client.get(
        f"/api/repositories/{repository.id}/model/view",
        params={"name": "BookshopViews::table"},
    )

    body = response.json()
    assert (body["kind"], body["nodes"], body["edges"]) == ("table", [], [])
    assert body["columns"]
    assert body["rows"]


async def test_the_view_route_before_any_publication_is_404_model_not_published(
    views_client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await views_client.get(
        f"/api/repositories/{repository.id}/model/view", params={"name": "BookshopViews::tree"}
    )

    assert problem(response, 404) == {
        "type": "urn:magetk:problem:model-not-published",
        "title": "No model is published yet",
        "status": 404,
        "detail": f"Repository {repository.id} has no published model yet.",
        "instance": f"/api/repositories/{repository.id}/model/view",
    }


async def test_the_view_route_of_an_unknown_repository_is_404(
    views_client: httpx.AsyncClient,
) -> None:
    response = await views_client.get(
        "/api/repositories/repo_nope/model/view", params={"name": "BookshopViews::tree"}
    )

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


async def test_the_view_route_answers_404_view_not_found_naming_the_view_only(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_documents(world, repository, (*DOCUMENTS, VIEWS))

    response = await views_client.get(
        f"/api/repositories/{repository.id}/model/view",
        params={"name": "BookshopViews::missing"},
    )

    body = problem(response, 404)
    assert body["type"] == "urn:magetk:problem:view-not-found"
    assert body["detail"] == "The published model has no view BookshopViews::missing."


@pytest.mark.parametrize("name", ["", "x" * 1025])
async def test_the_view_route_refuses_a_name_of_the_wrong_length(
    views_client: httpx.AsyncClient, repository: Repository, name: str
) -> None:
    response = await views_client.get(
        f"/api/repositories/{repository.id}/model/view", params={"name": name}
    )

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_the_view_route_needs_a_name(
    views_client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await views_client.get(f"/api/repositories/{repository.id}/model/view")

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_cancelling_a_running_derivation_stops_it_with_its_part_jobs(
    client: httpx.AsyncClient, world: FakeApp, derivations: Derivations, repository: Repository
) -> None:
    run = (await client.post(f"/api/repositories/{repository.id}/derive")).json()
    derivations.release(run["id"])
    for part in derivations.parts:
        await derivations.until_entered(f"{run['id']}/{part}")

    response = await client.post(f"/api/runs/{run['id']}/cancel")

    assert response.status_code == 202
    assert response.json()["status"] == RunStatus.CANCELLED.value
    for part in derivations.parts:
        async with asyncio.timeout(WAIT_S):
            await derivations.cut_off(f"{run['id']}/{part}").wait()
    assert (await world.ports.jobs.status(run["id"])).state is JobState.CANCELLED
    assert set((await world.ports.jobs.child_states(run["id"])).values()) == {JobState.CANCELLED}


async def test_start_derive_accepts_optional_json_options_and_coalesces_waiting_request(
    client: httpx.AsyncClient, world: FakeApp, derivations: Derivations, repository: Repository
) -> None:
    first = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"until": "structure", "include_views": False, "no_resume": True, "no_cache": False},
    )
    assert first.status_code == 202
    body = first.json()
    assert (body["until"], body["include_views"]) == ("structure", False)
    assert [step["name"] for step in body["steps"]] == ["system", "structure"]
    await derivations.until_entered(body["id"])

    second = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"until": "behavior", "include_views": True, "no_resume": False, "no_cache": True},
    )
    assert second.status_code == 202
    assert second.json()["id"] == body["id"]
    assert second.json()["until"] == "structure"
    assert world.ports.derive_waiting[repository.id] == DeriveRequest(
        until="behavior", include_views=True, no_resume=False, no_cache=True
    )

    bad = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"until": "unknown-stage"},
    )
    assert problem(bad, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_conformance_route_of_an_unknown_repository_is_404(
    views_client: httpx.AsyncClient,
) -> None:
    response = await views_client.post("/api/repositories/repo_nope/conformance")

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


async def test_conformance_route_before_any_publication_is_404_model_not_published(
    views_client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await views_client.post(f"/api/repositories/{repository.id}/conformance")

    assert problem(response, 404)["type"] == "urn:magetk:problem:model-not-published"


async def test_conformance_route_rejects_invalid_paths_with_422(
    views_client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await views_client.post(
        f"/api/repositories/{repository.id}/conformance",
        json={"paths": ["../escape.py"]},
    )

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_conformance_route_returns_incomplete_when_frozen_baseline_is_missing(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_documents(world, repository, DOCUMENTS)

    response = await views_client.post(f"/api/repositories/{repository.id}/conformance")

    assert response.status_code == 200
    body = response.json()
    assert body["summary_status"] == "incomplete"
    assert body["untrusted_repo_text"] is True
    assert body["ledger"]
    assert all(entry["status"] == "skipped" for entry in body["ledger"])


async def test_conformance_route_returns_clean_and_violated_with_path_filters(
    views_client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    charge_path = "services/payments/charge.py"
    charge_bytes = b"def charge():\n    return 1\n"
    world.disk.write(f"{REPOSITORY}/{charge_path}", charge_bytes)
    await world.pass_quiet_period()
    index = await world.ports.indexes.get(repository.id)
    assert index is not None

    digests = {charge_path: hashlib.sha256(charge_bytes).hexdigest()}
    runfiles = world.stores.runfiles
    runfiles.kept = frozenset({charge_path})
    runfiles.code = frozenset({charge_path})
    runfiles.digests = digests
    runfiles.version_label = index.version_label
    await world.ports.runfiles.freeze(repository.id, "run_c")

    await world.ports.models.begin_run(repository.id, "run_c", seed=DOCUMENTS)
    await world.ports.models.publish(
        repository.id,
        "run_c",
        "system",
        code_version=index.version_label,
    )

    clean_resp = await views_client.post(f"/api/repositories/{repository.id}/conformance")
    assert clean_resp.status_code == 200
    clean_body = clean_resp.json()
    assert clean_body["summary_status"] == "clean"
    assert clean_body["findings"] == []
    assert clean_body["drifted_parts"] == []
    assert clean_body["changed_files"] == []
    assert clean_body["untrusted_repo_text"] is True

    # Remove the realized file and refresh live index -> pattern-matches-nothing violation.
    world.disk.remove(f"{REPOSITORY}/{charge_path}")
    await world.pass_quiet_period()
    updated_index = await world.ports.indexes.get(repository.id)
    assert updated_index is not None
    runfiles.kept = frozenset()
    runfiles.code = frozenset()
    runfiles.digests = {}
    runfiles.version_label = updated_index.version_label

    violated_resp = await views_client.post(
        f"/api/repositories/{repository.id}/conformance",
        json={"paths": [charge_path]},
    )
    assert violated_resp.status_code == 200
    violated_body = violated_resp.json()
    assert violated_body["summary_status"] == "violated"
    assert violated_body["changed_files"] == [charge_path]
    assert "Payments::Payments" in violated_body["drifted_parts"]
    assert any(f["code"] == "pattern-matches-nothing" for f in violated_body["findings"])


async def _publish_incremental_baseline(world: FakeApp, repository: Repository) -> None:
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    semantic = tuple(step for step in DECLARED_STEPS["derive"] if step != "views")
    checkpoint = CheckpointMetadata(
        last_semantic_stage=semantic[-1],
        completed_stages=semantic,
        code_version=index.version_label,
        digests_sha256="d" * 64,
        graph_sha256="g" * 64,
        workflow_revision=INCREMENTAL_MIN_WORKFLOW_REVISION,
        effective_policies={"review": "behavior-specification"},
    )
    await world.ports.models.begin_run(repository.id, "run_base", seed=DOCUMENTS)
    await world.ports.models.publish(
        repository.id,
        "run_base",
        "verdicts",
        code_version=index.version_label,
        checkpoint=checkpoint,
    )


async def test_start_derive_drifted_rejects_invalid_options_and_missing_baseline(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    parts_with_full = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"scope": "full", "parts": ["Payments::Payments"]},
    )
    assert problem(parts_with_full, 422)["type"] == "urn:magetk:problem:derive-request-invalid"

    partial_drifted = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"scope": "drifted", "until": "structure"},
    )
    assert problem(partial_drifted, 422)["type"] == "urn:magetk:problem:derive-request-invalid"

    no_baseline = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"scope": "drifted"},
    )
    assert problem(no_baseline, 409)["type"] == "urn:magetk:problem:derive-baseline-unavailable"

    await _publish_incremental_baseline(world, repository)
    unknown_parts = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"scope": "drifted", "parts": ["Unknown::Part"]},
    )
    assert problem(unknown_parts, 422)["type"] == "urn:magetk:problem:derive-request-invalid"


async def test_start_derive_drifted_returns_204_on_zero_drift_and_202_with_parts(
    client: httpx.AsyncClient, world: FakeApp, derivations: Derivations, repository: Repository
) -> None:
    await _publish_incremental_baseline(world, repository)
    drift_check = world.ports.drift_check
    assert isinstance(drift_check, FakeDriftCheck)
    drift_check.drifted_parts = ()
    drift_check.requires_full = False

    no_drift = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"scope": "drifted"},
    )
    assert no_drift.status_code == 204
    assert no_drift.content == b""
    assert await world.ports.runs.list_all(repository_id=repository.id) == []

    explicit = await client.post(
        f"/api/repositories/{repository.id}/derive",
        json={"scope": "drifted", "parts": ["Payments::Payments"]},
    )
    assert explicit.status_code == 202
    run_id = explicit.json()["id"]
    await derivations.until_entered(run_id)
    stored = await world.ports.runs.get(run_id)
    assert stored is not None
    assert stored.request == DeriveRequest(scope="drifted", parts=("Payments::Payments",))
