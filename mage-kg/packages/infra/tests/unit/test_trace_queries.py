"""Unit tests for `mage_infra.mcp.trace_queries`: shared model_trace facade (single-snapshot
pinning), extended traceability_walk (including legacy ModelFacts filtering), and call_walk."""

import json
from collections.abc import AsyncGenerator

import pytest
from mage_core.index.graph import GraphNode, GraphRelation, LoadedGraph
from mage_core.index.model import VersionLabel
from mage_core.repositories import Repository, RepositoryNotFound
from mage_core.sysml import (
    DirectedFeature,
    Joining,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    SysmlDocument,
)
from mage_core.testing.app import PLAIN_FOLDER, FakeApp, fake_app
from mage_core.testing.sysml import DOCUMENTS
from mage_core.usecases.trace import TraceNotFound
from mage_core.usecases.views import ModelNotPublished
from mage_infra.mcp.trace_queries import (
    call_walk,
    model_trace,
    resolve_call_starts,
    traceability_walk,
)
from mage_modeling.specs.trace import Trace, TraceEdge, TraceNode, trace_json

REQUIREMENT = "requirement:BookshopRequirements::paidOrderIsInvoiced"
PROPERTY = "spec:Billing.InvoicesHaveANumber"
VARIABLE = "spec:Billing.invoices"
ACTION = "spec:Billing.IssueInvoice_issue"
SYMBOL = "code:services/billing.py#issue_invoice"
REL_NODE = "relation:issue->emit"

TRACE = Trace(
    nodes=(
        TraceNode(REQUIREMENT, "requirement", "BookshopRequirements::paidOrderIsInvoiced", ""),
        TraceNode(PROPERTY, "spec", "Billing.InvoicesHaveANumber", "property"),
        TraceNode(VARIABLE, "spec", "Billing.invoices", "variable"),
        TraceNode(ACTION, "spec", "Billing.IssueInvoice_issue", "action"),
        TraceNode(SYMBOL, "code", "services/billing.py#issue_invoice", "symbol, graph n1"),
        TraceNode(
            REL_NODE, "relation", "issue_invoice calls emit", "services/billing.py to log.py"
        ),
    ),
    edges=(
        TraceEdge(PROPERTY, "states", REQUIREMENT),
        TraceEdge(PROPERTY, "reads", VARIABLE),
        TraceEdge(ACTION, "writes", VARIABLE),
        TraceEdge(ACTION, "code", SYMBOL),
        TraceEdge(ACTION, "answers", REL_NODE),
    ),
)


@pytest.fixture
async def world() -> AsyncGenerator[FakeApp]:
    async with fake_app() as running:
        yield running


@pytest.fixture
async def repository(world: FakeApp) -> Repository:
    return await world.index()


async def _publish(
    world: FakeApp,
    repository: Repository,
    run_id: str,
    files: tuple[SysmlDocument, ...],
) -> None:
    index = await world.ports.indexes.get(repository.id)
    assert index is not None
    await world.ports.models.begin_run(repository.id, run_id, seed=files)
    await world.ports.models.publish(
        repository.id,
        run_id,
        "verdicts",
        code_version=index.version_label,
    )


async def test_model_trace_pins_published_snapshot_and_leaves_core_walk_unchanged(
    world: FakeApp, repository: Repository
) -> None:
    await _publish(
        world,
        repository,
        "run_1",
        (*DOCUMENTS, SysmlDocument("Bookshop/Specifications.trace.json", trace_json(TRACE))),
    )
    pinned = await world.ports.models.current(repository.id)
    assert pinned is not None

    # Publish a newer model that has no trace; passing `pinned` still reads run_1's trace
    await _publish(world, repository, "run_2", DOCUMENTS)

    walked = await model_trace(
        world.ports,
        repository.id,
        start="BookshopRequirements::paidOrderIsInvoiced",
        direction="down",
        published=pinned,
    )
    assert walked is not None
    ids = {n.id for n in walked.nodes}
    assert {REQUIREMENT, PROPERTY, VARIABLE, ACTION, SYMBOL} <= ids
    assert REL_NODE not in ids  # core walk does not follow `answers`

    # Without `published`, latest is run_2 which has no trace -> None
    assert (
        await model_trace(
            world.ports,
            repository.id,
            start="BookshopRequirements::paidOrderIsInvoiced",
            direction="down",
        )
        is None
    )


async def test_model_trace_error_mapping(world: FakeApp, repository: Repository) -> None:
    with pytest.raises(RepositoryNotFound):
        await model_trace(world.ports, "repo_missing", start="x", direction="down")

    with pytest.raises(ModelNotPublished):
        await model_trace(world.ports, repository.id, start="x", direction="down")

    await _publish(
        world,
        repository,
        "run_1",
        (*DOCUMENTS, SysmlDocument("Bookshop/Specifications.trace.json", trace_json(TRACE))),
    )
    with pytest.raises(TraceNotFound):
        await model_trace(world.ports, repository.id, start="no/such.py#x", direction="up")


async def test_traceability_walk_supports_both_extended_relations_and_legacy_facts(
    world: FakeApp, repository: Repository
) -> None:
    legacy_raw = {
        "nodes": [
            {"id": "spec:Sender", "kind": "spec", "label": "Sender", "detail": "module"},
            {
                "id": "spec:Sender.ActA_sendA",
                "kind": "spec",
                "label": "Sender.ActA_sendA",
                "detail": "action",
            },
            {
                "id": "spec:Sender.ActB_sendB",
                "kind": "spec",
                "label": "Sender.ActB_sendB",
                "detail": "action",
            },
            {"id": "spec:Receiver", "kind": "spec", "label": "Receiver", "detail": "module"},
            {
                "id": "spec:Receiver.TakeA_recvA",
                "kind": "spec",
                "label": "Receiver.TakeA_recvA",
                "detail": "action",
            },
            {
                "id": "spec:Receiver.TakeB_recvB",
                "kind": "spec",
                "label": "Receiver.TakeB_recvB",
                "detail": "action",
            },
            {
                "id": "model:Bookshop::Bookshop::shared",
                "kind": "model",
                "label": "Bookshop::Bookshop::shared",
                "detail": "not in the code graph: bus",
            },
            {
                "id": "model:Sender::Sender",
                "kind": "model",
                "label": "Sender::Sender",
                "detail": "part def",
            },
            {
                "id": "model:Receiver::Receiver",
                "kind": "model",
                "label": "Receiver::Receiver",
                "detail": "part def",
            },
            {
                "id": REL_NODE,
                "kind": "relation",
                "label": "issue_invoice calls emit",
                "detail": "a",
            },
        ],
        "edges": [
            {"source": "spec:Sender", "relation": "model", "target": "model:Sender::Sender"},
            {"source": "spec:Receiver", "relation": "model", "target": "model:Receiver::Receiver"},
            {
                "source": "spec:Sender.ActA_sendA",
                "relation": "crosses-stated",
                "target": "model:Bookshop::Bookshop::shared",
            },
            {
                "source": "model:Bookshop::Bookshop::shared",
                "relation": "crosses-stated",
                "target": "spec:Receiver.TakeA_recvA",
            },
            {
                "source": "spec:Sender.ActB_sendB",
                "relation": "crosses-stated",
                "target": "model:Bookshop::Bookshop::shared",
            },
            {
                "source": "model:Bookshop::Bookshop::shared",
                "relation": "crosses-stated",
                "target": "spec:Receiver.TakeB_recvB",
            },
            {"source": "spec:Receiver.TakeA_recvA", "relation": "answers", "target": REL_NODE},
        ],
    }
    facts = ModelFacts(
        elements=(
            ModelElement("Sender::Sender", "part def", "Doc.sysml", None, None, (), ()),
            ModelElement("Receiver::Receiver", "part def", "Doc.sysml", None, None, (), ()),
            ModelElement(
                "Bookshop::Bookshop::shared", "connection", "Doc.sysml", None, None, (), ()
            ),
        ),
        libraries=frozenset(),
        ports=(
            PortTyping("Sender::Sender::out", "Shared::Port", False),
            PortTyping("Receiver::Receiver::in", "Shared::Port", True),
        ),
        directed=(
            DirectedFeature("Shared::Port", "msgA", "out", "item", "Shared::MsgA"),
            DirectedFeature("Shared::Port", "msgB", "out", "item", "Shared::MsgB"),
        ),
        performs=(
            Perform("Sender::Sender", "Sender::Sender::runA", "Sender::ActA", ()),
            Perform("Sender::Sender", "Sender::Sender::runB", "Sender::ActB", ()),
            Perform("Receiver::Receiver", "Receiver::Receiver::takeA", "Receiver::TakeA", ()),
            Perform("Receiver::Receiver", "Receiver::Receiver::takeB", "Receiver::TakeB", ()),
        ),
        steps=(
            Step("Sender::ActA", "sendA", "send", "out", None, sends="new Shared::MsgA"),
            Step("Sender::ActB", "sendB", "send", "out", None, sends="new Shared::MsgB"),
            Step("Receiver::TakeA", "recvA", "accept", "in", "Shared::MsgA"),
            Step("Receiver::TakeB", "recvB", "accept", "in", "Shared::MsgB"),
        ),
        joinings=(
            Joining(
                "Bookshop::Bookshop::shared",
                "connection",
                "Doc.sysml",
                "Bookshop::Bookshop",
                ("Sender::Sender", "Receiver::Receiver"),
                "bus",
                ("Sender::Sender::out", "Receiver::Receiver::in"),
            ),
        ),
    )

    await _publish(
        world,
        repository,
        "run_1",
        (*DOCUMENTS, SysmlDocument("Bookshop/Specifications.trace.json", json.dumps(legacy_raw))),
    )

    # Walk down from ActA_sendA -> reaches TakeA_recvA and REL_NODE, never TakeB_recvB
    walked = await traceability_walk(
        world.ports,
        repository.id,
        start="spec:Sender.ActA_sendA",
        direction="both",
        facts=facts,
    )
    assert walked is not None
    ids = {n.id for n in walked.nodes}
    assert {"spec:Sender.ActA_sendA", "spec:Receiver.TakeA_recvA", REL_NODE} <= ids
    assert "spec:Receiver.TakeB_recvB" not in ids


async def test_call_walk_resolves_starts_gates_confidence_and_attaches_parts(
    world: FakeApp, repository: Repository
) -> None:
    # Before any model is published, call_walk still works over the code graph with empty parts
    result_before_model = await call_walk(
        world.ports,
        repository.id,
        start_ids=["app_main_run"],
        direction="callees",
        max_depth=3,
        min_confidence="AMBIGUOUS",
    )
    assert result_before_model is not None
    assert [n.id for n in result_before_model.nodes] == ["app_main_run", "app_pay_charge"]
    assert all(n.parts == () for n in result_before_model.nodes)

    # With a custom LoadedGraph and ModelFacts, part ownership and confidence gating work
    loaded = LoadedGraph(
        VersionLabel("v1"),
        (
            GraphNode("n1", "run()", "function", "python", "app/main.py", 1),
            GraphNode("n2", "charge()", "function", "python", "app/pay.py", 1),
            GraphNode("n3", "helper()", "function", "python", "app/helper.py", 1),
        ),
        (
            GraphRelation("n1", "n2", "calls", confidence="EXTRACTED", source_location="L4"),
            GraphRelation("n2", "n3", "calls", confidence="AMBIGUOUS", source_location="L8"),
        ),
    )
    assert resolve_call_starts(loaded, "app/main.py#run") == ("n1",)
    assert resolve_call_starts(loaded, "app/pay.py") == ("n2",)

    facts = ModelFacts(
        elements=(
            ModelElement(
                "Bookshop::Main", "part def", "Doc.sysml", None, None, ("app/main.py",), ()
            ),
            ModelElement("Bookshop::Pay", "part def", "Doc.sysml", None, None, ("app/pay.py",), ()),
        ),
        libraries=frozenset(),
    )
    walked = await call_walk(
        world.ports,
        repository.id,
        start_ids=["n1"],
        direction="callees",
        max_depth=3,
        min_confidence="INFERRED",
        loaded_graph=loaded,
        facts=facts,
    )
    assert walked is not None
    assert [(n.id, n.parts) for n in walked.nodes] == [
        ("n1", ("Bookshop::Main",)),
        ("n2", ("Bookshop::Pay",)),
    ]
    assert walked.ambiguous_edges_hidden == 1


async def test_call_walk_returns_none_when_no_graph_and_raises_on_unknown_repo(
    world: FakeApp,
) -> None:
    with pytest.raises(RepositoryNotFound):
        await call_walk(world.ports, "repo_missing", start_ids=["x"], direction="callees")

    added = await world.store(PLAIN_FOLDER)
    assert await call_walk(world.ports, added.id, start_ids=["x"], direction="callees") is None
