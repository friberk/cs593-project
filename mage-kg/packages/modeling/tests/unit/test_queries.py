"""Pure bidirectional code <-> model projections (`mage_modeling.queries`)."""

from mage_core.index.graph import GraphNode, GraphRelation, LoadedGraph
from mage_core.index.model import VersionLabel
from mage_core.specs import SpecFile, TraceStep
from mage_core.sysml import (
    Case,
    DirectedFeature,
    ExitLeftOut,
    ExitTie,
    Joining,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    PropertyMark,
    Satisfaction,
    Source,
    SpecificationMark,
    SysmlDocument,
    WayInTie,
)
from mage_modeling.findings import complete_findings_summary
from mage_modeling.queries import (
    inspect_code_projection,
    inspect_model_projection,
)
from mage_modeling.specs.tags import read_tags
from mage_modeling.specs.trace import Trace, TraceEdge, TraceNode
from mage_modeling.specs.verdicts import Verdict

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
TEST_PAY_SOURCE = (
    "def test_charge_declines():\n"
    "    assert charge(0) == 'declined'\n"
    "\n"
    "def test_charge_ok():\n"
    "    assert charge(10) == 'ok'\n"
)
REQ_DOC = "Payments must decline non-positive amounts.\nPayments must issue one receipt.\n"


def _sample_graph(*, version: str = "v1", extra_ambiguous: bool = True) -> LoadedGraph:
    nodes = [
        GraphNode("file_pay", PAY_PY, "file", "python", PAY_PY, 1),
        GraphNode("fn_charge", "charge()", "function", "python", PAY_PY, 1, end_line=4),
        GraphNode("fn_record", "record_charge()", "function", "python", PAY_PY, 10, end_line=15),
        GraphNode("fn_api", "handle_checkout()", "function", "python", API_PY, 5, end_line=10),
        GraphNode("fn_entry", "main_route()", "function", "python", API_PY, 1, end_line=4),
        GraphNode("fn_bill", "issue_invoice()", "function", "python", BILLING_PY, 3, end_line=8),
        GraphNode("fn_audit", "audit_log()", "function", "python", BILLING_PY, 20, end_line=25),
        GraphNode(
            "fn_test", "test_charge_declines()", "function", "python", TEST_PAY_PY, 1, end_line=3
        ),
        GraphNode("fn_dup_a", "helper()", "function", "python", PAY_PY, 20, end_line=22),
        GraphNode("fn_dup_b", "helper()", "function", "python", BILLING_PY, 30, end_line=32),
    ]
    relations = [
        GraphRelation("file_pay", "fn_charge", "contains", confidence="EXTRACTED"),
        GraphRelation(
            "fn_api",
            "fn_charge",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{API_PY}:7",
        ),
        GraphRelation(
            "fn_entry",
            "fn_api",
            "indirect_call",
            confidence="INFERRED",
            confidence_score=0.75,
            source_location=f"{API_PY}:2",
        ),
        GraphRelation(
            "fn_charge",
            "fn_bill",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{PAY_PY}:4",
        ),
        GraphRelation(
            "fn_bill",
            "fn_audit",
            "calls",
            confidence="INFERRED",
            confidence_score=0.8,
            source_location=f"{BILLING_PY}:6",
        ),
        GraphRelation(
            "fn_test",
            "fn_charge",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{TEST_PAY_PY}:2",
        ),
    ]
    if extra_ambiguous:
        relations.extend(
            [
                GraphRelation(
                    "fn_record",
                    "fn_charge",
                    "calls",
                    confidence="AMBIGUOUS",
                    confidence_score=0.3,
                    source_location=f"{PAY_PY}:12",
                ),
                GraphRelation(
                    "fn_charge",
                    "fn_record",
                    "calls",
                    confidence="AMBIGUOUS",
                    confidence_score=0.3,
                    source_location=f"{PAY_PY}:4",
                ),
            ]
        )
    return LoadedGraph(VersionLabel(version), nodes, relations)


def _sample_facts() -> ModelFacts:
    return ModelFacts(
        elements=(
            ModelElement(
                "Bookshop::Bookshop",
                "part def",
                "Bookshop.sysml",
                "Root system",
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
                "Reqs::ChargeObserved",
                "requirement def",
                "Bookshop/Requirements.sysml",
                "Charge returns ok",
                None,
                (),
                (),
                sources=(Source(TEST_PAY_PY, "assert charge(10) == 'ok'"),),
            ),
            ModelElement(
                "Reqs::chargeObserved",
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
                "Bookshop::Bookshop::invoicing",
                "connection",
                "Bookshop.sysml",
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
            ("Reqs::chargeObserved", "Reqs::ChargeObserved"),
        ),
        ports=(
            PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", conjugated=True),
            PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", conjugated=False),
        ),
        directed=(
            DirectedFeature("Billing::InvoicePort", "request", "in", "item", "Billing::InvoiceReq"),
        ),
        cases=(
            Case(
                "Verify::PaymentsTests",
                "verification",
                "Bookshop/PaymentsVerification.sysml",
                "Payments::Payments",
                (),
                ("Reqs::DeclineBadAmount", "Reqs::ChargeObserved"),
                (),
                objective="Verify charge outcomes.",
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
                "specs/Payments.tla",
                "Payments",
            ),
            SpecificationMark(
                ("Billing::Billing",),
                "Bookshop/Specifications.sysml",
                "specs/Billing.tla",
                "Billing",
            ),
        ),
        property_marks=(
            PropertyMark(
                "Reqs::DeclineBadAmount", ("Reqs::declineBadAmount",), "Payments", "DeclinePos", ""
            ),
        ),
    )


def _sample_spec_files() -> tuple[SpecFile, ...]:
    payments_fill = (
        "---- MODULE PaymentsFill ----\n"
        "\\* @model Payments Payments::Payments\n"
        "\\* @model ChargeOrder_done Payments::ChargeOrder\n"
        f'\\* @code ChargeOrder_done {PAY_PY} charge "return record_charge(amount)"\n'
        "\\* @requirement DeclinePos Reqs::declineBadAmount\n"
        f"\\* @test Declined {TEST_PAY_PY} test_charge_declines "
        f"\"assert charge(0) == 'declined'\"\n"
        "====\n"
    )
    return (SysmlDocument("specs/PaymentsFill.tla", payments_fill),)


def _sample_verdicts() -> tuple[Verdict, ...]:
    return (
        Verdict(
            part="Payments::Payments",
            module="Payments",
            config="Payments_retries",
            scenario="retries",
            assumptions=("At most two retries.",),
            property="DeclinePos",
            result="violated",
            states=42,
            trace=(
                TraceStep("Initial predicate", {"ok": "FALSE"}),
                TraceStep("ChargeOrder_done", {"ok": "FALSE"}),
            ),
            deadline=30.0,
        ),
    )


def _sample_trace() -> Trace:
    return Trace(
        nodes=(
            TraceNode(
                "spec:Payments.ChargeOrder_done", "spec", "Payments.ChargeOrder_done", "action"
            ),
            TraceNode("spec:Billing.Issue_done", "spec", "Billing.Issue_done", "action"),
            TraceNode(
                "model:Bookshop::Bookshop::invoicing",
                "model",
                "Bookshop::Bookshop::invoicing",
                "not in the code graph: async queue",
            ),
        ),
        edges=(
            TraceEdge(
                "spec:Payments.ChargeOrder_done", "crosses-symbol", "spec:Billing.Issue_done"
            ),
            TraceEdge(
                "spec:Payments.ChargeOrder_done",
                "crosses-stated",
                "model:Bookshop::Bookshop::invoicing",
            ),
            TraceEdge(
                "model:Bookshop::Bookshop::invoicing",
                "crosses-stated",
                "spec:Billing.Issue_done",
            ),
        ),
    )


def test_inspect_code_resolves_target_status_and_ambiguous_candidates() -> None:
    graph = _sample_graph()
    assert inspect_code_projection("missing_symbol", graph).status == "not_found"

    ambiguous = inspect_code_projection("helper", graph)
    assert ambiguous.status == "ambiguous_candidates"
    assert [c.node_id for c in ambiguous.candidates] == ["fn_dup_b", "fn_dup_a"]
    assert ambiguous.candidates[0].file == BILLING_PY
    assert ambiguous.candidates[0].line == 30

    by_path_symbol = inspect_code_projection(f"{PAY_PY}#charge", graph)
    assert by_path_symbol.status == "ok"
    assert by_path_symbol.live_node is not None
    assert by_path_symbol.live_node.node_id == "fn_charge"


def test_inspect_code_gates_callers_callees_by_confidence_and_depth() -> None:
    graph = _sample_graph()

    inferred_d1 = inspect_code_projection("fn_charge", graph, depth=1, min_confidence="INFERRED")
    assert inferred_d1.status == "ok"
    assert {n.node_id for n in inferred_d1.callers} == {"fn_api", "fn_test"}
    assert {n.node_id for n in inferred_d1.callees} == {"fn_bill"}
    assert inferred_d1.ambiguous_edges_hidden == 2

    extracted_d2 = inspect_code_projection("fn_charge", graph, depth=2, min_confidence="EXTRACTED")
    # fn_entry -> fn_api is INFERRED, fn_bill -> fn_audit is INFERRED, so excluded at EXTRACTED
    assert {n.node_id for n in extracted_d2.callers} == {"fn_api", "fn_test"}
    assert {n.node_id for n in extracted_d2.callees} == {"fn_bill"}

    ambiguous_d2 = inspect_code_projection("fn_charge", graph, depth=2, min_confidence="AMBIGUOUS")
    assert ambiguous_d2.ambiguous_edges_hidden == 0
    assert {n.node_id for n in ambiguous_d2.callers} == {
        "fn_api",
        "fn_entry",
        "fn_record",
        "fn_test",
    }
    assert {n.node_id for n in ambiguous_d2.callees} == {"fn_bill", "fn_audit", "fn_record"}


def test_inspect_code_separates_symbol_ties_from_file_owners_and_keeps_three_snapshots_honest() -> (
    None
):
    live = _sample_graph(version="v2")
    frozen = _sample_graph(version="v1", extra_ambiguous=False)
    facts = _sample_facts()
    spec_files = _sample_spec_files()
    tags = {"Payments::Payments": read_tags(spec_files[0].text, spec_files[0].path)}

    # 1. Missing frozen graph -> model_graph_status == "unavailable"
    no_frozen = inspect_code_projection(
        f"{PAY_PY}#charge",
        live,
        live_version="v2",
        frozen_graph=None,
        model_code_version="v1",
        facts=facts,
        spec_tags=tags,
    )
    assert no_frozen.model_graph_status == "unavailable"
    assert no_frozen.stale is True
    assert no_frozen.direct_symbol_ties == ()
    assert no_frozen.file_realization_owners == ()

    # 2. With frozen graph (stale=True) -> frozen ties + file realization owners separated
    proj = inspect_code_projection(
        f"{PAY_PY}#charge",
        live,
        live_version="v2",
        frozen_graph=frozen,
        model_code_version="v1",
        facts=facts,
        documents=(
            SysmlDocument("Bookshop.sysml", ""),
            SysmlDocument("Bookshop/Payments.sysml", ""),
        ),
        spec_files=spec_files,
        spec_tags=tags,
        verdicts=_sample_verdicts(),
        texts={PAY_PY: PAY_SOURCE, TEST_PAY_PY: TEST_PAY_SOURCE, REQ_MD: REQ_DOC},
        source_statuses={PAY_PY: "verified", TEST_PAY_PY: "verified", REQ_MD: "verified"},
        frozen_code=frozenset({PAY_PY, BILLING_PY, API_PY, TEST_PAY_PY}),
        frozen_tests=frozenset({TEST_PAY_PY}),
        include_source=True,
    )
    assert proj.model_graph_status == "ok"
    assert proj.stale is True
    assert proj.live_version == "v2"
    assert proj.model_code_version == "v1"

    # file_realization_owners holds glob matches, NOT symbol ties
    owner_names = {o.qualified_name for o in proj.file_realization_owners}
    assert owner_names == {"Bookshop::Bookshop", "Payments::Payments"}
    tie_kinds = {t.tie_kind for t in proj.direct_symbol_ties}
    assert {"way_in", "exit", "exit_not_modelled", "code"} <= tie_kinds
    assert all(t.path == PAY_PY and t.symbol == "charge" for t in proj.direct_symbol_ties)

    # Linked actions, requirements, verification cases, specs, verdicts
    assert {a.qualified_name for a in proj.actions} == {"Payments::ChargeOrder"}
    assert "Reqs::DeclineBadAmount" in {r.qualified_name for r in proj.requirements}
    assert {c.qualified_name for c in proj.verification_cases} == {"Verify::PaymentsTests"}
    assert {s.module for s in proj.specifications} == {"Payments"}
    assert len(proj.verdicts) == 1
    verdict = proj.verdicts[0]
    assert verdict.result == "violated"
    assert verdict.assumptions == ("At most two retries.",)
    assert verdict.counterexample is not None
    assert verdict.counterexample.actions == ("ChargeOrder_done",)
    assert proj.source_excerpt is not None
    assert proj.source_excerpt.status == "verified"
    assert proj.source_excerpt.text is not None
    assert "def charge" in proj.source_excerpt.text


def test_inspect_model_resolves_def_vs_usage_conjugated_port_and_spec_name() -> None:
    facts = _sample_facts()
    spec_files = _sample_spec_files()
    tags = {"Payments::Payments": read_tags(spec_files[0].text, spec_files[0].path)}

    # definition vs usage: short name "payments" vs "Payments" (case-sensitive distinguishes)
    def_proj = inspect_model_projection("Payments", facts)
    assert def_proj.status == "ok"
    assert def_proj.element is not None
    assert def_proj.element.qualified_name == "Payments::Payments"
    assert def_proj.is_definition is True

    usage_proj = inspect_model_projection("payments", facts)
    assert usage_proj.status == "ok"
    assert usage_proj.element is not None
    assert usage_proj.element.qualified_name == "Bookshop::Bookshop::payments"
    assert usage_proj.is_definition is False

    # conjugated port ~P
    conj_proj = inspect_model_projection("~Billing::InvoicePort", facts)
    assert conj_proj.status == "ok"
    assert conj_proj.element is not None
    assert conj_proj.element.qualified_name == "Billing::InvoicePort"
    assert conj_proj.conjugated is True
    assert any(
        p.port == "Payments::Payments::invoices" and p.conjugated for p in conj_proj.owned_ports
    )

    # spec:<Module>.<name>
    spec_proj = inspect_model_projection(
        "spec:Payments.ChargeOrder_done",
        facts,
        spec_files=spec_files,
        spec_tags=tags,
        verdicts=_sample_verdicts(),
        trace=_sample_trace(),
    )
    assert spec_proj.status == "ok"
    assert spec_proj.element is not None
    assert spec_proj.element.module == "Payments"
    assert any(t.tie_kind == "code" and t.symbol == "charge" for t in spec_proj.symbol_ties)
    assert len(spec_proj.crossings) == 2
    assert {c.relation for c in spec_proj.crossings} == {"crosses-symbol", "crosses-stated"}


def test_inspect_model_handles_overlapping_realizations_and_source_match() -> None:
    facts = _sample_facts()
    frozen_kept = frozenset({PAY_PY, f"{PAY_PY}.extra", API_PY, BILLING_PY, TEST_PAY_PY, REQ_MD})

    # Overlapping parent/child realizations on Bookshop::Bookshop
    root_proj = inspect_model_projection(
        "Bookshop::Bookshop",
        facts,
        frozen_kept=frozen_kept,
        frozen_code=frozenset({PAY_PY, API_PY, BILLING_PY, TEST_PAY_PY}),
        frozen_tests=frozenset({TEST_PAY_PY}),
        trace=None,  # before verdicts pass
    )
    assert root_proj.realizations.status == "ok"
    assert root_proj.trace_status == "not_yet_published"
    assert set(root_proj.realizations.all_files) == {PAY_PY, f"{PAY_PY}.extra", API_PY, BILLING_PY}
    # API_PY is exclusive to Bookshop::Bookshop; PAY_PY and BILLING_PY overlap with children
    assert root_proj.realizations.own_files == (API_PY,)
    assert dict(root_proj.realizations.overlapping_children) == {
        "Billing::Billing": (BILLING_PY,),
        "Payments::Payments": (PAY_PY, f"{PAY_PY}.extra"),
    }

    # Missing frozen_kept -> unavailable
    no_kept = inspect_model_projection("Payments::Payments", facts, frozen_kept=None)
    assert no_kept.realizations.status == "unavailable"
    assert no_kept.realizations.all_files == ()

    # @Mage::Source classification: document, exact, ambiguous, source_changed, source_unavailable
    doc_req = inspect_model_projection(
        "Reqs::DeclineBadAmount",
        facts,
        frozen_kept=frozen_kept,
        frozen_code=frozenset({PAY_PY, TEST_PAY_PY}),
        frozen_tests=frozenset({TEST_PAY_PY}),
        texts={REQ_MD: REQ_DOC},
        source_statuses={REQ_MD: "verified"},
    )
    assert doc_req.symbol_ties[0].match == "document"

    exact_req = inspect_model_projection(
        "Reqs::ChargeObserved",
        facts,
        frozen_kept=frozen_kept,
        frozen_code=frozenset({PAY_PY, TEST_PAY_PY}),
        frozen_tests=frozenset({TEST_PAY_PY}),
        texts={TEST_PAY_PY: TEST_PAY_SOURCE},
        source_statuses={TEST_PAY_PY: "verified"},
    )
    assert exact_req.symbol_ties[0].match == "exact"

    ambig_req = inspect_model_projection(
        "Reqs::ChargeObserved",
        facts,
        frozen_kept=frozen_kept,
        frozen_code=frozenset({PAY_PY, TEST_PAY_PY}),
        frozen_tests=frozenset({TEST_PAY_PY}),
        texts={TEST_PAY_PY: TEST_PAY_SOURCE + "\n    assert charge(10) == 'ok'\n"},
        source_statuses={TEST_PAY_PY: "verified"},
    )
    assert ambig_req.symbol_ties[0].match == "ambiguous"

    changed_req = inspect_model_projection(
        "Reqs::ChargeObserved",
        facts,
        frozen_kept=frozen_kept,
        texts={TEST_PAY_PY: TEST_PAY_SOURCE},
        source_statuses={TEST_PAY_PY: "source_changed"},
    )
    assert changed_req.symbol_ties[0].match == "source_changed"

    unavail_req = inspect_model_projection(
        "Reqs::ChargeObserved",
        facts,
        frozen_kept=frozen_kept,
        texts=None,
        source_statuses=None,
    )
    assert unavail_req.symbol_ties[0].match == "source_unavailable"


def test_inspect_model_returns_crossings_verdicts_and_findings() -> None:
    facts = _sample_facts()
    spec_files = _sample_spec_files()
    tags = {"Payments::Payments": read_tags(spec_files[0].text, spec_files[0].path)}
    report = complete_findings_summary(
        facts,
        tests=None,
        test_reach=None,
        verdicts=_sample_verdicts(),
        stated={("Payments", "DeclinePos"): "Reqs::declineBadAmount"},
    )

    proj = inspect_model_projection(
        "Payments::Payments",
        facts,
        frozen_kept=frozenset({PAY_PY, TEST_PAY_PY}),
        frozen_code=frozenset({PAY_PY, TEST_PAY_PY}),
        frozen_tests=frozenset({TEST_PAY_PY}),
        spec_files=spec_files,
        spec_tags=tags,
        verdicts=_sample_verdicts(),
        trace=_sample_trace(),
        findings_report=report,
    )
    assert proj.status == "ok"
    assert proj.trace_status == "ok"
    assert any(c.relation == "crosses-stated" and c.reason == "async queue" for c in proj.crossings)
    assert any(c.relation == "crosses-symbol" for c in proj.crossings)
    assert len(proj.verdicts) == 1
    assert proj.verdicts[0].property == "DeclinePos"
    assert proj.findings is not None
    assert proj.findings.statuses["unreached"] == "unavailable"
    assert len(proj.findings.findings.violated) == 1
