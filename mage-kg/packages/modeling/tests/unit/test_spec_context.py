"""The context a specification turn starts from (g4.16), on a hand-built copy of the toy's Gateway,
Payments and Billing: what code reads out of the model and the code graph, and the words of it."""

from dataclasses import replace

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeKind
from mage_core.specs import SpecRun, TraceStep
from mage_core.sysml import (
    ActionAttribute,
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Satisfaction,
    Source,
    Step,
    Succession,
    SuccessionGuard,
)
from mage_modeling.evidence import SPECIFICATION_TITLE, render_specification
from mage_modeling.specs import PartSpec
from mage_modeling.specs.context import (
    Call,
    CallEnd,
    CodeFile,
    SpecContext,
    Symbol,
    spec_context,
)
from mage_modeling.specs.holds import resolve_code_ties
from mage_modeling.specs.tags import CodeTie
from mage_modeling.specs.verdicts import Verdict, verdicts

API = "services/payments/api.py"
REFUNDS = "services/payments/refunds.py"
CLIENT = "services/payments/gateway/client.py"
RETRY = "services/payments/gateway/retry.py"
BILLING_FILE = "services/billing.py"
TEST_PAYMENTS = "tests/test_payments.py"
TEST_BILLING = "tests/test_billing.py"
TESTS = frozenset({TEST_PAYMENTS, TEST_BILLING})

GATEWAY = "Gateway::Gateway"
CHECKOUT = "Payments::Checkout"
BILLING = "Billing::Billing"
SYSTEM = "Bookshop::Bookshop"
HANDLE = "Gateway::HandleCharge"
BOOLEAN = "ScalarValues::Boolean"


def _node(id_: str, label: str, kind: NodeKind, file: str, line: int | None) -> GraphNode:
    return GraphNode(id_, label, kind, "python", file, line)


NODES = (
    _node("api", "api.py", "file", API, None),
    _node("charge_order", "charge_order()", "function", API, 17),
    _node("refunds", "refunds.py", "file", REFUNDS, None),
    _node("refund", "refund()", "function", REFUNDS, 5),
    _node("client", "client.py", "file", CLIENT, None),
    _node("provider", "CardProviderClient", "class", CLIENT, 17),
    _node("init", ".__init__()", "function", CLIENT, 18),
    _node("charge", ".charge()", "function", CLIENT, 26),
    _node("refund_m", ".refund()", "function", CLIENT, 32),
    _node("retry", "retry.py", "file", RETRY, None),
    _node("policy", "RetryPolicy", "class", RETRY, 5),
    _node("run", ".run()", "function", RETRY, 9),
    _node("billing", "billing.py", "file", BILLING_FILE, None),
    _node("issue", "issue_invoice()", "function", BILLING_FILE, 8),
    _node("t_pay", "test_payments.py", "file", TEST_PAYMENTS, None),
    _node("t_refund", "test_refund()", "function", TEST_PAYMENTS, 4),
    _node("t_bill", "test_billing.py", "file", TEST_BILLING, None),
    _node("t_issue", "test_issue()", "function", TEST_BILLING, 1),
    GraphNode("ext", "dataclass", "external", None, None, None),
)


def _r(source: str, target: str, relation: str = "calls") -> GraphRelation:
    return GraphRelation(source, target, relation)


RELATIONS = (
    _r("charge_order", "provider"),  # the first constructor call into the Gateway
    _r("refund", "provider"),  # the second
    _r("charge", "run"),  # inside the Gateway
    _r("charge_order", "issue"),  # between two other parts
    _r("charge_order", "ext"),
    _r("provider", "charge", "method"),
    _r("t_refund", "refund"),
    _r("t_issue", "issue"),
    _r("t_refund", "provider"),  # a test file: no crossing of a boundary
)
GRAPH = CodeGraph(NODES, RELATIONS)


def _element(
    name: str,
    kind: ElementKind,
    document: str,
    realizations: tuple[str, ...] = (),
    sources: tuple[Source, ...] = (),
) -> ModelElement:
    return ModelElement(name, kind, document, None, None, realizations, (), sources)


CARD = "A card is charged through the card provider."
FACTS = ModelFacts(
    elements=(
        _element(SYSTEM, "part def", "Bookshop.sysml"),
        _element(
            GATEWAY,
            "part def",
            "Bookshop/Payments/Gateway.sysml",
            ("services/payments/gateway/**",),
        ),
        _element(CHECKOUT, "part def", "Bookshop/Payments.sysml", ("services/payments/*.py",)),
        _element(BILLING, "part def", "Bookshop/Billing.sysml", (BILLING_FILE,)),
        _element(
            "BookshopRequirements::CardCharged",
            "requirement def",
            "Bookshop/Requirements.sysml",
            sources=(Source("docs/requirements.md", CARD),),
        ),
        _element(
            "BookshopRequirements::EveryOrderInvoiced",
            "requirement def",
            "Bookshop/Requirements.sysml",
            sources=(Source("docs/requirements.md", "Every paid order gets an invoice."),),
        ),
        _element(
            "BookshopRequirements::InvoiceNumbered",
            "requirement def",
            "Bookshop/Requirements.sysml",
            sources=(Source("docs/requirements.md", "An invoice has a number."),),
        ),
        _element(
            "BookshopRequirements::cardCharged",
            "requirement",
            "Bookshop/Requirements.sysml",
        ),
        _element(
            "BookshopRequirements::everyOrderInvoiced",
            "requirement",
            "Bookshop/Requirements.sysml",
        ),
        _element(
            "BookshopRequirements::invoiceNumbered",
            "requirement",
            "Bookshop/Requirements.sysml",
        ),
    ),
    libraries=frozenset(),
    references=(
        ("BookshopRequirements::cardCharged", "BookshopRequirements::CardCharged"),
        ("BookshopRequirements::everyOrderInvoiced", "BookshopRequirements::EveryOrderInvoiced"),
        ("BookshopRequirements::invoiceNumbered", "BookshopRequirements::InvoiceNumbered"),
    ),
    ports=(
        PortTyping(f"{GATEWAY}::charges", "Gateway::ChargePort", False),
        PortTyping(f"{HANDLE}::charges", "Gateway::ChargePort", False),
        PortTyping(f"{CHECKOUT}::gateway", "Gateway::ChargePort", True),
    ),
    directed=(
        DirectedFeature("Gateway::ChargePort", "charge", "in", "item", "Gateway::Charge"),
        DirectedFeature("Gateway::ChargePort", "ok", "out", "attribute", BOOLEAN),
    ),
    performs=(
        Perform(GATEWAY, f"{GATEWAY}::handleCharge", HANDLE, (("charges", f"{GATEWAY}::charges"),)),
    ),
    steps=(
        Step(HANDLE, "takeCharge", "accept", f"{HANDLE}::charges", "Gateway::Charge", "charge"),
        Step(HANDLE, "answer", "send", f"{HANDLE}::charges", None, sends="ok"),
    ),
    successions=(
        Succession(HANDLE, "start", "takeCharge", False),
        Succession(HANDLE, "takeCharge", "answer", False),
        Succession(HANDLE, "answer", "takeCharge", False),
    ),
    attributes=(ActionAttribute(HANDLE, "ok", BOOLEAN),),
    satisfactions=(
        Satisfaction("BookshopRequirements::CardCharged", GATEWAY, GATEWAY, True),
        Satisfaction("BookshopRequirements::InvoiceNumbered", BILLING, BILLING, True),
        Satisfaction("BookshopRequirements::EveryOrderInvoiced", SYSTEM, SYSTEM, True),
    ),
)

REACH = {TEST_PAYMENTS: {CHECKOUT: 4, GATEWAY: 1}, TEST_BILLING: {BILLING: 1}}


def context(
    part: str = GATEWAY,
    *,
    facts: ModelFacts = FACTS,
    graph: CodeGraph = GRAPH,
    verdicts: tuple[Verdict, ...] = (),
) -> SpecContext:
    return spec_context(part, facts, graph, TESTS, REACH, verdicts)


def test_the_context_lists_the_parts_code_files_with_the_graphs_symbols_by_line() -> None:
    assert context().files == (
        CodeFile(
            CLIENT,
            (
                Symbol("CardProviderClient", 17),
                Symbol(".__init__()", 18),
                Symbol(".charge()", 26),
                Symbol(".refund()", 32),
            ),
        ),
        CodeFile(RETRY, (Symbol("RetryPolicy", 5), Symbol(".run()", 9))),
    )


def test_a_test_file_is_no_code_file_of_the_part() -> None:
    wide = replace(FACTS, elements=(_element(GATEWAY, "part def", "G.sysml", ("**/*.py",)),))

    paths = [f.path for f in context(facts=wide).files]

    assert TEST_PAYMENTS not in paths
    assert TEST_BILLING not in paths


def test_the_context_lists_the_calls_inside_the_part() -> None:
    assert context().inside == (
        Call(CallEnd(".charge()", CLIENT), CallEnd(".run()", RETRY), "calls"),
    )


def test_the_context_lists_the_two_constructor_calls_into_the_part() -> None:
    assert context().into == (
        Call(CallEnd("charge_order()", API), CallEnd("CardProviderClient", CLIENT), "calls"),
        Call(CallEnd("refund()", REFUNDS), CallEnd("CardProviderClient", CLIENT), "calls"),
    )


def test_nothing_crosses_the_boundary_a_test_file_or_an_external_alone_touches() -> None:
    assert context().out_of == ()  # charge_order -> dataclass is a call to an external


def test_a_call_from_the_part_to_outside_is_listed_apart() -> None:
    out = replace(GRAPH, relations=(*RELATIONS, _r("charge", "issue")))

    assert context(graph=out).out_of == (
        Call(CallEnd(".charge()", CLIENT), CallEnd("issue_invoice()", BILLING_FILE), "calls"),
    )


def test_an_indirect_call_across_the_boundary_is_one_too() -> None:
    indirect = replace(GRAPH, relations=(_r("charge_order", "provider", "indirect_call"),))

    (call,) = context(graph=indirect).into

    assert call.relation == "indirect_call"


def test_the_context_has_each_performed_action_with_its_steps_successions_and_attributes() -> None:
    (action,) = context().actions

    assert action.definition == HANDLE
    assert action.performed_as == (f"{GATEWAY}::handleCharge",)
    assert [
        (s.generated, s.kind, s.port, s.payload, s.payload_name, s.sends) for s in action.steps
    ] == [
        ("HandleCharge_takeCharge", "accept", "charges", "Gateway::Charge", "charge", None),
        ("HandleCharge_answer", "send", "charges", None, None, "ok"),
    ]
    assert [(s.source, s.target, s.guard) for s in action.successions] == [
        ("start", "takeCharge", None),
        ("takeCharge", "answer", None),
        ("answer", "takeCharge", None),
    ]
    assert action.attributes == (ActionAttribute(HANDLE, "ok", BOOLEAN),)


def test_a_step_with_no_body_is_named_by_the_action_the_generator_writes_for_it() -> None:
    record = Step(HANDLE, "record", "action", None, None)
    with_record = replace(FACTS, steps=(*FACTS.steps, record))

    steps = context(facts=with_record).actions[0].steps

    assert [(s.name, s.generated) for s in steps][-1] == ("record", "HandleCharge_record")


def test_a_succession_keeps_its_guard_as_the_generator_read_it() -> None:
    guard = SuccessionGuard(("takeCharge", "ok"), False, "takeCharge.ok")
    guarded = replace(FACTS, successions=(Succession(HANDLE, "takeCharge", "answer", True, guard),))

    (succession,) = context(facts=guarded).actions[0].successions

    assert succession.guard == guard


def test_the_context_has_the_ports_of_the_part_with_their_elements() -> None:
    (port,) = context().ports

    assert (port.name, port.definition, port.conjugated) == (
        "charges",
        "Gateway::ChargePort",
        False,
    )
    assert [(e.name, e.direction, e.kind, e.type) for e in port.elements] == [
        ("charge", "in", "item", "Gateway::Charge"),
        ("ok", "out", "attribute", BOOLEAN),
    ]


def test_a_conjugated_port_shows_its_elements_as_the_part_takes_and_sends_them() -> None:
    (port,) = context(CHECKOUT).ports

    assert (port.name, port.conjugated) == ("gateway", True)
    assert [(e.name, e.direction) for e in port.elements] == [("charge", "out"), ("ok", "in")]


def test_the_requirements_the_part_or_its_system_satisfies_come_with_their_quotes() -> None:
    assert [(r.name, r.sources) for r in context().requirements] == [
        ("BookshopRequirements::CardCharged", (Source("docs/requirements.md", CARD),)),
        (
            "BookshopRequirements::EveryOrderInvoiced",
            (Source("docs/requirements.md", "Every paid order gets an invoice."),),
        ),
    ]


def test_the_gateway_has_no_test_file_of_its_own() -> None:
    assert context().tests == ()


def test_a_part_lists_its_own_test_files_with_what_each_reaches() -> None:
    (own,) = context(BILLING).tests

    assert (own.path, own.reaches) == (TEST_BILLING, ((BILLING, 1),))


def _verdicts(*runs: SpecRun) -> tuple[Verdict, ...]:
    spec = PartSpec(GATEWAY, "Gateway", (), None, (), runs)
    return verdicts(spec, ["NoDoubleCharge", "AnsweredOnce"], {})


TRACE = (
    TraceStep("Initial predicate", {}),
    TraceStep("HandleCharge_takeCharge", {}),
    TraceStep("HandleCharge_answer", {}),
)
VIOLATED = SpecRun(
    "Gateway", "violated", "NoDoubleCharge", "invariant", TRACE, {}, 9, 7, 3, 0.1, ""
)
HOLDS = SpecRun("Gateway", "holds", None, None, (), {}, 9, 7, 3, 0.1, "")


def test_the_context_carries_the_verdicts_of_its_own_part_only() -> None:
    other = (replace(_verdicts(HOLDS)[0], part="Billing::Billing"),)

    assert context(verdicts=other).verdicts == ()
    assert len(context(verdicts=_verdicts(HOLDS)).verdicts) == 2


# The words.


def test_the_title_names_the_section_the_agent_reads() -> None:
    assert (
        SPECIFICATION_TITLE
        == "What the code and the model say your part's specification must cover:"
    )


# petclinic-4 (2026-11-30): the review asked for a `@not-specified` for calls inside the part three
# times, and the checks refuse each as `statement-unneeded` (ruling R30: no text asks for what a
# check refuses).


def test_the_calls_inside_the_part_are_shown_as_owing_no_statement() -> None:
    text = render_specification(context())

    (head,) = [line for line in text.splitlines() if line.startswith("Calls inside your part")]
    assert "owe" not in head
    assert "refuses a `@not-specified` for one as not needed" in head
    assert "neither cites them nor states them" in head


def test_the_calls_across_the_boundary_say_when_a_statement_is_refused() -> None:
    text = render_specification(context())

    (head,) = [line for line in text.splitlines() if line.startswith("Calls from outside")]
    assert "or a `@not-specified` with a reason" in head
    assert "once an action cites either end, a `@not-specified` for it is refused" in head


def test_the_text_of_the_gateway_lists_what_code_found_in_the_order_of_the_sections() -> None:
    text = render_specification(context(verdicts=_verdicts(VIOLATED)))

    assert text == (
        "Your part is `Gateway::Gateway`.\n"
        "\n"
        "Calls inside your part (both ends in your part's code: your part's `Fill` neither "
        "cites them nor states them, and MAGE refuses a `@not-specified` for one as not needed; "
        "a piece modelled in place answers in its own `Fill` the calls between it and your "
        "other pieces):\n"
        f"- `charge` ({CLIENT}) calls `run` ({RETRY})\n"
        "\n"
        "Calls from outside into your part (each is owed an action of yours that cites one end, "
        "or a `@not-specified` with a reason; once an action cites either end, a "
        "`@not-specified` for it is refused as not needed):\n"
        f"- `charge_order` ({API}) calls `CardProviderClient` ({CLIENT})\n"
        f"- `refund` ({REFUNDS}) calls `CardProviderClient` ({CLIENT})\n"
        "\n"
        "Calls from your part to outside (owed the same way):\n"
        "- none\n"
        "\n"
        "What your part does, as the generated module reads it:\n"
        f"- `{HANDLE}`, performed as `{GATEWAY}::handleCharge`:\n"
        "  - `HandleCharge_takeCharge`: accepts `Gateway::Charge` as `charge` at `charges`\n"
        "  - `HandleCharge_answer`: sends `ok` at `charges`\n"
        "  - order: start, then takeCharge; takeCharge, then answer; answer, then takeCharge\n"
        f"  - attribute `ok : {BOOLEAN}`\n"
        "\n"
        "Your part's ports, as your part sees them (`in` is taken in, `out` is sent):\n"
        "- `charges : Gateway::ChargePort`\n"
        "  - in item `charge : Gateway::Charge`\n"
        f"  - out attribute `ok : {BOOLEAN}`\n"
        "\n"
        "Requirements your part or its system satisfies (name the usage in `@requirement`):\n"
        "- `BookshopRequirements::cardCharged` (definition `BookshopRequirements::CardCharged`) "
        f'(docs/requirements.md): "{CARD}"\n'
        "- `BookshopRequirements::everyOrderInvoiced` "
        "(definition `BookshopRequirements::EveryOrderInvoiced`) (docs/requirements.md): "
        '"Every paid order gets an invoice."\n'
        "\n"
        "Your part's own test files:\n"
        "- none\n"
        "\n"
        "What the checks have said of your part's specification so far:\n"
        "- NoDoubleCharge: violated (base): "
        "Initial predicate, HandleCharge_takeCharge, HandleCharge_answer\n"
        "- AnsweredOnce: unchecked (base)"
    )


def test_a_guard_is_worded_with_what_the_generator_does_with_it() -> None:
    read = SuccessionGuard(("", "ok"), False, "ok")
    free = SuccessionGuard(None, True, "not retryable")
    guarded = replace(
        FACTS,
        successions=(
            Succession(HANDLE, "takeCharge", "answer", True, read),
            Succession(HANDLE, "answer", "takeCharge", True, free),
        ),
    )

    text = render_specification(context(facts=guarded))

    assert "takeCharge, then answer if `ok` (read from the action's own attribute)" in text
    assert "answer, then takeCharge if `not retryable` (a free choice)" in text


def test_a_guard_over_a_field_no_accept_takes_as_a_boolean_is_worded_a_free_choice() -> None:
    """`takeCharge` takes a `Charge`, not a Boolean: the generator reads nothing of the guard,
    though the real tool reads it as a feature of the accepted payload."""
    payload = SuccessionGuard(("takeCharge", "ok"), False, "takeCharge.ok")
    guarded = replace(
        FACTS,
        successions=(
            Succession(HANDLE, "takeCharge", "answer", True, payload),
            Succession(HANDLE, "answer", "takeCharge", False),
        ),
    )

    text = render_specification(context(facts=guarded))

    assert "takeCharge, then answer if `takeCharge.ok` (a free choice)" in text


def test_a_property_that_holds_everywhere_is_said_to_hold() -> None:
    text = render_specification(context(verdicts=_verdicts(HOLDS)))

    assert "- NoDoubleCharge: holds\n- AnsweredOnce: holds" in text


def test_a_part_never_checked_says_so() -> None:
    assert render_specification(context()).endswith(
        "What the checks have said of your part's specification so far:\n"
        "- none yet: nothing of the part has been checked"
    )


def test_a_test_file_of_the_part_is_listed_with_what_it_reaches() -> None:
    text = render_specification(context(BILLING))

    assert (
        f"Your part's own test files:\n- `{TEST_BILLING}`: reaches `{BILLING}` (1 relation)" in text
    )


def test_a_part_whose_patterns_match_no_code_file_is_told_so() -> None:
    nowhere = replace(FACTS, elements=(_element(GATEWAY, "part def", "G.sysml", ("nowhere/**",)),))

    text = render_specification(context(facts=nowhere))

    assert "Its patterns match no code file that has graph nodes" in text


def test_a_part_that_performs_nothing_and_has_no_port_says_so() -> None:
    bare = replace(FACTS, performs=(), ports=(), steps=(), successions=(), attributes=())

    text = render_specification(context(facts=bare))

    assert "What your part does, as the generated module reads it:\n- it performs no action" in text
    assert "(`in` is taken in, `out` is sent):\n- no port" in text


def test_the_same_input_gives_the_same_text_whatever_the_order_of_the_graph() -> None:
    shuffled = CodeGraph(tuple(reversed(NODES)), tuple(reversed(RELATIONS)))

    assert render_specification(context(graph=shuffled)) == render_specification(context())


def test_the_text_holds_no_line_of_the_model_and_no_local_path() -> None:
    text = render_specification(context())

    assert ".sysml" not in text
    assert "/Users/" not in text


def test_the_evidence_renders_the_exact_symbol_tokens_the_code_tie_check_accepts() -> None:
    out = replace(GRAPH, relations=(*RELATIONS, _r("charge", "issue")))
    text = render_specification(context(graph=out))

    assert f"- `charge` ({CLIENT}) calls `run` ({RETRY})\n" in text
    assert f"- `charge_order` ({API}) calls `CardProviderClient` ({CLIENT})\n" in text
    assert f"- `charge` ({CLIENT}) calls `issue_invoice` ({BILLING_FILE})\n" in text
    for raw in (".charge()", ".__init__()", ".run()", "charge_order()", "issue_invoice()"):
        assert raw not in text

    # Copying the rendered token from a call line resolves in the real code-tie checker.
    line = next(ln for ln in text.splitlines() if f"({CLIENT}) calls `run`" in ln)
    token = line.split("`")[1]
    tie = CodeTie(CLIENT, token, "def charge(self):", 1)
    client_text = "\n" * 25 + "def charge(self):\n    pass\n"
    resolved = resolve_code_ties(out, {CLIENT: client_text}, (tie,))
    assert [node.id for node in resolved[tie]] == ["charge"]


def test_requirements_show_their_usage_beside_their_definition_and_source() -> None:
    with_usages = replace(
        FACTS,
        elements=(
            *(e for e in FACTS.elements if e.kind != "requirement"),
            _element(
                "BookshopRequirements::cardMustUseProvider",
                "requirement",
                "Bookshop/Requirements.sysml",
            ),
            _element(
                "BookshopRequirements::everyOrderInvoiced",
                "requirement",
                "Bookshop/Requirements.sysml",
            ),
        ),
        references=(
            ("BookshopRequirements::cardMustUseProvider", "BookshopRequirements::CardCharged"),
            (
                "BookshopRequirements::everyOrderInvoiced",
                "BookshopRequirements::EveryOrderInvoiced",
            ),
        ),
    )

    ctx = context(facts=with_usages)
    assert [(r.name, r.usages) for r in ctx.requirements] == [
        ("BookshopRequirements::CardCharged", ("BookshopRequirements::cardMustUseProvider",)),
        (
            "BookshopRequirements::EveryOrderInvoiced",
            ("BookshopRequirements::everyOrderInvoiced",),
        ),
    ]
    text = render_specification(ctx)
    assert (
        "- `BookshopRequirements::cardMustUseProvider` "
        f'(definition `BookshopRequirements::CardCharged`) (docs/requirements.md): "{CARD}"'
    ) in text
    assert (
        "- `BookshopRequirements::everyOrderInvoiced` "
        "(definition `BookshopRequirements::EveryOrderInvoiced`) (docs/requirements.md): "
        '"Every paid order gets an invoice."'
    ) in text


def test_a_requirement_with_no_usage_in_the_model_says_so_in_the_evidence() -> None:
    without_usages = replace(
        FACTS,
        elements=tuple(e for e in FACTS.elements if e.kind != "requirement"),
        references=(),
    )
    text = render_specification(context(facts=without_usages))

    assert (
        "- `BookshopRequirements::CardCharged` (no requirement usage in the model) "
        f'(docs/requirements.md): "{CARD}"'
    ) in text
