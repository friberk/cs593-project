"""The trace of the specifications (g4.22a): from a requirement down to the code that does the work
(its properties, the variables they read, the actions that write them, those actions' steps in the
model and their code), and from a code symbol up to everything that rests on it, as data. The
fixture is a hand-built copy of the toy's Billing, Checkout and Gateway, composed as Bookshop, with
the walks of the spike (`spike/v2/tlc-output/trace_walks.txt`)."""

import json
from collections.abc import Iterable
from dataclasses import replace

import pytest
from mage_core.index.graph import (
    CodeGraph,
    GraphNode,
    GraphRelation,
    LoadedGraph,
    NodeKind,
)
from mage_core.index.model import VersionLabel
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import (
    DirectedFeature,
    ElementKind,
    Joining,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    SysmlDocument,
)
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.holds import (
    SpecCrossing,
    boundary_relations,
    resolve_code_ties,
)
from mage_modeling.specs.tags import CodeTie, read_tags
from mage_modeling.specs.trace import (
    Trace,
    TraceEdge,
    TraceNode,
    build_trace,
    trace_from_json,
    trace_json,
    walk,
    walk_calls,
    walk_traceability,
)

BILLING_PY_PATH = "services/billing.py"
API_PATH = "services/payments/api.py"
CLIENT_PATH = "services/payments/gateway/client.py"
LOG_PATH = "services/log.py"
AUDIT_PATH = "services/audit.py"

BILLING_PY = """_counter = 0


class Invoice:
    number: str


def issue_invoice(order_id: str, total: float, currency: str) -> Invoice:
    global _counter
    _counter += 1
    emit("issued")
    return Invoice(order_id=order_id)
"""
API_PY = "def charge_order(order_id: str) -> bool:\n    answered = True\n    return answered\n"
CLIENT_PY = "def _post(payload: dict) -> bool:\n    ledger = 1\n    return ledger > 0\n"
LOG_PY = "def emit(line: str) -> None:\n    print(line)\n"
AUDIT_PY = "def record(x: str) -> None:\n    pass\n"
TEXTS = {
    BILLING_PY_PATH: BILLING_PY,
    API_PATH: API_PY,
    CLIENT_PATH: CLIENT_PY,
    LOG_PATH: LOG_PY,
    AUDIT_PATH: AUDIT_PY,
}


def _node(
    id_: str,
    label: str,
    kind: NodeKind,
    file: str,
    line: int | None,
    end_line: int | None = None,
) -> GraphNode:
    return GraphNode(id_, label, kind, "python", file, line, end_line=end_line)


NODES = (
    _node("billing", "billing.py", "file", BILLING_PY_PATH, None),
    _node("invoice", "Invoice", "class", BILLING_PY_PATH, 4, 5),
    _node("issue", "issue_invoice()", "function", BILLING_PY_PATH, 8, 12),
    _node("api", "api.py", "file", API_PATH, None),
    _node("charge_order", "charge_order()", "function", API_PATH, 1, 3),
    _node("client", "client.py", "file", CLIENT_PATH, None),
    _node("post", "_post()", "function", CLIENT_PATH, 1, 3),
    _node("log", "log.py", "file", LOG_PATH, None),
    _node("emit", "emit()", "function", LOG_PATH, 1, 2),
    _node("audit", "audit.py", "file", AUDIT_PATH, None),
    _node("record", "record()", "function", AUDIT_PATH, 1, 2),
    _node("lone", "lone()", "function", API_PATH, 3, 3),
)
RELATIONS = (
    GraphRelation("issue", "emit", "calls"),  # across Billing's boundary, answered by an action
    GraphRelation("invoice", "record", "calls"),  # across it too, left out by a statement
)
GRAPH = CodeGraph(NODES, RELATIONS)

REQUIREMENTS = "BookshopRequirements"
PAID = f"{REQUIREMENTS}::paidOrderIsInvoiced"
CHARGED = f"{REQUIREMENTS}::cardIsChargedThroughProvider"

BILLING = "Billing::Billing"
CHECKOUT = "Payments::Checkout"
GATEWAY = "Gateway::Gateway"
BOOKSHOP = "Bookshop::Bookshop"


def _el(name: str, kind: ElementKind, *realizations: str) -> ModelElement:
    return ModelElement(name, kind, "Bookshop/Doc.sysml", "Doc.", None, realizations, ())


FACTS = ModelFacts(
    elements=(
        _el(PAID, "requirement"),
        _el(CHARGED, "requirement"),
        _el(BILLING, "part def", BILLING_PY_PATH),
        _el("Billing::IssueInvoice", "action def"),
        _el("Billing::IssueInvoice::takeRequest", "accept"),
        _el("Billing::IssueInvoice::issue", "send"),
        _el("Billing::Invoice", "item def"),
        _el(CHECKOUT, "part def", API_PATH),
        _el("Payments::ChargeOrder::answer", "send"),
        _el(GATEWAY, "part def", CLIENT_PATH),
        _el("Gateway::HandleCharge", "action def"),
        _el(BOOKSHOP, "part def"),
        _el("Bookshop::Bookshop::invoicing", "connection"),
    ),
    libraries=frozenset(),
    performs=(
        Perform(BILLING, f"{BILLING}::issueInvoice", "Billing::IssueInvoice", ()),
        Perform(CHECKOUT, f"{CHECKOUT}::chargeOrder", "Payments::ChargeOrder", ()),
        Perform(GATEWAY, f"{GATEWAY}::handleCharge", "Gateway::HandleCharge", ()),
    ),
    steps=(
        Step("Billing::IssueInvoice", "takeRequest", "accept", "invoices", None),
        Step("Billing::IssueInvoice", "issue", "send", "invoices", None),
        Step("Payments::ChargeOrder", "answer", "send", "paymentRequests", None),
    ),
)


def _op(
    name: str,
    reads: Iterable[str] = (),
    writes: Iterable[str] = (),
    calls: Iterable[str] = (),
) -> SpecOperator:
    return SpecOperator(name, 0, 1, frozenset(reads), frozenset(writes), frozenset(calls))


BILLING_TAGS = r"""
\* @model Billing Billing::Billing
\* @files Billing services/billing.py
\* @model step_IssueInvoice Billing::IssueInvoice
\* @model invoices Billing::Invoice
\* @code invoices services/billing.py Invoice "number: str"
\* @model counter Billing::IssueInvoice
\* @code counter services/billing.py issue_invoice "_counter += 1"
\* @model IssueInvoice_takeRequest Billing::IssueInvoice::takeRequest
\* @code IssueInvoice_takeRequest services/billing.py issue_invoice "global _counter"
\* @model IssueInvoice_issue Billing::IssueInvoice::issue
\* @code IssueInvoice_issue services/billing.py issue_invoice "return Invoice(order_id=order_id)"
\* @model IssueInvoice_Store Billing::IssueInvoice
\* @code IssueInvoice_Store services/billing.py issue_invoice "_counter += 1"
\* @model InvoicesHaveANumber Billing::Invoice
\* @requirement InvoicesHaveANumber BookshopRequirements::paidOrderIsInvoiced
\* @model InvoiceNumbersUnique Billing::Invoice
\* @unstated InvoiceNumbersUnique "No file says an invoice's number is its own."
\* @says InvoiceNumbersUnique "An invoice's number is its own."
\* @not-specified Invoice record "the audit trail is not part of billing"
"""
BILLING_READING = SpecReading(
    "Billing",
    ("BillingFill",),
    ("Req", "IssueInvoiceInst"),
    ("step_IssueInvoice", "counter", "phase", "invoices", "ch_invoices_amount"),
    (
        _op("IssueInvoice_takeRequest", ["step_IssueInvoice"], ["step_IssueInvoice"]),
        _op("IssueInvoice_issue", [], ["step_IssueInvoice"], ["IssueInvoice_issue_Effect"]),
        _op("IssueInvoice_issue_Effect", ["invoices", "counter"], ["invoices", "phase"]),
        _op("IssueInvoice_issue_Guard", ["phase"]),
        _op("IssueInvoice_Store", ["counter"], ["counter", "phase"]),
        _op("AgentNext", [], [], ["IssueInvoice_Store"]),
        _op("InvoicesHaveANumber", ["invoices"]),
        _op("InvoiceNumbersUnique", ["invoices"], [], ["IssueInvoice_issue_Guard"]),
    ),
)

CHECKOUT_TAGS = r"""
\* @model Checkout Payments::Checkout
\* @model answered Payments::ChargeOrder::answer
\* @code answered services/payments/api.py charge_order "answered = True"
\* @model ChargeOrder_answer Payments::ChargeOrder::answer
\* @code ChargeOrder_answer services/payments/api.py charge_order "return answered"
"""
CHECKOUT_READING = SpecReading(
    "Checkout",
    ("CheckoutFill",),
    ("Req",),
    ("answered", "ch_invoices_amount"),
    (_op("ChargeOrder_answer", ["answered"], ["answered"]),),
)

GATEWAY_TAGS = r"""
\* @model Gateway Gateway::Gateway
\* @model ledger Gateway::HandleCharge
\* @code ledger services/payments/gateway/client.py _post "ledger = 1"
\* @model Post_Ok Gateway::HandleCharge
\* @code Post_Ok services/payments/gateway/client.py _post "ledger = 1"
\* @model OkMeansTaken Gateway::HandleCharge
\* @requirement OkMeansTaken BookshopRequirements::cardIsChargedThroughProvider
"""
GATEWAY_READING = SpecReading(
    "Gateway",
    ("GatewayFill",),
    ("Req",),
    ("ledger",),
    (_op("Post_Ok", [], ["ledger"]), _op("OkMeansTaken", ["ledger"])),
)

BOOKSHOP_TAGS = r"""
\* @model Bookshop Bookshop::Bookshop
\* @model conn_invoicing_amount Bookshop::Bookshop::invoicing
\* @model PaidOrderIsInvoiced Bookshop::Bookshop
\* @requirement PaidOrderIsInvoiced BookshopRequirements::paidOrderIsInvoiced
\* @model InvoiceOnlyAfterTake Payments::ChargeOrder::answer
\* @unstated InvoiceOnlyAfterTake "No document states it; charge_order asks billing after a take."
\* @says InvoiceOnlyAfterTake "An invoice follows a charge."
\* @model Billing_IssueInvoice_issue Billing::IssueInvoice::issue
\* @model Billing_InvoicesHaveANumber Billing::Invoice
\* @requirement Billing_InvoicesHaveANumber BookshopRequirements::paidOrderIsInvoiced
"""
BOOKSHOP_READING = SpecReading(
    "Bookshop",
    ("BookshopFill",),
    ("Req",),
    (
        "Billing_invoices",
        "Billing_counter",
        "Checkout_answered",
        "Checkout_ch_invoices_amount",
        "Gateway_ledger",
        "conn_invoicing_amount",
    ),
    (
        _op(
            "PaidOrderIsInvoiced",
            ["Checkout_answered", "Gateway_ledger", "Billing_invoices"],
        ),
        _op("InvoiceOnlyAfterTake", ["Billing_invoices", "Gateway_ledger"]),
        _op("Billing_IssueInvoice_issue", [], ["Billing_invoices", "conn_invoicing_amount"]),
        _op("Billing_InvoicesHaveANumber", ["Billing_invoices"]),
    ),
)
SYSTEM_TLA = """---- MODULE BookshopSystem ----
Billing == INSTANCE Billing WITH
    step_IssueInvoice <- Billing_step_IssueInvoice,
    ch_invoices_amount <- conn_invoicing_amount,
    invoices <- Billing_invoices,
    counter <- Billing_counter,
    Req <- Req
Checkout == INSTANCE Checkout WITH
    ch_invoices_amount <- conn_invoicing_amount,
    answered <- Checkout_answered,
    Req <- Req
Gateway == INSTANCE Gateway WITH
    ledger <- Gateway_ledger,
    Req <- Req
Bounds_Billing == INSTANCE BillingFill WITH
    invoices <- {}
====
"""


def _spec(part: str, module: str, reading: SpecReading, *extra: SysmlDocument) -> PartSpec:
    return PartSpec(part, module, (*extra,), reading, (), ())


def _inputs(*parts: PartSpec) -> SpecInputs:
    return SpecInputs(parts, GRAPH, TEXTS, {})


SPECS = _inputs(
    _spec(BILLING, "Billing", BILLING_READING),
    _spec(CHECKOUT, "Checkout", CHECKOUT_READING),
    _spec(GATEWAY, "Gateway", GATEWAY_READING),
    _spec(
        BOOKSHOP,
        "Bookshop",
        BOOKSHOP_READING,
        SysmlDocument("Bookshop/BookshopSystem.tla", SYSTEM_TLA),
    ),
)
TAGS = {
    BILLING: read_tags(BILLING_TAGS, "BillingFill.tla"),
    CHECKOUT: read_tags(CHECKOUT_TAGS, "CheckoutFill.tla"),
    GATEWAY: read_tags(GATEWAY_TAGS, "GatewayFill.tla"),
    BOOKSHOP: read_tags(BOOKSHOP_TAGS, "BookshopFill.tla"),
}
LEVELS = (
    SpecCrossing(
        "Bookshop::Bookshop::invoicing",
        (CHECKOUT, "ChargeOrder_answer"),
        (BILLING, "IssueInvoice_takeRequest"),
        "file",
    ),
    SpecCrossing(
        "Bookshop::Bookshop::charging",
        (BILLING, "IssueInvoice_issue"),
        (GATEWAY, "Post_Ok"),
        "symbol",
    ),
    SpecCrossing(
        "Bookshop::Bookshop::other", (GATEWAY, "Post_Ok"), (CHECKOUT, "ChargeOrder_answer"), "none"
    ),
)


def _trace() -> Trace:
    return build_trace(SPECS, TAGS, FACTS, LEVELS)


def _ids(trace: Trace, kind: str | None = None) -> set[str]:
    return {n.id for n in trace.nodes if kind is None or n.kind == kind}


def _has(trace: Trace, source: str, relation: str, target: str) -> bool:
    return any((e.source, e.relation, e.target) == (source, relation, target) for e in trace.edges)


# the helpers of the graph's rules the trace is built on


def test_a_code_tie_resolves_to_the_nodes_its_quote_lies_in() -> None:
    tie = CodeTie(BILLING_PY_PATH, "issue_invoice", "_counter += 1", 3)
    assert [n.id for n in resolve_code_ties(GRAPH, TEXTS, [tie])[tie]] == ["issue"]


def test_a_tie_to_a_file_resolves_to_the_file_node() -> None:
    tie = CodeTie(BILLING_PY_PATH, "billing.py", "_counter = 0", 3)
    assert [n.id for n in resolve_code_ties(GRAPH, TEXTS, [tie])[tie]] == ["billing"]


@pytest.mark.parametrize(
    "tie",
    [
        CodeTie("services/nothing.py", "x", "x", 1),  # no such file
        CodeTie(BILLING_PY_PATH, "no_such_symbol", "_counter += 1", 1),
        CodeTie(BILLING_PY_PATH, "issue_invoice", "this is not in the file", 1),
        CodeTie(BILLING_PY_PATH, "issue_invoice", "number: str", 1),  # in the file, not the symbol
    ],
    ids=["path", "symbol", "quote", "outside"],
)
def test_a_tie_the_rules_refuse_resolves_to_nothing(tie: CodeTie) -> None:
    assert resolve_code_ties(GRAPH, TEXTS, [tie])[tie] == ()


def test_the_boundary_relations_of_a_leaf_are_answered_or_stated() -> None:
    found = boundary_relations(SPECS, TAGS, FACTS, frozenset())
    assert [(b.part, b.source.id, b.target.id, b.answered_by, b.unspecified) for b in found] == [
        (
            BILLING,
            "invoice",
            "record",
            (),
            "the audit trail is not part of billing",
        ),
        (
            BILLING,
            "issue",
            "emit",
            ("IssueInvoice_Store", "IssueInvoice_issue", "IssueInvoice_takeRequest"),
            None,
        ),
    ]


def test_a_relation_no_action_cites_and_no_statement_names_is_no_boundary_relation_here() -> None:
    bare = {**TAGS, BILLING: replace(TAGS[BILLING], not_specified=())}
    found = boundary_relations(SPECS, bare, FACTS, frozenset())
    assert [(b.source.id, b.target.id) for b in found] == [("issue", "emit")]


# the nodes and the edges


def test_every_requirement_of_the_model_is_a_node() -> None:
    assert _ids(_trace(), "requirement") == {f"requirement:{PAID}", f"requirement:{CHARGED}"}


def test_a_property_states_the_requirement_it_names() -> None:
    trace = _trace()
    assert _has(trace, "spec:Billing.InvoicesHaveANumber", "states", f"requirement:{PAID}")
    assert _has(trace, "spec:Bookshop.PaidOrderIsInvoiced", "states", f"requirement:{PAID}")
    assert _has(trace, "spec:Gateway.OkMeansTaken", "states", f"requirement:{CHARGED}")


def test_an_unstated_property_carries_its_reason_and_what_it_says() -> None:
    node = next(n for n in _trace().nodes if n.id == "spec:Billing.InvoiceNumbersUnique")
    assert "No file says an invoice's number is its own." in node.detail
    assert "An invoice's number is its own." in node.detail
    assert not [e for e in _trace().edges if e.relation == "states" and e.source == node.id]


def test_a_module_holds_its_elements() -> None:
    trace = _trace()
    for element in ("invoices", "IssueInvoice_issue", "InvoicesHaveANumber", "counter"):
        assert _has(trace, "spec:Billing", "holds", f"spec:Billing.{element}")


def test_an_operator_with_no_tie_is_no_node() -> None:
    assert "spec:Billing.IssueInvoice_issue_Effect" not in _ids(_trace())
    assert "spec:Billing.IssueInvoice_issue_Guard" not in _ids(_trace())


def test_an_element_names_its_model_element_and_the_code_it_is_tied_to() -> None:
    trace = _trace()
    assert _has(
        trace, "spec:Billing.IssueInvoice_issue", "model", "model:Billing::IssueInvoice::issue"
    )
    assert _has(
        trace,
        "spec:Billing.IssueInvoice_issue",
        "code",
        "code:services/billing.py#issue_invoice",
    )
    assert _has(trace, "spec:Billing.invoices", "code", "code:services/billing.py#Invoice")


def test_a_code_node_carries_the_graph_id_of_the_symbol() -> None:
    node = next(n for n in _trace().nodes if n.id == "code:services/billing.py#issue_invoice")
    assert (node.kind, node.label) == ("code", "services/billing.py#issue_invoice")
    assert "issue" in node.detail


def test_a_model_node_says_what_kind_of_element_it_is() -> None:
    node = next(n for n in _trace().nodes if n.id == "model:Billing::IssueInvoice::issue")
    assert (node.kind, node.detail) == ("model", "send")


def test_a_tie_the_rules_refuse_makes_no_edge() -> None:
    text = (
        BILLING_TAGS
        + '\\* @code IssueInvoice_Store services/billing.py issue_invoice "not in the file"\n'
        + "\\* @model IssueInvoice_Store Billing::NoSuchElement\n"
    )
    tags = {**TAGS, BILLING: read_tags(text, "BillingFill.tla")}
    trace = build_trace(SPECS, tags, FACTS, LEVELS)
    # the real tie of this element is kept, the broken ones are not
    assert _has(
        trace, "spec:Billing.IssueInvoice_Store", "code", "code:services/billing.py#issue_invoice"
    )
    assert "model:Billing::NoSuchElement" not in _ids(trace)


def test_a_part_of_a_file_pattern_is_tied_to_the_files_it_matches() -> None:
    assert _has(_trace(), "spec:Billing", "files", "code:services/billing.py")


def test_an_action_reads_and_writes_through_the_operators_it_calls() -> None:
    trace = _trace()
    # IssueInvoice_issue primes `invoices` only inside its `_Effect`
    assert _has(trace, "spec:Billing.IssueInvoice_issue", "writes", "spec:Billing.invoices")
    assert _has(trace, "spec:Billing.IssueInvoice_issue", "writes", "spec:Billing.phase")
    assert not _has(
        trace, "spec:Billing.IssueInvoice_takeRequest", "writes", "spec:Billing.invoices"
    )


def test_a_property_reads_what_it_names_and_what_the_operators_it_calls_name() -> None:
    trace = _trace()
    assert _has(trace, "spec:Billing.InvoicesHaveANumber", "reads", "spec:Billing.invoices")
    assert _has(trace, "spec:Billing.InvoiceNumbersUnique", "reads", "spec:Billing.phase")


def test_a_composition_reads_a_variable_of_a_leaf_through_the_instance_renaming() -> None:
    trace = _trace()
    assert _has(trace, "spec:Bookshop.PaidOrderIsInvoiced", "reads", "spec:Billing.invoices")
    assert _has(trace, "spec:Bookshop.PaidOrderIsInvoiced", "reads", "spec:Checkout.answered")
    assert _has(trace, "spec:Bookshop.PaidOrderIsInvoiced", "reads", "spec:Gateway.ledger")
    assert not [n for n in _ids(trace) if n.startswith("spec:Bookshop.Billing_")]


def test_a_composition_s_variable_reaches_its_model_element_through_the_leaf_s_own_tie() -> None:
    """The composition's `Checkout_answered` carries no tie of its own (`holds` reads it through
    the rename): the trace goes through the leaf's variable to the leaf's tie."""
    trace = _trace()
    assert "spec:Bookshop.Checkout_answered" not in _ids(trace)
    assert _has(trace, "spec:Bookshop.PaidOrderIsInvoiced", "reads", "spec:Checkout.answered")
    assert _has(trace, "spec:Checkout.answered", "model", "model:Payments::ChargeOrder::answer")


def test_the_two_ends_of_a_connection_share_one_variable_of_the_composition() -> None:
    reading = replace(
        BOOKSHOP_READING,
        operators=(*BOOKSHOP_READING.operators, _op("Handover", ["conn_invoicing_amount"])),
    )
    specs = _inputs(
        *(p for p in SPECS.parts if p.module != "Bookshop"),
        replace(SPECS.parts[3], reading=reading),
    )
    tags = {
        **TAGS,
        BOOKSHOP: read_tags(
            BOOKSHOP_TAGS
            + '\\* @model Handover Bookshop::Bookshop\n\\* @unstated Handover "a"\n'
            + '\\* @says Handover "b"\n',
            "BookshopFill.tla",
        ),
    }
    trace = build_trace(specs, tags, FACTS, LEVELS)
    assert _has(trace, "spec:Bookshop.Handover", "reads", "spec:Billing.ch_invoices_amount")
    assert _has(trace, "spec:Bookshop.Handover", "reads", "spec:Checkout.ch_invoices_amount")


def test_a_composition_does_not_repeat_the_wrappers_and_aliases_of_its_leaves() -> None:
    ids = _ids(_trace())
    assert "spec:Bookshop.Billing_IssueInvoice_issue" not in ids
    assert "spec:Bookshop.Billing_InvoicesHaveANumber" not in ids
    assert "spec:Bookshop.PaidOrderIsInvoiced" in ids


def test_a_crossing_the_graph_relates_is_an_edge_between_the_two_actions() -> None:
    trace = _trace()
    assert _has(
        trace,
        "spec:Checkout.ChargeOrder_answer",
        "crosses-file",
        "spec:Billing.IssueInvoice_takeRequest",
    )
    assert _has(trace, "spec:Billing.IssueInvoice_issue", "crosses-symbol", "spec:Gateway.Post_Ok")


def test_a_crossing_the_graph_does_not_relate_is_no_edge() -> None:
    assert not [
        e
        for e in _trace().edges
        if e.relation.startswith("crosses") and e.source == "spec:Gateway.Post_Ok"
    ]


def test_a_crossing_taken_on_a_stated_reason_goes_through_its_joining_with_the_reason() -> None:
    """A joining kept with `@Mage::NotInGraph` and a reason: the crossing is no graph edge
    (`crosses-symbol`, `crosses-file`); it goes through the joining, whose detail holds the
    reason, so that a reader sees what it was taken on."""
    reason = "The framework wires the gateway in; the index sees no call."
    stated = replace(LEVELS[2], stated=reason)
    back = replace(stated, sender=stated.receiver, receiver=stated.sender)
    trace = build_trace(SPECS, TAGS, FACTS, (*LEVELS[:2], stated, back))

    joining = "model:Bookshop::Bookshop::other"
    assert _has(trace, "spec:Gateway.Post_Ok", "crosses-stated", joining)
    assert _has(trace, joining, "crosses-stated", "spec:Checkout.ChargeOrder_answer")
    node = next(n for n in trace.nodes if n.id == joining)
    assert node.detail.count(reason) == 1
    assert "not in the code graph" in node.detail
    assert not [
        e
        for e in trace.edges
        if e.relation in ("crosses-symbol", "crosses-file") and e.source == "spec:Gateway.Post_Ok"
    ]
    assert trace_from_json(trace_json(trace)) == trace


def test_a_boundary_relation_is_answered_by_the_actions_that_cite_it() -> None:
    trace = _trace()
    relation = "relation:issue->emit"
    assert _ids(trace, "relation") == {relation, "relation:invoice->record"}
    for action in ("IssueInvoice_issue", "IssueInvoice_takeRequest", "IssueInvoice_Store"):
        assert _has(trace, f"spec:Billing.{action}", "answers", relation)


def test_a_boundary_relation_left_out_is_stated_by_the_module_with_its_reason() -> None:
    trace = _trace()
    assert _has(trace, "spec:Billing", "states-not-specified", "relation:invoice->record")
    node = next(n for n in trace.nodes if n.id == "relation:invoice->record")
    assert "the audit trail is not part of billing" in node.detail


def test_a_part_with_no_reading_adds_nothing() -> None:
    unread = replace(SPECS.parts[0], reading=None)
    trace = build_trace(_inputs(unread, *SPECS.parts[1:]), TAGS, FACTS, ())
    assert "spec:Billing" not in _ids(trace)


def test_the_same_input_gives_the_same_trace_in_any_order() -> None:
    reversed_parts = _inputs(*reversed(SPECS.parts))
    one = build_trace(SPECS, TAGS, FACTS, LEVELS)
    two = build_trace(reversed_parts, dict(reversed(TAGS.items())), FACTS, tuple(reversed(LEVELS)))
    assert one == two
    assert list(one.nodes) == sorted(one.nodes, key=lambda n: n.id)


# the walks of the spike


def test_walking_down_from_a_requirement_reaches_its_properties_variables_actions_and_code() -> (
    None
):
    down = walk(_trace(), PAID, "down")
    assert _ids(down, "requirement") == {f"requirement:{PAID}"}
    properties = {
        "spec:Billing.InvoicesHaveANumber",
        "spec:Bookshop.PaidOrderIsInvoiced",
    }
    assert properties <= _ids(down)
    assert {
        "spec:Billing.invoices",
        "spec:Checkout.answered",
        "spec:Gateway.ledger",
    } <= _ids(down)
    writers = {
        "spec:Billing.IssueInvoice_issue",
        "spec:Checkout.ChargeOrder_answer",
        "spec:Gateway.Post_Ok",
    }
    assert writers <= _ids(down)
    assert {
        "model:Billing::IssueInvoice::issue",
        "model:Payments::ChargeOrder::answer",
        "code:services/billing.py#issue_invoice",
        "code:services/payments/api.py#charge_order",
        "code:services/payments/gateway/client.py#_post",
    } <= _ids(down)


def test_walking_down_leaves_out_what_the_requirement_does_not_rest_on() -> None:
    ids = _ids(walk(_trace(), PAID, "down"))
    assert "spec:Gateway.OkMeansTaken" not in ids  # states another requirement
    assert "spec:Billing.IssueInvoice_takeRequest" not in ids  # writes no variable a property reads
    assert "spec:Billing.InvoiceNumbersUnique" not in ids  # states no requirement
    assert f"requirement:{CHARGED}" not in ids


def test_walking_down_keeps_the_edges_between_what_it_reached() -> None:
    down = walk(_trace(), PAID, "down")
    assert _has(down, "spec:Billing.InvoicesHaveANumber", "states", f"requirement:{PAID}")
    assert _has(down, "spec:Billing.InvoicesHaveANumber", "reads", "spec:Billing.invoices")
    assert _has(down, "spec:Billing.IssueInvoice_issue", "writes", "spec:Billing.invoices")
    assert _has(
        down,
        "spec:Billing.IssueInvoice_issue",
        "code",
        "code:services/billing.py#issue_invoice",
    )


def test_walking_up_from_a_symbol_reaches_the_elements_tied_to_it() -> None:
    up = walk(_trace(), "services/billing.py#issue_invoice", "up")
    assert {
        "spec:Billing.IssueInvoice_takeRequest",
        "spec:Billing.IssueInvoice_issue",
        "spec:Billing.IssueInvoice_Store",
        "spec:Billing.counter",
    } <= _ids(up)
    assert "spec:Gateway.Post_Ok" not in _ids(up)
    # each with the model element it is tied to
    assert "model:Billing::IssueInvoice::issue" in _ids(up)


def test_walking_up_reaches_the_properties_that_read_what_those_elements_write() -> None:
    up = walk(_trace(), "services/billing.py#issue_invoice", "up")
    assert {
        "spec:Billing.InvoicesHaveANumber",
        "spec:Billing.InvoiceNumbersUnique",
        "spec:Bookshop.PaidOrderIsInvoiced",
        "spec:Bookshop.InvoiceOnlyAfterTake",
    } <= _ids(up)


def test_walking_up_ends_in_the_requirements_those_properties_state() -> None:
    up = walk(_trace(), "services/billing.py#issue_invoice", "up")
    assert _ids(up, "requirement") == {f"requirement:{PAID}"}
    unstated = next(n for n in up.nodes if n.id == "spec:Bookshop.InvoiceOnlyAfterTake")
    assert "No document states it" in unstated.detail


def test_walking_up_through_a_leafs_variable_reaches_the_composition() -> None:
    up = walk(_trace(), "services/payments/gateway/client.py#_post", "up")
    assert "spec:Bookshop.PaidOrderIsInvoiced" in _ids(up)
    assert "spec:Gateway.OkMeansTaken" in _ids(up)
    assert _ids(up, "requirement") == {f"requirement:{PAID}", f"requirement:{CHARGED}"}


def test_walking_up_from_a_model_element_reaches_what_is_tied_to_it() -> None:
    up = walk(_trace(), "Billing::IssueInvoice::issue", "up")
    assert "spec:Billing.IssueInvoice_issue" in _ids(up)
    assert f"requirement:{PAID}" in _ids(up)


def test_a_symbol_no_tie_names_walks_to_nothing() -> None:
    assert walk(_trace(), "services/payments/api.py#lone", "up") == Trace((), ())


def test_a_start_that_is_no_node_walks_to_nothing() -> None:
    assert walk(_trace(), "no/such/file.py#nothing", "down") == Trace((), ())


def test_a_start_may_be_a_node_id_or_its_bare_name() -> None:
    assert walk(_trace(), f"requirement:{PAID}", "down") == walk(_trace(), PAID, "down")


def test_a_walk_does_not_follow_a_requirement_with_no_property() -> None:
    walked = walk(_trace(), CHARGED, "down")
    assert "spec:Gateway.OkMeansTaken" in _ids(walked)
    bare = build_trace(SPECS, {**TAGS, GATEWAY: read_tags("", "GatewayFill.tla")}, FACTS, LEVELS)
    assert _ids(walk(bare, CHARGED, "down")) == {f"requirement:{CHARGED}"}


# JSON


def test_a_trace_survives_a_round_trip_through_json() -> None:
    trace = _trace()
    assert trace_from_json(trace_json(trace)) == trace


def test_a_walk_survives_a_round_trip_through_json() -> None:
    walked = walk(_trace(), PAID, "down")
    assert trace_from_json(trace_json(walked)) == walked


def test_the_json_of_a_trace_is_the_same_each_time() -> None:
    assert trace_json(_trace()) == trace_json(_trace())
    assert set(json.loads(trace_json(_trace()))) == {"nodes", "edges"}


@pytest.mark.parametrize(
    "text",
    ["not json", "[]", '{"nodes": 1, "edges": []}', '{"nodes": [{"id": "a"}], "edges": []}'],
)
def test_json_that_is_no_trace_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="trace"):
        trace_from_json(text)


# a part with pieces that performs (rulings R40): its actions are nodes of its own module


def test_an_action_of_a_parts_own_module_crosses_from_that_module() -> None:
    payments = "Payments::Payments"
    own_tags = CHECKOUT_TAGS.replace(
        "@model Checkout Payments::Checkout", f"@model PaymentsOwn {payments}"
    )
    own = _spec(payments, "PaymentsOwn", replace(CHECKOUT_READING, module="PaymentsOwn"))
    composition = _spec(
        payments, "Payments", SpecReading("Payments", ("PaymentsFill",), ("Req",), (), ())
    )
    specs = _inputs(_spec(BILLING, "Billing", BILLING_READING), own, composition)
    tags = {
        BILLING: read_tags(BILLING_TAGS, "BillingFill.tla"),
        payments: read_tags(own_tags, "PaymentsOwnFill.tla"),
    }
    levels = (
        SpecCrossing(
            "Bookshop::Bookshop::invoicing",
            (payments, "ChargeOrder_answer"),
            (BILLING, "IssueInvoice_takeRequest"),
            "file",
        ),
    )

    trace = build_trace(specs, tags, FACTS, levels)

    assert _has(
        trace,
        "spec:PaymentsOwn.ChargeOrder_answer",
        "crosses-file",
        "spec:Billing.IssueInvoice_takeRequest",
    )


# pair-preserving crosses-stated & walk_traceability


def _shared_joining_facts() -> ModelFacts:
    return ModelFacts(
        elements=(
            _el("Sender::Sender", "part def", "sender.py"),
            _el("Receiver::Receiver", "part def", "receiver.py"),
            _el("Shared::Port", "port def"),
            _el("Shared::MsgA", "item def"),
            _el("Shared::MsgB", "item def"),
            _el("Bookshop::Bookshop", "part def"),
            _el("Bookshop::Bookshop::shared", "connection"),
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
                "Bookshop/Doc.sysml",
                "Bookshop::Bookshop",
                ("Sender::Sender", "Receiver::Receiver"),
                "Shared framework bus.",
                ("Sender::Sender::out", "Receiver::Receiver::in"),
            ),
        ),
    )


def _shared_joining_trace() -> Trace:
    facts = _shared_joining_facts()
    sender_tags = read_tags(
        r"""
\* @model Sender Sender::Sender
\* @model ActA_sendA Sender::ActA::sendA
\* @code ActA_sendA services/billing.py issue_invoice "return Invoice(order_id=order_id)"
\* @model ActB_sendB Sender::ActB::sendB
\* @code ActB_sendB services/billing.py issue_invoice "_counter += 1"
""",
        "SenderFill.tla",
    )
    receiver_tags = read_tags(
        r"""
\* @model Receiver Receiver::Receiver
\* @model TakeA_recvA Receiver::TakeA::recvA
\* @code TakeA_recvA services/payments/api.py charge_order "answered = True"
\* @model TakeB_recvB Receiver::TakeB::recvB
\* @code TakeB_recvB services/payments/api.py charge_order "return answered"
""",
        "ReceiverFill.tla",
    )
    specs = _inputs(
        _spec(
            "Sender::Sender",
            "Sender",
            SpecReading(
                "Sender", ("SenderFill",), ("Req",), (), (_op("ActA_sendA"), _op("ActB_sendB"))
            ),
        ),
        _spec(
            "Receiver::Receiver",
            "Receiver",
            SpecReading(
                "Receiver",
                ("ReceiverFill",),
                ("Req",),
                (),
                (_op("TakeA_recvA"), _op("TakeB_recvB")),
            ),
        ),
    )
    levels = (
        SpecCrossing(
            "Bookshop::Bookshop::shared",
            ("Sender::Sender", "ActA_sendA"),
            ("Receiver::Receiver", "TakeA_recvA"),
            "none",
            "Shared framework bus.",
        ),
        SpecCrossing(
            "Bookshop::Bookshop::shared",
            ("Sender::Sender", "ActB_sendB"),
            ("Receiver::Receiver", "TakeB_recvB"),
            "none",
            "Shared framework bus.",
        ),
    )
    return build_trace(
        specs, {"Sender::Sender": sender_tags, "Receiver::Receiver": receiver_tags}, facts, levels
    )


def test_crosses_stated_preserves_pair_identity_across_shared_joining() -> None:
    trace = _shared_joining_trace()
    joining = "model:Bookshop::Bookshop::shared"

    assert trace_from_json(trace_json(trace)) == trace

    down_a = walk_traceability(trace, "spec:Sender.ActA_sendA", "down")
    assert {
        "spec:Sender.ActA_sendA",
        joining,
        "spec:Receiver.TakeA_recvA",
    } <= _ids(down_a)
    assert "spec:Receiver.TakeB_recvB" not in _ids(down_a)
    assert "spec:Sender.ActB_sendB" not in _ids(down_a)

    up_b = walk_traceability(trace, "spec:Receiver.TakeB_recvB", "up")
    assert {
        "spec:Receiver.TakeB_recvB",
        joining,
        "spec:Sender.ActB_sendB",
    } <= _ids(up_b)
    assert "spec:Sender.ActA_sendA" not in _ids(up_b)
    assert "spec:Receiver.TakeA_recvA" not in _ids(up_b)


def test_legacy_crosses_stated_without_pair_is_filtered_via_model_facts() -> None:
    trace = _shared_joining_trace()
    raw = json.loads(trace_json(trace))
    for edge in raw["edges"]:
        edge.pop("pair", None)
    legacy = trace_from_json(json.dumps(raw))
    assert all(e.pair is None for e in legacy.edges)

    facts = _shared_joining_facts()
    down_a = walk_traceability(legacy, "spec:Sender.ActA_sendA", "down", facts=facts)
    assert "spec:Receiver.TakeA_recvA" in _ids(down_a)
    assert "spec:Receiver.TakeB_recvB" not in _ids(down_a)

    up_b = walk_traceability(legacy, "spec:Receiver.TakeB_recvB", "up", facts=facts)
    assert "spec:Sender.ActB_sendB" in _ids(up_b)
    assert "spec:Sender.ActA_sendA" not in _ids(up_b)


def test_walk_traceability_follows_extended_relations_and_does_not_flood_joining() -> None:
    reason = "The framework wires the gateway in; the index sees no call."
    stated = replace(LEVELS[2], stated=reason)
    trace = build_trace(SPECS, TAGS, FACTS, (*LEVELS[:2], stated))
    # Add a generic model tie to the joining plus a free-choice edge
    joining_id = "model:Bookshop::Bookshop::other"
    free_id = "model:Billing::FreeDecision"
    trace = Trace(
        nodes=(
            *trace.nodes,
            TraceNode("spec:Bookshop.other_conn", "spec", "Bookshop.other_conn", "variable"),
            TraceNode(
                free_id, "model", "Billing::FreeDecision", "a free choice to X: guard not read"
            ),
        ),
        edges=(
            *trace.edges,
            TraceEdge("spec:Bookshop.other_conn", "model", joining_id),
            TraceEdge("spec:Billing", "free-choice", free_id),
        ),
    )

    # Down from PAID follows crosses-symbol, crosses-file, crosses-stated, and answers
    down = walk_traceability(trace, PAID, "down")
    assert {
        "spec:Gateway.Post_Ok",
        "spec:Billing.IssueInvoice_takeRequest",
        "relation:issue->emit",
        joining_id,
    } <= _ids(down)
    # Generic model tie to joining does NOT flood across crosses-stated
    conn_down = walk_traceability(trace, "spec:Bookshop.other_conn", "down")
    assert "spec:Checkout.ChargeOrder_answer" not in _ids(conn_down)
    # Up through crosses-stated does NOT flood generic model ties out of joining
    up_checkout = walk_traceability(trace, "spec:Checkout.ChargeOrder_answer", "up")
    assert "spec:Gateway.Post_Ok" in _ids(up_checkout)
    assert "spec:Bookshop.other_conn" not in _ids(up_checkout)

    # Up from boundary relations and free-choice nodes
    assert "spec:Billing.IssueInvoice_issue" in _ids(
        walk_traceability(trace, "relation:issue->emit", "up")
    )
    assert "spec:Billing" in _ids(walk_traceability(trace, "relation:invoice->record", "up"))
    assert "spec:Billing" in _ids(walk_traceability(trace, free_id, "up"))
    # Down from module reaches states-not-specified and free-choice
    billing_down = walk_traceability(trace, "spec:Billing", "down")
    assert {"relation:invoice->record", free_id, "relation:issue->emit"} <= _ids(billing_down)

    # Existing `walk` stays strictly limited to the core 7 relations
    assert "relation:issue->emit" not in _ids(walk(trace, PAID, "down"))
    assert "spec:Billing.IssueInvoice_takeRequest" not in _ids(walk(trace, PAID, "down"))


def test_walk_traceability_both_is_union_of_up_and_down() -> None:
    reason = "The framework wires the gateway in; the index sees no call."
    trace = build_trace(SPECS, TAGS, FACTS, (*LEVELS[:2], replace(LEVELS[2], stated=reason)))
    start = "spec:Billing.IssueInvoice_issue"

    up = walk_traceability(trace, start, "up")
    down = walk_traceability(trace, start, "down")
    both = walk_traceability(trace, start, "both")

    assert _ids(both) == _ids(up) | _ids(down)
    assert f"requirement:{PAID}" in _ids(both)
    assert "relation:issue->emit" in _ids(both)
    assert "spec:Gateway.Post_Ok" in _ids(both)


# walk_calls (call-only bounded frontier BFS)


def test_walk_calls_filters_non_call_edges_gates_confidence_and_terminates_cycles() -> None:
    nodes = (
        GraphNode("a", "fn_a()", "function", "python", "a.py", 1),
        GraphNode("b", "fn_b()", "function", "python", "b.py", 10),
        GraphNode("c", "fn_c()", "function", "python", "c.py", 20),
        GraphNode("d", "fn_d()", "function", "python", "d.py", 30),
        GraphNode("imp", "imp()", "function", "python", "imp.py", 1),
        GraphNode("file_a", "a.py", "file", "python", "a.py", 1),
    )
    relations = (
        GraphRelation(
            "a", "b", "calls", confidence="EXTRACTED", confidence_score=1.0, source_location="L4"
        ),
        GraphRelation(
            "a", "b", "calls", confidence="INFERRED", confidence_score=0.7, source_location="L9"
        ),
        GraphRelation(
            "b", "a", "calls", confidence="EXTRACTED", confidence_score=1.0, source_location="L12"
        ),
        GraphRelation(
            "b",
            "c",
            "indirect_call",
            confidence="AMBIGUOUS",
            confidence_score=0.3,
            source_location="L15",
        ),
        GraphRelation(
            "c", "d", "calls", confidence="EXTRACTED", confidence_score=1.0, source_location="L25"
        ),
        GraphRelation("a", "imp", "imports", confidence="EXTRACTED", confidence_score=1.0),
        GraphRelation("file_a", "a", "contains", confidence="EXTRACTED", confidence_score=1.0),
    )
    loaded = LoadedGraph(VersionLabel("v1"), nodes, relations)

    result = walk_calls(
        loaded,
        ["a"],
        "callees",
        max_depth=4,
        min_confidence="INFERRED",
        max_nodes=50,
        max_edges=100,
        part_owner_fn=lambda n: ("PartA::PartA",) if n.file == "a.py" else (),
    )

    assert [n.id for n in result.nodes] == ["a", "b"]
    assert result.nodes[0].parts == ("PartA::PartA",)
    assert result.nodes[0].depth == 0
    assert result.nodes[1].depth == 1
    assert result.ambiguous_edges_hidden == 1  # b -> c AMBIGUOUS gated inside frontier expansion
    assert not result.depth_capped
    assert not result.truncated
    assert result.omitted_count == 0
    assert {(e.source_id, e.target_id, e.confidence, e.source_location) for e in result.edges} == {
        ("a", "b", "EXTRACTED", "L4"),
        ("a", "b", "INFERRED", "L9"),
        ("b", "a", "EXTRACTED", "L12"),
    }


def test_walk_calls_callers_direction_respects_bounds_and_deterministic_ordering() -> None:
    nodes = (
        GraphNode("target", "target()", "function", "python", "t.py", 1),
        GraphNode("c1", "c1()", "function", "python", "z.py", 5),
        GraphNode("c2", "c2()", "function", "python", "a.py", 2),
        GraphNode("c3", "c3()", "function", "python", "a.py", 10),
        GraphNode("root", "root()", "function", "python", "r.py", 1),
    )
    relations = (
        GraphRelation("c1", "target", "calls", confidence="EXTRACTED", source_location="L5"),
        GraphRelation("c2", "target", "calls", confidence="EXTRACTED", source_location="L2"),
        GraphRelation("c3", "target", "calls", confidence="EXTRACTED", source_location="L10"),
        GraphRelation("root", "c2", "calls", confidence="EXTRACTED", source_location="L1"),
    )
    loaded = LoadedGraph(VersionLabel("v1"), nodes, relations)

    capped_nodes = walk_calls(
        loaded,
        ["target"],
        "callers",
        max_depth=3,
        min_confidence="EXTRACTED",
        max_nodes=3,
        max_edges=50,
    )
    # depth 0: target; depth 1 sorted by (file, line, label, id): c2 (a.py:2), c3 (a.py:10) kept;
    # c1 (z.py:5) at depth 1 and root (r.py:1) at depth 2 are omitted
    assert [(n.id, n.depth) for n in capped_nodes.nodes] == [("target", 0), ("c2", 1), ("c3", 1)]
    assert capped_nodes.truncated is True
    assert capped_nodes.omitted_count == 2

    capped_depth = walk_calls(
        loaded,
        ["target"],
        "callers",
        max_depth=1,
        min_confidence="EXTRACTED",
        max_nodes=50,
        max_edges=50,
    )
    assert [(n.id, n.depth) for n in capped_depth.nodes] == [
        ("target", 0),
        ("c2", 1),
        ("c3", 1),
        ("c1", 1),
    ]
    assert capped_depth.depth_capped is True
    assert capped_depth.truncated is False

    # None confidence is treated at AMBIGUOUS rank: hidden under INFERRED, shown under AMBIGUOUS
    none_loaded = LoadedGraph(
        VersionLabel("v1"),
        (nodes[0], nodes[1]),
        (GraphRelation("c1", "target", "calls", confidence=None),),
    )
    assert (
        walk_calls(
            none_loaded,
            ["target"],
            "callers",
            max_depth=2,
            min_confidence="INFERRED",
            max_nodes=10,
            max_edges=10,
        ).ambiguous_edges_hidden
        == 1
    )
    assert (
        len(
            walk_calls(
                none_loaded,
                ["target"],
                "callers",
                max_depth=2,
                min_confidence="AMBIGUOUS",
                max_nodes=10,
                max_edges=10,
            ).edges
        )
        == 1
    )

    capped_edges = walk_calls(
        loaded,
        ["target"],
        "callers",
        max_depth=3,
        min_confidence="EXTRACTED",
        max_nodes=50,
        max_edges=2,
    )
    assert len(capped_edges.edges) == 2
    assert capped_edges.truncated is True
    assert capped_edges.omitted_count == 2
