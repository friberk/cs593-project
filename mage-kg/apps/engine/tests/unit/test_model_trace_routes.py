"""`GET /api/repositories/{id}/model/trace`: the published specifications' trace, walked down from
a requirement or up from a symbol, over the fakes."""

from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest
from mage_core.repositories import Repository
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import FakeApp
from mage_core.testing.sysml import DOCUMENTS
from mage_engine.api.config import AppConfig
from mage_modeling.specs.trace import Trace, TraceEdge, TraceNode, trace_json

MakeClient = Callable[..., httpx.AsyncClient]

REQUIREMENT = "requirement:BookshopRequirements::paidOrderIsInvoiced"
PROPERTY = "spec:Billing.InvoicesHaveANumber"
VARIABLE = "spec:Billing.invoices"
ACTION = "spec:Billing.IssueInvoice_issue"
ELEMENT = "model:Billing::IssueInvoice::issue"
SYMBOL = "code:services/billing.py#issue_invoice"
OTHER = "code:services/payments/api.py#charge_order"

# The Billing slice of the spike's two walks: the requirement is stated by a property that reads
# `invoices`, which the action `IssueInvoice_issue` writes, an element of the model tied to the
# code of `issue_invoice`; one more symbol is in the trace and on no walk of these.
TRACE = Trace(
    nodes=(
        TraceNode(REQUIREMENT, "requirement", "BookshopRequirements::paidOrderIsInvoiced", ""),
        TraceNode(ELEMENT, "model", "Billing::IssueInvoice::issue", "action"),
        TraceNode(PROPERTY, "spec", "Billing.InvoicesHaveANumber", "property"),
        TraceNode(VARIABLE, "spec", "Billing.invoices", "variable"),
        TraceNode(ACTION, "spec", "Billing.IssueInvoice_issue", "action"),
        TraceNode(SYMBOL, "code", "services/billing.py#issue_invoice", "symbol, graph n1"),
        TraceNode(OTHER, "code", "services/payments/api.py#charge_order", "symbol, graph n2"),
    ),
    edges=(
        TraceEdge(PROPERTY, "states", REQUIREMENT),
        TraceEdge(PROPERTY, "reads", VARIABLE),
        TraceEdge(ACTION, "writes", VARIABLE),
        TraceEdge(ACTION, "model", ELEMENT),
        TraceEdge(ACTION, "code", SYMBOL),
    ),
)


def ids(body: dict[str, Any]) -> set[str]:
    return {node["id"] for node in body["nodes"]}


def problem(response: httpx.Response, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture
async def repository(world: FakeApp) -> Repository:
    return await world.index()


@pytest.fixture
def client(make_client: MakeClient, config: AppConfig, world: FakeApp) -> httpx.AsyncClient:
    return make_client(
        config, headers={"Authorization": f"Bearer {config.token}"}, ports=world.ports
    )


async def publish(world: FakeApp, repository: Repository, files: Sequence[SysmlDocument]) -> None:
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    await world.ports.models.begin_run(repository.id, "run_t", seed=files)
    await world.ports.models.publish(
        repository.id,
        "run_t",
        "verdicts",
        code_version=index.version_label,
    )


async def publish_trace(world: FakeApp, repository: Repository) -> None:
    trace = SysmlDocument("Bookshop/Specifications.trace.json", trace_json(TRACE))
    await publish(world, repository, (*DOCUMENTS, trace))


def get_trace(
    client: httpx.AsyncClient, repository: Repository, start: str, direction: str = "down"
) -> Any:
    return client.get(
        f"/api/repositories/{repository.id}/model/trace",
        params={"from": start, "direction": direction},
    )


async def test_down_from_a_requirement_reaches_its_properties_variables_actions_and_code(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_trace(world, repository)

    response = await get_trace(client, repository, "BookshopRequirements::paidOrderIsInvoiced")

    assert response.status_code == 200
    body = response.json()
    assert ids(body) == {REQUIREMENT, PROPERTY, VARIABLE, ACTION, ELEMENT, SYMBOL}
    assert {(e["source"], e["relation"], e["target"]) for e in body["edges"]} == {
        (PROPERTY, "states", REQUIREMENT),
        (PROPERTY, "reads", VARIABLE),
        (ACTION, "writes", VARIABLE),
        (ACTION, "model", ELEMENT),
        (ACTION, "code", SYMBOL),
    }
    symbol = next(n for n in body["nodes"] if n["id"] == SYMBOL)
    assert symbol == {
        "id": SYMBOL,
        "kind": "code",
        "label": "services/billing.py#issue_invoice",
        "detail": "symbol, graph n1",
    }


async def test_up_from_a_symbol_reaches_the_requirement_it_rests_under(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_trace(world, repository)

    response = await get_trace(client, repository, "services/billing.py#issue_invoice", "up")

    assert response.status_code == 200
    assert ids(response.json()) == {SYMBOL, ACTION, VARIABLE, PROPERTY, REQUIREMENT, ELEMENT}


async def test_a_start_may_be_a_node_id(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_trace(world, repository)

    response = await get_trace(client, repository, SYMBOL, "up")

    assert REQUIREMENT in ids(response.json())


async def test_a_start_that_is_no_node_of_the_trace_is_404_trace_not_found(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish_trace(world, repository)

    response = await get_trace(client, repository, "services/nowhere.py#nothing", "up")

    assert problem(response, 404) == {
        "type": "urn:magetk:problem:trace-not-found",
        "title": "No such node in the trace",
        "status": 404,
        "detail": "The published trace has no node services/nowhere.py#nothing.",
        "instance": f"/api/repositories/{repository.id}/model/trace",
    }


async def test_before_any_publication_the_trace_is_404_model_not_published(
    client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await get_trace(client, repository, "BookshopRequirements::paidOrderIsInvoiced")

    assert problem(response, 404)["type"] == "urn:magetk:problem:model-not-published"


async def test_a_published_model_without_a_trace_is_204(
    client: httpx.AsyncClient, world: FakeApp, repository: Repository
) -> None:
    await publish(world, repository, DOCUMENTS)

    response = await get_trace(client, repository, "BookshopRequirements::paidOrderIsInvoiced")

    assert response.status_code == 204
    assert response.content == b""


async def test_the_trace_of_an_unknown_repository_is_404(client: httpx.AsyncClient) -> None:
    response = await client.get(
        "/api/repositories/repo_nope/model/trace", params={"from": "x", "direction": "down"}
    )

    assert problem(response, 404)["type"] == "urn:magetk:problem:repository-not-found"


@pytest.mark.parametrize("start", ["", "x" * 1025])
async def test_the_trace_route_refuses_a_start_of_the_wrong_length(
    client: httpx.AsyncClient, repository: Repository, start: str
) -> None:
    response = await get_trace(client, repository, start)

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_the_trace_route_refuses_a_direction_that_is_neither_down_nor_up(
    client: httpx.AsyncClient, repository: Repository
) -> None:
    response = await get_trace(client, repository, "x", "sideways")

    assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"


async def test_the_trace_route_needs_a_start_and_a_direction(
    client: httpx.AsyncClient, repository: Repository
) -> None:
    for params in ({}, {"from": "x"}, {"direction": "down"}):
        response = await client.get(f"/api/repositories/{repository.id}/model/trace", params=params)

        assert problem(response, 422)["type"] == "urn:magetk:problem:validation-error"
