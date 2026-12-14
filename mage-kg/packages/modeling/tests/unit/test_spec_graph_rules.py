"""The graph's own rules over the parts' specifications (g4.12b): the boundary of a leaf part, the
crossings of the joined ports, and the test outcomes, on a hand-built copy of the toy's Payments,
Gateway and Billing."""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeKind
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import (
    Bind,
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
from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.holds import SpecCrossing, crossings, graph_problems
from mage_modeling.specs.tags import CodeTie, SpecTags, TestOutcome

API = "services/payments/api.py"
REFUNDS = "services/payments/refunds.py"
CURRENCY = "services/payments/currency.py"
CLIENT = "services/payments/gateway/client.py"
BILLING = "services/billing.py"
TEST_PAYMENTS = "tests/test_payments.py"
TEST_BILLING = "tests/test_billing.py"

CHECKOUT = "Payments::Checkout"
GATEWAY = "Gateway::Gateway"
BILLING_PART = "Billing::Billing"
PAYMENTS = "Payments::Payments"

CHECKOUT_FILL = "Bookshop/Payments/CheckoutFill.tla"
GATEWAY_FILL = "Bookshop/Payments/Gateway/GatewayFill.tla"
BILLING_FILL = "Bookshop/Billing/BillingFill.tla"
PAYMENTS_FILL = "Bookshop/Payments/PaymentsFill.tla"

TEST_PAYMENTS_PY = """from services.payments.refunds import refund


def test_refund_accepts_a_charge_refund() -> None:
    assert refund("ch_1", 25.0, "EUR") is True


def test_other() -> None:
    assert True
"""

TEXTS = {
    TEST_PAYMENTS: TEST_PAYMENTS_PY,
    TEST_BILLING: "def test_issue() -> None:\n    assert issue_invoice('o', 1.0, 'EUR')\n",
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
    _node("api", "api.py", "file", API, None),
    _node("charge_order", "charge_order()", "function", API, 17, 25),
    _node("refunds", "refunds.py", "file", REFUNDS, None),
    _node("refund", "refund()", "function", REFUNDS, 5, 8),
    _node("convert", "convert()", "function", CURRENCY, 5, 9),
    _node("client", "client.py", "file", CLIENT, None),
    _node("provider", "CardProviderClient", "class", CLIENT, 17, 40),
    _node("init", ".__init__()", "function", CLIENT, 18, 20),
    _node("charge", ".charge()", "function", CLIENT, 26, 31),
    _node("refund_m", ".refund()", "function", CLIENT, 32, 39),
    _node("billing", "billing.py", "file", BILLING, None),
    _node("issue", "issue_invoice()", "function", BILLING, 8, 12),
    _node("t_pay", "test_payments.py", "file", TEST_PAYMENTS, None),
    _node("t_refund", "test_refund_accepts_a_charge_refund()", "function", TEST_PAYMENTS, 4, 5),
    _node("t_other", "test_other()", "function", TEST_PAYMENTS, 8, 9),
    _node("t_bill", "test_billing.py", "file", TEST_BILLING, None),
    _node("t_issue", "test_issue()", "function", TEST_BILLING, 1, 2),
    GraphNode("ext", "dataclass", "external", None, None, None),
)


def _r(source: str, target: str, relation: str = "calls") -> GraphRelation:
    return GraphRelation(source, target, relation)


RELATIONS = (
    _r("charge_order", "provider"),  # the first constructor call into CardProviderClient
    _r("charge_order", "charge"),
    _r("charge_order", "issue"),
    _r("charge_order", "convert"),
    _r("charge_order", "ext"),
    _r("refund", "provider"),  # the second; the graph lacks refund -> .refund()
    _r("refunds", "client", "imports_from"),
    _r("provider", "init", "method"),
    _r("provider", "charge", "method"),
    _r("provider", "refund_m", "method"),
    _r("t_refund", "refund"),
    _r("t_issue", "issue"),
)

GRAPH = CodeGraph(NODES, RELATIONS)


def _el(name: str, kind: ElementKind, *realizations: str) -> ModelElement:
    return ModelElement(name, kind, "Bookshop/Payments.sysml", "Doc.", None, realizations, ())


FACTS = ModelFacts(
    elements=(
        _el(PAYMENTS, "part def", "services/payments/**"),
        _el(f"{PAYMENTS}::checkout", "part"),
        _el(f"{PAYMENTS}::gateway", "part"),
        _el(CHECKOUT, "part def", "services/payments/*.py"),
        _el(GATEWAY, "part def", "services/payments/gateway/**"),
        _el(BILLING_PART, "part def", BILLING),
    ),
    libraries=frozenset(),
    joinings=(
        Joining(
            f"{PAYMENTS}::charging",
            "connection",
            "Bookshop/Payments.sysml",
            PAYMENTS,
            (CHECKOUT, GATEWAY),
            None,
            (f"{CHECKOUT}::gateway", f"{GATEWAY}::charges"),
        ),
        Joining(
            "Bookshop::Bookshop::invoicing",
            "connection",
            "Bookshop.sysml",
            "Bookshop::Bookshop",
            (PAYMENTS, BILLING_PART),
            None,
            (f"{PAYMENTS}::invoices", f"{BILLING_PART}::invoices"),
        ),
    ),
    binds=(
        Bind(
            PAYMENTS, "Bookshop/Payments.sysml", (f"{CHECKOUT}::invoices", f"{PAYMENTS}::invoices")
        ),
    ),
    performs=(
        Perform(
            CHECKOUT,
            f"{CHECKOUT}::chargeOrder",
            "Payments::ChargeOrder",
            (("gateway", f"{CHECKOUT}::gateway"), ("invoices", f"{CHECKOUT}::invoices")),
        ),
        Perform(
            CHECKOUT, f"{CHECKOUT}::refund", "Payments::Refund", (("gateway", "Checkout::gateway"),)
        ),
        Perform(GATEWAY, f"{GATEWAY}::handleCharge", "Gateway::HandleCharge", ()),
        Perform(
            BILLING_PART,
            f"{BILLING_PART}::issueInvoice",
            "Billing::IssueInvoice",
            (("invoices", f"{BILLING_PART}::invoices"),),
        ),
    ),
    steps=(
        Step("Payments::ChargeOrder", "takeOrder", "accept", "paymentRequests", None),
        Step("Payments::ChargeOrder", "askCharge", "send", "gateway", None),
        Step("Payments::ChargeOrder", "takeOutcome", "accept", "gateway", None),
        Step("Payments::ChargeOrder", "askInvoice", "send", "invoices", None),
        Step("Payments::ChargeOrder", "takeInvoice", "accept", "invoices", None),
        Step("Payments::Refund", "askRefund", "send", "gateway", None),
        Step("Payments::Refund", "takeOutcome", "accept", "gateway", None),
        Step("Gateway::HandleCharge", "takeCharge", "accept", "charges", None),
        Step("Gateway::HandleCharge", "answer", "send", "charges", None),
        Step("Billing::IssueInvoice", "takeRequest", "accept", "invoices", None),
        Step("Billing::IssueInvoice", "issue", "send", "invoices", None),
    ),
)


def _code(path: str, symbol: str) -> tuple[CodeTie, ...]:
    return (CodeTie(path, symbol, "a quote", 3),)


REFUND_TEST = TestOutcome(
    "refunded",
    TEST_PAYMENTS,
    "test_refund_accepts_a_charge_refund",
    'assert refund("ch_1", 25.0, "EUR") is True',
    12,
)

TAGS: dict[str, SpecTags] = {
    CHECKOUT: SpecTags(
        code={
            "ChargeOrder_askCharge": _code(API, "charge_order"),
            "ChargeOrder_takeOutcome": _code(API, "charge_order"),
            "ChargeOrder_askInvoice": _code(API, "charge_order"),
            "ChargeOrder_takeInvoice": _code(API, "charge_order"),
            "Refund_askRefund": _code(REFUNDS, "refund"),
            "Refund_takeOutcome": _code(REFUNDS, "refund"),
        },
        tests=(REFUND_TEST,),
    ),
    GATEWAY: SpecTags(
        code={
            "HandleCharge_takeCharge": (
                CodeTie(CLIENT, "charge", "a quote", 3),
                CodeTie(CLIENT, "refund", "a quote", 4),
            ),
            "HandleCharge_answer": _code(CLIENT, "charge"),
        },
        not_specified=(
            ("charge_order", "CardProviderClient", "Building the client does nothing to model."),
            ("refund", "CardProviderClient", "Building the client does nothing to model."),
        ),
    ),
    BILLING_PART: SpecTags(
        code={
            "IssueInvoice_takeRequest": _code(BILLING, "issue_invoice"),
            "IssueInvoice_issue": _code(BILLING, "issue_invoice"),
        },
        tests=(TestOutcome("invoiced", TEST_BILLING, "test_issue", "assert issue_invoice", 9),),
    ),
    PAYMENTS: SpecTags(),
}

TESTS = frozenset({TEST_PAYMENTS, TEST_BILLING})
TEST_REACH: dict[str, Mapping[str, int]] = {
    TEST_PAYMENTS: {CHECKOUT: 1, PAYMENTS: 1},
    TEST_BILLING: {BILLING_PART: 1},
}


def _spec(part: str, module: str, fill: str) -> PartSpec:
    return PartSpec(part, module, (SysmlDocument(fill, ""),), None, (), ())


@dataclass(frozen=True)
class World:
    specs: SpecInputs
    tags: Mapping[str, SpecTags]
    facts: ModelFacts

    def problems(self) -> list[Problem]:
        return graph_problems(self.specs, self.tags, self.facts, TESTS, TEST_REACH)

    def found(self) -> list[tuple[str, str]]:
        return [(p.code, p.where) for p in self.problems()]

    def crossings(self) -> tuple[SpecCrossing, ...]:
        return crossings(self.specs, self.tags, self.facts)

    def with_tags(self, part: str, **changes: object) -> World:
        return replace(self, tags={**self.tags, part: replace(self.tags[part], **changes)})

    def with_graph(self, graph: CodeGraph) -> World:
        return replace(self, specs=replace(self.specs, graph=graph))


def clean() -> World:
    parts = (
        _spec(CHECKOUT, "Checkout", CHECKOUT_FILL),
        _spec(GATEWAY, "Gateway", GATEWAY_FILL),
        _spec(BILLING_PART, "Billing", BILLING_FILL),
        _spec(PAYMENTS, "Payments", PAYMENTS_FILL),
    )
    return World(SpecInputs(parts, GRAPH, TEXTS, {}), TAGS, FACTS)


def test_the_clean_specifications_have_no_problem() -> None:
    assert clean().problems() == []


# The boundary of a leaf part


def test_the_two_constructor_calls_into_the_client_are_unanswered_without_a_statement() -> None:
    world = clean().with_tags(GATEWAY, not_specified=())
    problems = world.problems()
    assert [(p.code, p.where) for p in problems] == [
        ("spec-boundary-unanswered", GATEWAY_FILL),
        ("spec-boundary-unanswered", GATEWAY_FILL),
    ]
    first, second = (p.message for p in problems)
    assert "charge_order" in first
    assert "CardProviderClient" in first
    assert API in first
    assert "refund" in second
    assert "CardProviderClient" in second
    assert REFUNDS in second


def test_a_not_specified_with_an_empty_reason_answers_nothing() -> None:
    world = clean().with_tags(
        GATEWAY,
        not_specified=(
            ("charge_order", "CardProviderClient", "  "),
            ("refund", "CardProviderClient", "Building the client does nothing to model."),
        ),
    )
    problems = world.problems()
    assert [p.code for p in problems] == ["spec-boundary-unanswered"]
    assert "charge_order" in problems[0].message


def test_a_relation_answered_by_an_action_citing_either_end_is_owed_nothing() -> None:
    # charge_order -> .charge() crosses into Gateway; HandleCharge cites .charge()
    world = clean().with_tags(CHECKOUT, code={"Refund_askRefund": _code(REFUNDS, "refund")})
    found = world.found()
    assert ("spec-boundary-unanswered", CHECKOUT_FILL) in found
    messages = [p.message for p in world.problems() if p.code == "spec-boundary-unanswered"]
    assert all("charge_order" in m for m in messages)
    assert len(messages) == 3  # to the client, to .charge() and to issue_invoice()


def test_an_action_of_the_agent_s_own_answers_the_relations_it_cites() -> None:
    # Gateway's agent models building the client as an action of its own, called by AgentNext
    world = clean().with_tags(
        GATEWAY,
        not_specified=(),
        code={**TAGS[GATEWAY].code, "HandleCharge_Build": _code(CLIENT, "CardProviderClient")},
    )
    reading = SpecReading(
        "Gateway",
        ("GatewayFill",),
        (),
        (),
        (
            SpecOperator(
                "AgentNext", 0, 5, frozenset(), frozenset(), frozenset({"HandleCharge_Build"})
            ),
        ),
    )
    parts = tuple(
        replace(p, reading=reading) if p.part == GATEWAY else p for p in world.specs.parts
    )
    assert replace(world, specs=replace(world.specs, parts=parts)).problems() == []


def test_a_part_with_pieces_owes_no_boundary() -> None:
    world = clean()
    payments_only = replace(
        world, specs=replace(world.specs, parts=(_spec(PAYMENTS, "Payments", PAYMENTS_FILL),))
    )
    assert payments_only.problems() == []


# The crossings of the joined ports


def test_every_crossing_is_related_by_symbol_or_by_file() -> None:
    found = {(c.sender, c.receiver, c.level) for c in clean().crossings()}
    assert found == {
        ((CHECKOUT, "ChargeOrder_askCharge"), (GATEWAY, "HandleCharge_takeCharge"), "symbol"),
        ((CHECKOUT, "Refund_askRefund"), (GATEWAY, "HandleCharge_takeCharge"), "file"),
        ((GATEWAY, "HandleCharge_answer"), (CHECKOUT, "ChargeOrder_takeOutcome"), "symbol"),
        ((GATEWAY, "HandleCharge_answer"), (CHECKOUT, "Refund_takeOutcome"), "file"),
        (
            (CHECKOUT, "ChargeOrder_askInvoice"),
            (BILLING_PART, "IssueInvoice_takeRequest"),
            "symbol",
        ),
        ((BILLING_PART, "IssueInvoice_issue"), (CHECKOUT, "ChargeOrder_takeInvoice"), "symbol"),
    }


def test_the_crossings_are_the_same_when_a_step_names_its_port_by_the_qualified_name() -> None:
    """The real tool reads a step's `via` as the action's own parameter, qualified
    (`Payments::ChargeOrder::invoices`); a perform's bindings are keyed by the bare name."""
    world = clean()
    qualified = tuple(replace(step, via=f"{step.action}::{step.via}") for step in world.facts.steps)

    found = replace(world, facts=replace(world.facts, steps=qualified)).crossings()

    assert found == world.crossings()
    assert found


def test_the_refund_s_crossing_is_refused_once_its_two_files_are_unrelated() -> None:
    unrelated = tuple(
        r
        for r in RELATIONS
        if (r.source, r.target)
        not in {
            ("refund", "provider"),
            ("refunds", "client"),
        }
    )
    world = clean().with_graph(CodeGraph(NODES, unrelated))
    crossing = [p for p in world.problems() if p.code == "spec-crossing-unrelated"]
    assert [p.where for p in crossing] == [f"{CHECKOUT_FILL}:3", f"{GATEWAY_FILL}:3"]
    assert "Refund_askRefund" in crossing[0].message
    assert "HandleCharge_takeCharge" in crossing[0].message
    levels = {(c.sender[1], c.receiver[1]): c.level for c in world.crossings()}
    assert levels[("Refund_askRefund", "HandleCharge_takeCharge")] == "none"


def test_a_crossing_with_an_uncited_end_is_left_to_the_ties_of_its_elements() -> None:
    world = clean().with_tags(GATEWAY, code={"HandleCharge_answer": _code(CLIENT, "charge")})
    assert "spec-crossing-unrelated" not in [p.code for p in world.problems()]
    assert all(c.receiver[1] != "HandleCharge_takeCharge" for c in world.crossings())


FRAMEWORK = "The card provider's client is injected by the framework; the index sees no call."


def _as_the_real_tool_reads(world: World) -> World:
    """Each step's `via` qualified by its action, as the real tool gives it."""
    steps = tuple(replace(s, via=f"{s.action}::{s.via}") for s in world.facts.steps)
    return replace(world, facts=replace(world.facts, steps=steps))


def _refund_unrelated(world: World) -> World:
    """Without the graph's two relations between refunds.py and the client."""
    unrelated = tuple(
        r
        for r in RELATIONS
        if (r.source, r.target) not in {("refund", "provider"), ("refunds", "client")}
    )
    return world.with_graph(CodeGraph(NODES, unrelated))


def _charging_not_in_graph(world: World, reason: str) -> World:
    joinings = tuple(
        replace(j, not_in_graph=reason) if j.qualified_name == f"{PAYMENTS}::charging" else j
        for j in world.facts.joinings
    )
    return replace(world, facts=replace(world.facts, joinings=joinings))


def test_a_joining_kept_with_a_not_in_graph_reason_is_not_held_to_a_graph_relation() -> None:
    """Structure kept the connection with `@Mage::NotInGraph` and a reason (a framework wires
    it): the crossings over it are taken on that reason, which they carry for the trace."""
    world = _charging_not_in_graph(_refund_unrelated(_as_the_real_tool_reads(clean())), FRAMEWORK)

    assert "spec-crossing-unrelated" not in [p.code for p in world.problems()]
    stated = {(c.sender[1], c.receiver[1]): (c.level, c.stated) for c in world.crossings()}
    assert stated[("Refund_askRefund", "HandleCharge_takeCharge")] == ("none", FRAMEWORK)
    assert stated[("ChargeOrder_askInvoice", "IssueInvoice_takeRequest")] == ("symbol", None)


CHARGE_PORT = "Gateway::ChargePort"


def _two_requests_in_one_port(world: World) -> World:
    """Gateway's port takes a charge and a refund request in two elements: `askCharge` sends
    the one and `askRefund` the other; Gateway's `takeCharge` takes only the charge."""
    boolean = {"payload": "ScalarValues::Boolean", "payload_name": "ok"}
    carried: dict[tuple[str, str], dict[str, str]] = {
        ("Payments::ChargeOrder", "askCharge"): {"sends": "new Gateway::Charge"},
        ("Payments::ChargeOrder", "takeOutcome"): boolean,
        ("Payments::Refund", "askRefund"): {"sends": "new Gateway::RefundRequest"},
        ("Payments::Refund", "takeOutcome"): boolean,
        ("Gateway::HandleCharge", "takeCharge"): {
            "payload": "Gateway::Charge",
            "payload_name": "charge",
        },
        ("Gateway::HandleCharge", "answer"): {"sends": "ok"},
    }
    steps = tuple(replace(s, **carried.get((s.action, s.name), {})) for s in world.facts.steps)
    facts = replace(
        world.facts,
        steps=steps,
        ports=(
            PortTyping(f"{CHECKOUT}::gateway", CHARGE_PORT, True),
            PortTyping(f"{GATEWAY}::charges", CHARGE_PORT, False),
        ),
        directed=(
            DirectedFeature(CHARGE_PORT, "charge", "in", "item", "Gateway::Charge"),
            DirectedFeature(CHARGE_PORT, "refundRequest", "in", "item", "Gateway::RefundRequest"),
            DirectedFeature(CHARGE_PORT, "ok", "out", "item", "ScalarValues::Boolean"),
        ),
    )
    return replace(world, facts=facts)


def test_a_send_is_compared_only_with_the_accepts_of_the_same_element_of_the_port() -> None:
    """The refund request rides `refundRequest`, which no accept of Gateway's takes: it is not
    held to `takeCharge`'s code. The answer and the refund's `takeOutcome` share `ok` and are
    held as before."""
    world = _refund_unrelated(_two_requests_in_one_port(_as_the_real_tool_reads(clean())))

    pairs = {(c.sender[1], c.receiver[1]) for c in world.crossings()}
    assert ("Refund_askRefund", "HandleCharge_takeCharge") not in pairs
    assert ("ChargeOrder_askCharge", "HandleCharge_takeCharge") in pairs
    assert ("HandleCharge_answer", "Refund_takeOutcome") in pairs
    crossing = [p for p in world.problems() if p.code == "spec-crossing-unrelated"]
    assert [p.where for p in crossing] == [f"{GATEWAY_FILL}:3"]
    assert "Refund_takeOutcome" in crossing[0].message


def test_a_not_in_graph_with_an_empty_reason_holds_the_crossing_to_the_graph() -> None:
    world = _charging_not_in_graph(_refund_unrelated(_as_the_real_tool_reads(clean())), "  ")

    crossing = [p for p in world.problems() if p.code == "spec-crossing-unrelated"]
    assert [p.where for p in crossing] == [f"{CHECKOUT_FILL}:3", f"{GATEWAY_FILL}:3"]
    assert all(c.stated is None for c in world.crossings())


# The test outcomes


def test_a_test_file_of_the_part_with_no_outcome_is_refused() -> None:
    problems = clean().with_tags(CHECKOUT, tests=()).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-test-outcome-missing", CHECKOUT_FILL)]
    assert TEST_PAYMENTS in problems[0].message


def test_a_not_a_test_outcome_with_a_reason_answers_the_test_file() -> None:
    world = clean().with_tags(
        CHECKOUT, tests=(), not_a_test_outcome={TEST_PAYMENTS: "It checks no behavior."}
    )
    assert world.problems() == []


def test_a_not_a_test_outcome_with_an_empty_reason_does_not() -> None:
    world = clean().with_tags(CHECKOUT, tests=(), not_a_test_outcome={TEST_PAYMENTS: " "})
    assert [p.code for p in world.problems()] == ["spec-test-outcome-missing"]


def test_a_test_file_belongs_to_the_part_it_reaches_with_fewer_files() -> None:
    # test_payments reaches Checkout and Payments alike: Checkout, the deeper, owns it
    world = clean().with_tags(PAYMENTS, tests=(REFUND_TEST,))
    assert world.problems() == []


def test_a_test_outcome_s_path_must_be_a_test_file() -> None:
    outcome = replace(REFUND_TEST, path=REFUNDS, symbol="refund", quote="def refund")
    problems = (
        clean()
        .with_tags(CHECKOUT, tests=(outcome,), not_a_test_outcome={TEST_PAYMENTS: "Answered."})
        .problems()
    )
    assert [(p.code, p.where) for p in problems] == [("spec-code-path", f"{CHECKOUT_FILL}:12")]


def test_a_test_outcome_s_symbol_must_be_a_node_of_the_test_file() -> None:
    outcome = replace(REFUND_TEST, symbol="test_nothing")
    problems = clean().with_tags(CHECKOUT, tests=(outcome, REFUND_TEST)).problems()
    assert [(p.code, p.where) for p in problems] == [("spec-code-symbol", f"{CHECKOUT_FILL}:12")]


def test_a_test_outcome_s_quote_must_be_in_the_test_file() -> None:
    outcome = replace(REFUND_TEST, quote="assert refund() is False")
    problems = clean().with_tags(CHECKOUT, tests=(outcome,)).problems()
    assert [p.code for p in problems] == ["spec-code-quote"]
    assert "@test" in problems[0].message


def test_a_test_outcome_s_quote_must_be_inside_its_test() -> None:
    outcome = replace(REFUND_TEST, symbol="test_other")
    problems = clean().with_tags(CHECKOUT, tests=(outcome,)).problems()
    assert [p.code for p in problems] == ["spec-code-outside"]


# Statements no rule needs


def test_a_not_specified_of_a_pair_an_action_cites_is_unneeded() -> None:
    world = clean().with_tags(
        GATEWAY,
        not_specified=(
            *TAGS[GATEWAY].not_specified,
            ("charge_order", "charge", "The charge is modelled."),
        ),
    )
    problems = world.problems()
    assert [(p.code, p.where) for p in problems] == [("statement-unneeded", GATEWAY_FILL)]
    assert "charge_order" in problems[0].message


def test_a_not_specified_of_a_pair_the_graph_does_not_relate_is_unneeded() -> None:
    world = clean().with_tags(
        GATEWAY,
        not_specified=(
            *TAGS[GATEWAY].not_specified,
            ("convert", "CardProviderClient", "Never called."),
        ),
    )
    assert world.found() == [("statement-unneeded", GATEWAY_FILL)]


def test_a_not_a_test_outcome_of_a_file_that_is_no_test_of_the_part_is_unneeded() -> None:
    world = clean().with_tags(CHECKOUT, not_a_test_outcome={TEST_BILLING: "Billing's."})
    problems = world.problems()
    assert [(p.code, p.where) for p in problems] == [("statement-unneeded", CHECKOUT_FILL)]
    assert TEST_BILLING in problems[0].message


# A part with pieces that performs (rulings R40, executable support): its own module is held to the
# graph's rules as a leaf's is, at the code that is its own (its files that no piece's are), and
# its composition keeps the test outcomes

PAYMENTS_OWN_FILL = "Bookshop/Payments/PaymentsOwnFill.tla"
OWN_BINDINGS = (("gateway", f"{PAYMENTS}::cards"), ("invoices", f"{PAYMENTS}::invoices"))


def performing() -> World:
    """Payments performs ChargeOrder and Refund itself, at its own ports; Checkout holds only the
    refunds' file and performs nothing."""
    facts = replace(
        FACTS,
        elements=tuple(
            _el(CHECKOUT, "part def", REFUNDS) if e.qualified_name == CHECKOUT else e
            for e in FACTS.elements
        ),
        joinings=tuple(
            replace(j, ends=(None, GATEWAY), ports=(f"{PAYMENTS}::cards", f"{GATEWAY}::charges"))
            if j.qualified_name == f"{PAYMENTS}::charging"
            else j
            for j in FACTS.joinings
        ),
        binds=(),
        performs=(
            *(p for p in FACTS.performs if p.performer != CHECKOUT),
            Perform(PAYMENTS, f"{PAYMENTS}::chargeOrder", "Payments::ChargeOrder", OWN_BINDINGS),
            Perform(PAYMENTS, f"{PAYMENTS}::refund", "Payments::Refund", OWN_BINDINGS[:1]),
        ),
    )
    tags = {
        GATEWAY: TAGS[GATEWAY],
        BILLING_PART: TAGS[BILLING_PART],
        PAYMENTS: replace(TAGS[CHECKOUT], not_specified=()),
    }
    parts = (
        _spec(GATEWAY, "Gateway", GATEWAY_FILL),
        _spec(BILLING_PART, "Billing", BILLING_FILL),
        _spec(PAYMENTS, "PaymentsOwn", PAYMENTS_OWN_FILL),
        _spec(PAYMENTS, "Payments", PAYMENTS_FILL),
    )
    return World(SpecInputs(parts, GRAPH, TEXTS, {}), tags, facts)


def owned_by_payments(world: World) -> list[Problem]:
    return graph_problems(
        world.specs,
        world.tags,
        world.facts,
        TESTS,
        {TEST_PAYMENTS: {PAYMENTS: 1}, TEST_BILLING: {BILLING_PART: 1}},
    )


def test_a_part_performing_its_own_actions_has_no_problem_when_they_cite_its_code() -> None:
    assert owned_by_payments(performing()) == []


def test_the_parts_own_actions_cross_to_the_piece_and_to_billing() -> None:
    found = {(c.sender, c.receiver, c.level) for c in performing().crossings()}

    assert (
        (PAYMENTS, "ChargeOrder_askCharge"),
        (GATEWAY, "HandleCharge_takeCharge"),
        "symbol",
    ) in found
    assert (
        (PAYMENTS, "ChargeOrder_askInvoice"),
        (BILLING_PART, "IssueInvoice_takeRequest"),
        "symbol",
    ) in found


def test_an_unrelated_crossing_of_the_parts_own_action_lies_in_its_own_fill() -> None:
    unrelated = tuple(
        r
        for r in RELATIONS
        if (r.source, r.target) not in {("refund", "provider"), ("refunds", "client")}
    )
    world = performing().with_graph(CodeGraph(NODES, unrelated))

    crossing = [p.where for p in owned_by_payments(world) if p.code == "spec-crossing-unrelated"]

    assert crossing == [f"{GATEWAY_FILL}:3", f"{PAYMENTS_OWN_FILL}:3"]


def test_the_parts_own_module_answers_the_boundary_of_the_code_no_piece_holds() -> None:
    world = performing().with_tags(
        PAYMENTS,
        code={k: v for k, v in TAGS[CHECKOUT].code.items() if not k.startswith("ChargeOrder_")},
    )

    found = [(p.code, p.where) for p in owned_by_payments(world)]

    assert ("spec-boundary-unanswered", PAYMENTS_OWN_FILL) in found
    assert ("spec-boundary-unanswered", PAYMENTS_FILL) not in found


def test_the_parts_test_outcomes_are_owed_by_its_composition_once() -> None:
    world = performing().with_tags(PAYMENTS, tests=())

    found = [(p.code, p.where) for p in owned_by_payments(world)]

    assert found.count(("spec-test-outcome-missing", PAYMENTS_FILL)) == 1
    assert ("spec-test-outcome-missing", PAYMENTS_OWN_FILL) not in found
