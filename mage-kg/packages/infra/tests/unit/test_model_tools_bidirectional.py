"""Unit tests for the 13 `mage` model tools, Three-Snapshot Honesty, pinning, and cursors."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncGenerator, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.repositories import Repository
from mage_core.runfiles import FrozenIndexMismatchError, RelationExample
from mage_core.specs import SpecFile
from mage_core.sysml import (
    Case,
    ExitLeftOut,
    ExitTie,
    Joining,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    PropertyMark,
    RenderedView,
    Satisfaction,
    Source,
    SpecificationMark,
    SysmlDocument,
    ViewNode,
    ViewNotRendered,
    WayInTie,
)
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.sysml import FakeSysmlTool
from mage_infra.mcp.model_tools import model_tools
from mage_infra.mcp.schemas import (
    InspectCodeOutput,
    InspectModelOutput,
    SearchOutput,
    TraceOutput,
)
from mage_infra.mcp.tools import Caller, StructuredResult, Tool
from mage_modeling.specs.trace import Trace, TraceEdge, TraceNode, trace_json

CALLER = Caller("model", None)

PAY_PY = "services/payments/pay.py"
BILLING_PY = "services/billing/invoice.py"
API_PY = "api/checkout.py"
TEST_PAY_PY = "tests/test_payments.py"
REQ_MD = "docs/requirements.md"

PAY_SOURCE = (
    "def charge(amount):\n"
    "    if amount <= 0:\n"
    "        raise ValueError('bad')\n"
    "    return record_charge(amount)\n"
)
BILLING_SOURCE = "def issue_invoice(order_id):\n    return {'id': order_id}\n"
API_SOURCE = "def handle_checkout():\n    return charge(10)\n"
TEST_PAY_SOURCE = (
    "def test_charge_declines():\n"
    "    assert charge(0) == 'declined'\n"
    "\n"
    "def test_charge_ok():\n"
    "    assert charge(10) == 'ok'\n"
)
REQ_DOC = "Payments must decline non-positive amounts.\n"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _CountingModels:
    """Wraps `ModelStore` to count `current()` calls for single-snapshot pinning tests."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.current_calls = 0

    async def current(self, repository_id: str) -> Any:
        self.current_calls += 1
        return await self._inner.current(repository_id)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _CannedSysml(FakeSysmlTool):
    """`FakeSysmlTool` returning hand-built `ModelFacts` and `RenderedView`s for unit tests."""

    def __init__(
        self, canned_facts: ModelFacts, views: dict[str, RenderedView] | None = None
    ) -> None:
        super().__init__()
        self._canned_facts = canned_facts
        self._canned_views = views or {}

    async def facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
        return self._canned_facts

    async def render(self, documents: Sequence[SysmlDocument], view: str) -> RenderedView:
        if view not in self._canned_views:
            raise ViewNotRendered(view, "not found")
        return self._canned_views[view]


def _sample_facts() -> ModelFacts:
    return ModelFacts(
        elements=(
            ModelElement(
                "Bookshop::Bookshop",
                "part def",
                "Bookshop.sysml",
                "Root bookshop",
                None,
                ("services/**", "api/**"),
                (),
            ),
            ModelElement(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                "Handles payments",
                None,
                ("services/payments/**",),
                (),
            ),
            ModelElement(
                "Bookshop::Bookshop::payments",
                "part",
                "Bookshop.sysml",
                None,
                None,
                (),
                (),
            ),
            ModelElement(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                "Handles billing",
                None,
                ("services/billing/**",),
                (),
            ),
            ModelElement(
                "Billing::InvoicePort",
                "port def",
                "Bookshop/Billing.sysml",
                "Invoice port",
                None,
                (),
                (),
            ),
            ModelElement(
                "Payments::Payments::invoices",
                "port",
                "Bookshop/Payments.sysml",
                None,
                None,
                (),
                (),
            ),
            ModelElement(
                "Payments::ChargeOrder",
                "action def",
                "Bookshop/Payments.sysml",
                "Charge an order",
                None,
                (),
                (),
            ),
            ModelElement(
                "Reqs::DeclineBadAmount",
                "requirement def",
                "Bookshop/Requirements.sysml",
                "Decline <= 0",
                None,
                (),
                (),
                sources=(Source(REQ_MD, "Payments must decline non-positive amounts."),),
            ),
            ModelElement(
                "Reqs::declineBadAmount",
                "requirement",
                "Bookshop/Requirements.sysml",
                None,
                None,
                (),
                (),
            ),
            ModelElement(
                "Verify::PaymentsTests",
                "verification def",
                "Bookshop/PaymentsVerification.sysml",
                "Verify payments",
                None,
                (TEST_PAY_PY,),
                (),
                sources=(Source(TEST_PAY_PY, "assert charge(0) == 'declined'"),),
            ),
            ModelElement(
                "BookshopViews::parts",
                "view",
                "Bookshop/Views.sysml",
                None,
                None,
                (),
                (),
            ),
        ),
        libraries=frozenset(),
        joinings=(
            Joining(
                "Bookshop::Bookshop::invoicing",
                "connection",
                "Bookshop.sysml",
                "Bookshop::Bookshop",
                ("Payments::Payments", "Billing::Billing"),
                "async queue",
                ("Payments::Payments::invoices", "Billing::Billing::invoices"),
            ),
        ),
        references=(
            ("Bookshop::Bookshop::payments", "Payments::Payments"),
            ("Reqs::declineBadAmount", "Reqs::DeclineBadAmount"),
        ),
        ports=(
            PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", conjugated=True),
            PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", conjugated=False),
        ),
        cases=(
            Case(
                "Verify::PaymentsTests",
                "verification",
                "Bookshop/PaymentsVerification.sysml",
                "Payments::Payments",
                (),
                ("Reqs::DeclineBadAmount",),
                (),
                objective="Verify payments.",
            ),
        ),
        satisfactions=(
            Satisfaction("Reqs::DeclineBadAmount", "Payments::Payments", "Bookshop::Bookshop"),
        ),
        performs=(
            Perform(
                "Payments::Payments", "Payments::Payments::doCharge", "Payments::ChargeOrder", ()
            ),
        ),
        way_ins=(WayInTie("Payments::ChargeOrder", PAY_PY, "charge"),),
        exit_ties=(ExitTie("Payments::ChargeOrder", 4, "charged", "charge"),),
        exits_not_modelled=(ExitLeftOut("Payments::ChargeOrder", 3, "validation error", "charge"),),
        specifications=(
            SpecificationMark(
                ("Payments::Payments", "Payments::ChargeOrder"),
                "Bookshop/Specifications.sysml",
                "Bookshop/Payments/Payments.tla",
                "Payments",
            ),
        ),
        property_marks=(
            PropertyMark(
                "Reqs::DeclineBadAmount", ("Reqs::declineBadAmount",), "Payments", "DeclinePos", ""
            ),
        ),
    )


def _sample_graph_content() -> tuple[tuple[GraphNode, ...], tuple[GraphRelation, ...]]:
    nodes = (
        GraphNode("file_pay", PAY_PY, "file", "python", PAY_PY, 1),
        GraphNode("fn_charge", "charge()", "function", "python", PAY_PY, 1),
        GraphNode("fn_record", "record_charge()", "function", "python", PAY_PY, 4),
        GraphNode("fn_api", "handle_checkout()", "function", "python", API_PY, 1),
        GraphNode("fn_bill", "issue_invoice()", "function", "python", BILLING_PY, 1),
        GraphNode("fn_test", "test_charge_declines()", "function", "python", TEST_PAY_PY, 1),
        GraphNode("fn_dup_a", "helper()", "function", "python", PAY_PY, 10),
        GraphNode("fn_dup_b", "helper()", "function", "python", BILLING_PY, 10),
    )
    relations = (
        GraphRelation("file_pay", "fn_charge", "contains", confidence="EXTRACTED"),
        GraphRelation(
            "fn_api",
            "fn_charge",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{API_PY}:2",
        ),
        GraphRelation(
            "fn_charge",
            "fn_bill",
            "calls",
            confidence="INFERRED",
            confidence_score=0.8,
            source_location=f"{PAY_PY}:4",
        ),
        GraphRelation(
            "fn_test",
            "fn_charge",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{TEST_PAY_PY}:2",
        ),
        GraphRelation(
            "fn_record",
            "fn_charge",
            "calls",
            confidence="AMBIGUOUS",
            confidence_score=0.2,
            source_location=f"{PAY_PY}:4",
        ),
    )
    return (nodes, relations)


def _sample_trace() -> Trace:
    return Trace(
        nodes=(
            TraceNode(
                "requirement:Reqs::declineBadAmount",
                "requirement",
                "Reqs::declineBadAmount",
                "Decline <= 0",
            ),
            TraceNode("spec:Payments.DeclinePos", "spec", "Payments.DeclinePos", "property"),
            TraceNode(
                "spec:Payments.ChargeOrder_done", "spec", "Payments.ChargeOrder_done", "action"
            ),
            TraceNode("spec:Payments.ok", "spec", "Payments.ok", "variable"),
            TraceNode("spec:Billing.Issue_done", "spec", "Billing.Issue_done", "action"),
            TraceNode(
                "model:Payments::ChargeOrder", "model", "Payments::ChargeOrder", "action def"
            ),
            TraceNode(
                "model:Bookshop::Bookshop::invoicing",
                "model",
                "Bookshop::Bookshop::invoicing",
                "not in the code graph: async queue",
            ),
            TraceNode(
                "code:services/payments/pay.py#charge",
                "code",
                "services/payments/pay.py#charge",
                "symbol, graph fn_charge",
            ),
        ),
        edges=(
            TraceEdge("spec:Payments.DeclinePos", "states", "requirement:Reqs::declineBadAmount"),
            TraceEdge("spec:Payments.DeclinePos", "reads", "spec:Payments.ok"),
            TraceEdge("spec:Payments.ChargeOrder_done", "writes", "spec:Payments.ok"),
            TraceEdge("spec:Payments.ChargeOrder_done", "model", "model:Payments::ChargeOrder"),
            TraceEdge(
                "spec:Payments.ChargeOrder_done", "code", "code:services/payments/pay.py#charge"
            ),
            TraceEdge(
                "spec:Payments.ChargeOrder_done",
                "crosses-stated",
                "model:Bookshop::Bookshop::invoicing",
                pair=("spec:Payments.ChargeOrder_done", "spec:Billing.Issue_done"),
            ),
            TraceEdge(
                "model:Bookshop::Bookshop::invoicing",
                "crosses-stated",
                "spec:Billing.Issue_done",
                pair=("spec:Payments.ChargeOrder_done", "spec:Billing.Issue_done"),
            ),
        ),
    )


def _sample_spec_files(*, with_trace: bool = True) -> list[SpecFile]:
    fill = (
        "---- MODULE PaymentsFill ----\n"
        "\\* @model Payments Payments::Payments\n"
        "\\* @model ChargeOrder_done Payments::ChargeOrder\n"
        f'\\* @code ChargeOrder_done {PAY_PY} charge "return record_charge(amount)"\n'
        "\\* @requirement DeclinePos Reqs::declineBadAmount\n"
        f"\\* @test Declined {TEST_PAY_PY} test_charge_declines "
        f"\"assert charge(0) == 'declined'\"\n"
        "====\n"
    )
    files: list[SpecFile] = [
        SysmlDocument("Bookshop/Payments/PaymentsFill.tla", fill),
    ]
    if with_trace:
        files.append(
            SysmlDocument("Bookshop/Specifications.trace.json", trace_json(_sample_trace()))
        )
    return files


def _sample_docs(*, with_verdicts: bool = True) -> list[SysmlDocument]:
    docs = [
        SysmlDocument("Bookshop.sysml", "package Bookshop {}"),
        SysmlDocument("Bookshop/Payments.sysml", "package Payments {}"),
        SysmlDocument("Bookshop/Billing.sysml", "package Billing {}"),
        SysmlDocument("Bookshop/Requirements.sysml", "package Reqs {}"),
        SysmlDocument("Bookshop/PaymentsVerification.sysml", "package Verify {}"),
        SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}"),
    ]
    if with_verdicts:
        docs.append(
            SysmlDocument(
                "Bookshop/Specifications.sysml",
                (
                    "package BookshopSpecifications {\n"
                    "    verification def PaymentsSpecification {\n"
                    "        subject part : Payments::Payments;\n"
                    '        @Mage::Specification { module = "Payments"; }\n'
                    "    }\n"
                    "    @Mage::Verdict about PaymentsSpecification {\n"
                    '        config = "Bookshop/Payments/Payments.cfg";\n'
                    '        result = "violated";\n'
                    '        property = "DeclinePos";\n'
                    "        states = 12;\n"
                    '        trace = "";\n'
                    '        assumptions = "";\n'
                    "    }\n"
                    "}\n"
                ),
            )
        )
    return docs


@pytest.fixture
async def world() -> AsyncGenerator[FakeApp]:
    async with fake_app() as running:
        yield running


async def _call_tool(tools: dict[str, Tool], tool_name: str, **args: Any) -> Any:
    tool = tools[tool_name]
    parsed = tool.arguments.model_validate(args)
    return await tool.handler(CALLER, parsed)


def _write_repo_files(repo_root: Path) -> dict[str, str]:
    sources = {
        PAY_PY: PAY_SOURCE,
        BILLING_PY: BILLING_SOURCE,
        API_PY: API_SOURCE,
        TEST_PAY_PY: TEST_PAY_SOURCE,
        REQ_MD: REQ_DOC,
    }
    for rel, content in sources.items():
        target = repo_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return {rel: _sha256(content) for rel, content in sources.items()}


async def _setup_repo_with_graph(
    world: FakeApp,
    tmp_path: Path,
    *,
    version: str = "v1",
    with_model: bool = True,
    with_frozen: bool = True,
    with_digests: bool = True,
    with_trace: bool = True,
    model_code_version: str | None = None,
) -> tuple[Repository, _CountingModels, Any]:
    repo_root = tmp_path / "repo"
    digests = _write_repo_files(repo_root)
    repo = await world.store(str(repo_root))
    graph_path = tmp_path / f"graph_{version}.json"
    nodes, rels = _sample_graph_content()
    world.graphs.files[graph_path] = (nodes, rels)  # type: ignore[index]
    world.graphs.stamps[graph_path] = (100, 200)
    await world.ports.graphs.load(repo.id, VersionLabel(version), graph_path)

    # Ensure index record matches `version`
    await world.indexes.put(
        Index(
            repository_id=repo.id,
            version_label=VersionLabel(version),
            graphify_version="0.9.105",
            indexed_at=datetime.now(UTC),
            counts=IndexCounts(5, 4, len(nodes), len(rels), 0, 0, 0, 0),
            diagnostics=IndexDiagnostics((), (), (), (), ()),
            kept=tuple(sorted(digests)),
        )
    )

    facts = _sample_facts()
    views = {
        "BookshopViews::parts": RenderedView(
            "BookshopViews::parts",
            "tree",
            (
                ViewNode(
                    "n1",
                    "payments",
                    "part",
                    "Payments::Payments",
                    "Bookshop::Bookshop::payments",
                    None,
                    (),
                ),
            ),
            (),
            (),
            (),
            (),
        )
    }
    sysml = _CannedSysml(facts, views=views)
    counting_models = _CountingModels(world.ports.models)

    if with_model:
        docs = _sample_docs(with_verdicts=with_trace)
        specs = _sample_spec_files(with_trace=with_trace)
        await world.ports.models.begin_run(repo.id, "run_1", seed=[*docs, *specs])
        await world.ports.models.publish(
            repo.id,
            "run_1",
            "verdicts" if with_trace else "requirements",
            code_version=model_code_version or version,
        )
        if with_frozen:
            rf = world.stores.runfiles
            rf.kept = frozenset(digests)
            rf.code = frozenset({PAY_PY, BILLING_PY, API_PY, TEST_PAY_PY})
            rf.tests = frozenset({TEST_PAY_PY})
            rf.graph = CodeGraph(nodes, rels)
            rf.file_relations = (
                RelationExample(
                    TEST_PAY_PY, "test_charge_declines()", "calls", PAY_PY, "charge()", "function"
                ),
            )
            rf.version_label = model_code_version or version
            rf.digests = digests if with_digests else {}
            await world.ports.runfiles.freeze(repo.id, "run_1")

    ports = replace(world.ports, sysml=sysml, models=counting_models)
    return repo, counting_models, ports


async def test_views_and_view_error_path_call_models_current_once(
    world: FakeApp, tmp_path: Path
) -> None:
    repo, counting_models, ports = await _setup_repo_with_graph(world, tmp_path)
    tools = {t.name: t for t in model_tools(lambda: ports)}

    views_res = await _call_tool(tools, "views", repository=repo.id)
    assert "BookshopViews::parts" in views_res
    assert counting_models.current_calls == 1

    counting_models.current_calls = 0
    view_res = await _call_tool(tools, "view", repository=repo.id, name="BookshopViews::parts")
    assert "Bookshop::Bookshop::payments" in view_res
    assert counting_models.current_calls == 1

    counting_models.current_calls = 0
    missing_res = await _call_tool(tools, "view", repository=repo.id, name="BookshopViews::nope")
    assert "no view BookshopViews::nope" in missing_res
    assert "BookshopViews::parts" in missing_res
    assert counting_models.current_calls == 1


async def test_search_domains_pagination_and_index_superseded(
    world: FakeApp, tmp_path: Path
) -> None:
    # 1. Code works before any model exists
    repo, _, ports = await _setup_repo_with_graph(world, tmp_path, with_model=False)
    tools = {t.name: t for t in model_tools(lambda: ports)}

    code_only = await _call_tool(tools, "search", repository=repo.id, text="charge", domain="both")
    assert isinstance(code_only, StructuredResult)
    assert isinstance(code_only.payload, SearchOutput)
    assert code_only.payload.status == "ok"
    assert code_only.payload.untrusted_repo_text is True
    assert any(
        item.label == "charge()" and item.domain == "code" for item in code_only.payload.items
    )

    no_model = await _call_tool(
        tools, "search", repository=repo.id, text="Payments", domain="model"
    )
    assert isinstance(no_model, StructuredResult)
    assert isinstance(no_model.payload, SearchOutput)
    assert no_model.payload.status == "no_model"

    # 2. With model, both domains + kinds filter + pagination + expired cursor
    repo2, _, ports2 = await _setup_repo_with_graph(world, tmp_path / "m")
    tools2 = {t.name: t for t in model_tools(lambda: ports2)}

    both = await _call_tool(tools2, "search", repository=repo2.id, text="Payments", domain="both")
    assert both.payload.status == "ok"
    assert any(i.domain == "model" and i.id == "Payments::Payments" for i in both.payload.items)

    page1 = await _call_tool(
        tools2, "search", repository=repo2.id, text="e", domain="both", limit=2
    )
    assert page1.payload.status == "ok"
    assert len(page1.payload.items) == 2
    assert page1.payload.coverage.truncated is True
    assert page1.payload.coverage.next_cursor is not None

    page2 = await _call_tool(
        tools2,
        "search",
        repository=repo2.id,
        text="e",
        domain="both",
        limit=2,
        cursor=page1.payload.coverage.next_cursor,
    )
    assert page2.payload.status == "ok"
    assert len(page2.payload.items) >= 1
    assert {i.id for i in page1.payload.items}.isdisjoint({i.id for i in page2.payload.items})

    # Param drift -> cursor_expired
    expired = await _call_tool(
        tools2,
        "search",
        repository=repo2.id,
        text="other",
        domain="both",
        limit=2,
        cursor=page1.payload.coverage.next_cursor,
    )
    assert expired.payload.status == "cursor_expired"

    # 3. Stat-stamp drift on live graph -> index_superseded
    snap = await ports2.graphs.snapshot(repo2.id)
    assert snap is not None
    world.graphs.stamps[snap.graph_path] = (999, 999)
    superseded = await _call_tool(tools2, "search", repository=repo2.id, text="charge")
    assert superseded.payload.status == "index_superseded"


async def test_inspect_code_three_snapshot_honesty_ties_and_source_verification(
    world: FakeApp, tmp_path: Path
) -> None:
    # 1. Stale model + frozen graph + verified source
    repo, _, ports = await _setup_repo_with_graph(
        world, tmp_path, version="v2", model_code_version="v1"
    )
    tools = {t.name: t for t in model_tools(lambda: ports)}

    res = await _call_tool(
        tools,
        "inspect_code",
        repository=repo.id,
        target=f"{PAY_PY}#charge",
        depth=1,
        min_confidence="INFERRED",
        include_source=True,
    )
    assert isinstance(res, StructuredResult)
    out = res.payload
    assert isinstance(out, InspectCodeOutput)
    assert out.status == "ok"
    assert out.snapshot.stale is True
    assert out.snapshot.index_version == "v2"
    assert out.snapshot.code_version == "v1"
    assert out.untrusted_repo_text is True
    assert out.source is not None
    assert out.source.status == "ok"
    assert any("def charge" in ln.text for ln in out.source.lines)
    assert out.live_call_graph is not None
    assert out.live_call_graph.snapshot_index_version == "v2"
    assert {c.label for c in out.live_call_graph.callers} == {
        "handle_checkout()",
        "test_charge_declines()",
    }
    assert out.coverage.ambiguous_edges_hidden == 1
    assert out.model_ties is not None
    assert out.model_ties.model_graph_status == "stale"
    assert {o.qualified_name for o in out.model_ties.file_realization_owners} == {
        "Bookshop::Bookshop",
        "Payments::Payments",
    }
    assert any(t.tie_kind == "way_in" for t in out.model_ties.direct_symbol_ties)
    assert any(r.qualified_name == "Reqs::DeclineBadAmount" for r in out.model_ties.requirements)

    # 2. Live edit on disk before watcher reindex -> source_changed
    (Path(repo.path) / PAY_PY).write_text("# edited on disk\n", encoding="utf-8")
    changed_res = await _call_tool(
        tools, "inspect_code", repository=repo.id, target=f"{PAY_PY}#charge", include_source=True
    )
    assert changed_res.payload.source is not None
    assert changed_res.payload.source.status == "source_changed"

    # 3. Missing frozen graph -> model_graph_status == "unavailable"
    repo_legacy, _, ports_legacy = await _setup_repo_with_graph(
        world, tmp_path / "legacy", with_frozen=False
    )
    tools_legacy = {t.name: t for t in model_tools(lambda: ports_legacy)}
    legacy_res = await _call_tool(
        tools_legacy, "inspect_code", repository=repo_legacy.id, target=f"{PAY_PY}#charge"
    )
    assert legacy_res.payload.model_ties is not None
    assert legacy_res.payload.model_ties.model_graph_status == "unavailable"

    # 4. Ambiguous symbol target -> ambiguous_candidates
    ambig = await _call_tool(tools, "inspect_code", repository=repo.id, target="helper")
    assert ambig.payload.status == "ambiguous_candidates"
    assert len(ambig.payload.candidates) == 2


async def test_inspect_model_pre_verdicts_unavailable_and_source_changed(
    world: FakeApp, tmp_path: Path
) -> None:
    # 1. Pre-verdicts (no Specifications.trace.json)
    repo, _, ports = await _setup_repo_with_graph(world, tmp_path / "pre", with_trace=False)
    tools = {t.name: t for t in model_tools(lambda: ports)}

    pre = await _call_tool(
        tools,
        "inspect_model",
        repository=repo.id,
        element="Payments::Payments",
        include_source=True,
    )
    assert isinstance(pre, StructuredResult)
    out = pre.payload
    assert isinstance(out, InspectModelOutput)
    assert out.status == "ok"
    assert out.element == "Payments::Payments"
    assert out.usage_or_def == "definition"
    assert out.realizing_files is not None
    assert out.realizing_files.status == "ok"
    assert out.message is not None
    assert "not_yet_published" in out.message
    assert out.untrusted_repo_text is True

    # 2. With trace + live edit on disk -> source_changed on source excerpts & tie match
    repo2, _, ports2 = await _setup_repo_with_graph(world, tmp_path / "full")
    tools2 = {t.name: t for t in model_tools(lambda: ports2)}
    (Path(repo2.path) / TEST_PAY_PY).write_text("# modified test\n", encoding="utf-8")

    edited = await _call_tool(
        tools2,
        "inspect_model",
        repository=repo2.id,
        element="Reqs::DeclineBadAmount",
        include_source=True,
    )
    assert edited.payload.status == "ok"
    assert any(t.match == "document" for t in edited.payload.symbol_ties)

    edited_case = await _call_tool(
        tools2,
        "inspect_model",
        repository=repo2.id,
        element="Verify::PaymentsTests",
        include_source=True,
    )
    assert edited_case.payload.source is not None
    assert edited_case.payload.source.status == "source_changed"

    # 3. Missing frozen index -> realizing_files.status == "unavailable"
    repo_leg, _, ports_leg = await _setup_repo_with_graph(
        world, tmp_path / "leg", with_frozen=False
    )
    tools_leg = {t.name: t for t in model_tools(lambda: ports_leg)}
    leg = await _call_tool(tools_leg, "inspect_model", repository=repo_leg.id, element="Payments")
    assert leg.payload.realizing_files is not None
    assert leg.payload.realizing_files.status == "unavailable"


async def test_trace_traceability_and_call_modes_with_pagination(
    world: FakeApp, tmp_path: Path
) -> None:
    # 1. Pre-verdicts traceability -> status == "not_yet_published"
    repo_pre, _, ports_pre = await _setup_repo_with_graph(world, tmp_path / "pre", with_trace=False)
    tools_pre = {t.name: t for t in model_tools(lambda: ports_pre)}
    pre_trace = await _call_tool(
        tools_pre, "trace", repository=repo_pre.id, start="Reqs::declineBadAmount"
    )
    assert isinstance(pre_trace, StructuredResult)
    assert isinstance(pre_trace.payload, TraceOutput)
    assert pre_trace.payload.status == "not_yet_published"

    # 2. Published trace: roundtrip + crosses-stated
    repo, _, ports = await _setup_repo_with_graph(world, tmp_path / "full")
    tools = {t.name: t for t in model_tools(lambda: ports)}

    tr = await _call_tool(
        tools,
        "trace",
        repository=repo.id,
        start="spec:Payments.ChargeOrder_done",
        direction="both",
        mode="traceability",
    )
    assert tr.payload.status == "ok"
    assert tr.payload.untrusted_repo_text is True
    node_ids = {n.id for n in tr.payload.nodes}
    assert "requirement:Reqs::declineBadAmount" in node_ids
    assert "code:services/payments/pay.py#charge" in node_ids
    assert "spec:Billing.Issue_done" in node_ids
    assert any(e.relation == "crosses-stated" for e in tr.payload.edges)

    # 3. Callers / callees modes over live GraphStore.snapshot()
    callers = await _call_tool(
        tools,
        "trace",
        repository=repo.id,
        start=f"{PAY_PY}#charge",
        mode="callers",
        depth=2,
        min_confidence="EXTRACTED",
    )
    assert callers.payload.status == "ok"
    assert callers.payload.mode == "callers"
    assert {n.label for n in callers.payload.nodes} >= {
        "charge()",
        "handle_checkout()",
        "test_charge_declines()",
    }
    assert callers.payload.coverage.ambiguous_edges_hidden >= 1

    callees = await _call_tool(
        tools,
        "trace",
        repository=repo.id,
        start=f"{PAY_PY}#charge",
        mode="callees",
        depth=2,
        min_confidence="INFERRED",
    )
    assert callees.payload.status == "ok"
    assert {n.label for n in callees.payload.nodes} == {"charge()", "issue_invoice()"}


async def test_touches_with_symbols_and_include_callers_separates_direct_and_callers(
    world: FakeApp, tmp_path: Path
) -> None:
    repo, _, ports = await _setup_repo_with_graph(world, tmp_path / "full")
    tools = {t.name: t for t in model_tools(lambda: ports)}

    # Legacy path-only preserves plain output
    legacy = await _call_tool(tools, "touches", repository=repo.id, paths=[PAY_PY])
    assert isinstance(legacy, str)
    assert f"{PAY_PY}: Payments::Payments" in legacy
    assert "Transitive callers" not in legacy

    # Symbol + include_callers=True separates direct vs transitive callers with witness info
    upgraded = await _call_tool(
        tools,
        "touches",
        repository=repo.id,
        paths=[BILLING_PY],
        symbols=[f"{BILLING_PY}#issue_invoice"],
        include_callers=True,
        depth=2,
    )
    assert isinstance(upgraded, str)
    assert "Direct:" in upgraded
    assert f"{BILLING_PY}: Billing::Billing" in upgraded
    assert "Transitive callers" in upgraded
    assert "charge()" in upgraded
    assert "calls" in upgraded
    assert f"{PAY_PY}:4" in upgraded

    # Missing frozen graph -> explicit unavailable
    repo_leg, _, ports_leg = await _setup_repo_with_graph(
        world, tmp_path / "leg", with_frozen=False
    )
    tools_leg = {t.name: t for t in model_tools(lambda: ports_leg)}
    unavail = await _call_tool(
        tools_leg,
        "touches",
        repository=repo_leg.id,
        paths=[BILLING_PY],
        include_callers=True,
    )
    assert "unavailable" in unavail.lower()


async def test_findings_computes_all_lists_when_frozen_and_honors_source_verification(
    world: FakeApp, tmp_path: Path
) -> None:
    # 1. With frozen graph + verified digests -> restores unreached & computes all 4 lists
    repo, _, ports = await _setup_repo_with_graph(world, tmp_path / "ok")
    tools = {t.name: t for t in model_tools(lambda: ports)}

    ok = await _call_tool(tools, "findings", repository=repo.id)
    assert isinstance(ok, str)
    assert "Parts no test file reaches (1):" in ok
    assert "- Billing::Billing" in ok
    assert "not told here" not in ok

    # 2. Live edit on disk -> source_changed reported for affected lists, not silent none
    (Path(repo.path) / TEST_PAY_PY).write_text("# changed\n", encoding="utf-8")
    changed = await _call_tool(tools, "findings", repository=repo.id)
    assert "not told here" in changed.splitlines()[1]
    assert "source_changed" in changed.splitlines()[1]
    assert (
        "Parts no test file reaches (1):" in changed
    )  # unreached still computable from frozen graph!

    # 3. Missing digests -> source_unavailable reported; freeze with digests=None fails closed
    repo_nodig, _, ports_nodig = await _setup_repo_with_graph(
        world, tmp_path / "nodig", with_digests=False
    )
    tools_nodig = {t.name: t for t in model_tools(lambda: ports_nodig)}
    nodig = await _call_tool(tools_nodig, "findings", repository=repo_nodig.id)
    assert "not told here" in nodig.splitlines()[1]
    assert "source_unavailable" in nodig.splitlines()[1]
    world.stores.runfiles.digests = None
    with pytest.raises(FrozenIndexMismatchError):
        await world.ports.runfiles.freeze(repo_nodig.id, "run_no_digests")

    # 4. Missing frozen graph -> all 4 lists unavailable
    repo_leg, _, ports_leg = await _setup_repo_with_graph(
        world, tmp_path / "leg", with_frozen=False
    )
    tools_leg = {t.name: t for t in model_tools(lambda: ports_leg)}
    leg = await _call_tool(tools_leg, "findings", repository=repo_leg.id)
    assert "not told here" in leg.splitlines()[1]
    assert "Parts no test file reaches" not in leg
