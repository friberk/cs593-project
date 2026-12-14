"""Who performs an action (`mage_modeling.performs`): every port an action takes is bound to a port
of its performer, every action definition is performed, a part with pieces performs none, and no
behavior lies outside the system. The facts are built by hand, as the real OpenSysML tool reads the
toy's model (the fake reads no performs)."""

from dataclasses import replace

from mage_core.sysml import (
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
)
from mage_modeling.performs import perform_problems

ISSUE = "Billing::IssueInvoice"
HANDLE = "Gateway::HandleCharge"
CHARGE = "Payments::ChargeOrder"
REFUND = "Payments::Refund"
BILLING = "Billing::Billing"
GATEWAY = "Gateway::Gateway"
PAYMENTS = "Payments::Payments"
CHECKOUT = "Payments::Checkout"
BOOKSHOP = "Bookshop::Bookshop"
CONTEXT = "BookshopContext::BookshopContext"


def element(name: str, kind: ElementKind, document: str = "Bookshop/Model.sysml") -> ModelElement:
    return ModelElement(name, kind, document, f"{name}.", None, (), ())


def port(owner: str, name: str, definition: str | None = None) -> DirectedFeature:
    return DirectedFeature(owner, name, "in", "port", definition)


def perform(
    performer: str, name: str, action: str | None, *bindings: tuple[str, str | None]
) -> Perform:
    return Perform(performer, f"{performer}::{name}", action, tuple(sorted(bindings)))


ELEMENTS = (
    element("Bookshop", "package"),
    element(BOOKSHOP, "part def"),
    element(f"{BOOKSHOP}::billing", "part"),
    element(f"{BOOKSHOP}::payments", "part"),
    element("BookshopContext", "package"),
    element(CONTEXT, "part def"),
    element(f"{CONTEXT}::bookshop", "part"),
    element("BookshopContext::CardProvider", "part def"),
    element("Billing", "package"),
    element(BILLING, "part def"),
    element(f"{BILLING}::invoices", "port"),
    element(ISSUE, "action def"),
    element("Gateway", "package"),
    element(GATEWAY, "part def"),
    element(f"{GATEWAY}::charges", "port"),
    element(HANDLE, "action def"),
    element("Payments", "package"),
    element(PAYMENTS, "part def"),
    element(f"{PAYMENTS}::checkout", "part"),
    element(f"{PAYMENTS}::gateway", "part"),
    element(f"{PAYMENTS}::paymentRequests", "port"),
    element(CHECKOUT, "part def"),
    element(f"{CHECKOUT}::gateway", "port"),
    element(f"{CHECKOUT}::invoices", "port"),
    element(f"{CHECKOUT}::paymentRequests", "port"),
    element(CHARGE, "action def"),
    element(REFUND, "action def"),
)

REFERENCES = (
    (f"{BOOKSHOP}::billing", BILLING),
    (f"{BOOKSHOP}::payments", PAYMENTS),
    (f"{CONTEXT}::bookshop", BOOKSHOP),
    (f"{PAYMENTS}::checkout", CHECKOUT),
    (f"{PAYMENTS}::gateway", GATEWAY),
)

PARAMETERS = (
    port(ISSUE, "invoices"),
    port(HANDLE, "charges"),
    port(CHARGE, "gateway"),
    port(CHARGE, "invoices"),
    port(CHARGE, "paymentRequests"),
    port(REFUND, "gateway"),
    port(REFUND, "paymentRequests"),
)

PERFORMS = (
    perform(BILLING, "issueInvoice", ISSUE, ("invoices", f"{BILLING}::invoices")),
    perform(GATEWAY, "handleCharge", HANDLE, ("charges", f"{GATEWAY}::charges")),
    perform(
        CHECKOUT,
        "chargeOrder",
        CHARGE,
        ("gateway", f"{CHECKOUT}::gateway"),
        ("invoices", f"{CHECKOUT}::invoices"),
        ("paymentRequests", f"{CHECKOUT}::paymentRequests"),
    ),
    perform(
        CHECKOUT,
        "refund",
        REFUND,
        ("gateway", f"{CHECKOUT}::gateway"),
        ("paymentRequests", f"{CHECKOUT}::paymentRequests"),
    ),
)

THE_TOY = ModelFacts(
    elements=ELEMENTS,
    libraries=frozenset({"ScalarValues"}),
    references=REFERENCES,
    directed=PARAMETERS,
    performs=PERFORMS,
)


def toy_with(
    *,
    performs: tuple[Perform, ...] = (),
    without: tuple[str, ...] = (),
    elements: tuple[ModelElement, ...] = (),
    parameters: tuple[DirectedFeature, ...] = (),
) -> ModelFacts:
    """The toy's facts with `performs` put in (each in place of the toy's of its name), the
    performs named in `without` taken out, and `elements` and `parameters` added."""
    gone = {p.name for p in performs} | {f"{CHECKOUT}::{name}" for name in without}
    left = tuple(p for p in THE_TOY.performs if p.name not in gone)
    return replace(
        THE_TOY,
        performs=left + performs,
        elements=THE_TOY.elements + elements,
        directed=THE_TOY.directed + parameters,
    )


def found(facts: ModelFacts) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in perform_problems(facts)]


def test_the_toys_four_performs_pass() -> None:
    assert found(THE_TOY) == []


def test_a_binding_to_a_sibling_ports_port_is_misbound() -> None:
    facts = toy_with(
        performs=(
            perform(
                CHECKOUT,
                "refund",
                REFUND,
                ("gateway", f"{GATEWAY}::charges"),
                ("paymentRequests", f"{CHECKOUT}::paymentRequests"),
            ),
        )
    )

    assert found(facts) == [("perform-misbound", f"{CHECKOUT}::refund")]


def test_a_binding_to_a_port_of_the_part_above_is_misbound() -> None:
    facts = toy_with(
        performs=(
            perform(
                CHECKOUT,
                "refund",
                REFUND,
                ("gateway", f"{CHECKOUT}::gateway"),
                ("paymentRequests", f"{PAYMENTS}::paymentRequests"),
            ),
        )
    )

    assert found(facts) == [("perform-misbound", f"{CHECKOUT}::refund")]


def test_a_binding_whose_value_names_nothing_is_misbound() -> None:
    facts = toy_with(
        performs=(
            perform(
                CHECKOUT,
                "refund",
                REFUND,
                ("gateway", None),
                ("paymentRequests", f"{CHECKOUT}::paymentRequests"),
            ),
        )
    )

    assert found(facts) == [("perform-misbound", f"{CHECKOUT}::refund")]


def test_a_port_parameter_with_no_binding_is_misbound() -> None:
    facts = toy_with(
        performs=(
            perform(
                CHECKOUT, "refund", REFUND, ("paymentRequests", f"{CHECKOUT}::paymentRequests")
            ),
        )
    )

    problems = perform_problems(facts)

    assert [(p.code, p.where) for p in problems] == [("perform-misbound", f"{CHECKOUT}::refund")]
    assert "gateway" in problems[0].message


def test_a_binding_to_a_feature_that_is_not_a_port_is_misbound() -> None:
    gateway = f"{CHECKOUT}::gateway"
    elements = tuple(
        replace(e, kind="attribute") if e.qualified_name == gateway else e for e in THE_TOY.elements
    )

    assert found(replace(THE_TOY, elements=elements)) == [
        ("perform-misbound", f"{CHECKOUT}::chargeOrder"),
        ("perform-misbound", f"{CHECKOUT}::refund"),
    ]


def test_a_perform_of_an_untyped_action_is_not_judged_for_bindings() -> None:
    facts = toy_with(
        performs=(perform(CHECKOUT, "refund", None, ("gateway", None)),),
    )

    assert [c for c, _ in found(facts) if c == "perform-misbound"] == []


def test_an_action_definition_no_perform_is_typed_by_is_unperformed() -> None:
    facts = toy_with(without=("refund",))

    assert found(facts) == [("action-unperformed", REFUND)]


def test_an_action_definition_performed_once_is_performed() -> None:
    facts = toy_with(without=("chargeOrder",))

    assert found(facts) == [("action-unperformed", CHARGE)]


def test_payments_performing_refund_while_it_has_pieces_is_no_problem() -> None:
    # rulings R40: the perform lies where the code receives the request, pieces or not
    facts = toy_with(
        without=("refund",),
        performs=(
            perform(
                PAYMENTS,
                "refund",
                REFUND,
                ("gateway", f"{PAYMENTS}::cards"),
                ("paymentRequests", f"{PAYMENTS}::paymentRequests"),
            ),
        ),
        elements=(element(f"{PAYMENTS}::cards", "port"),),
    )

    assert found(facts) == []


def test_a_part_whose_usage_is_typed_by_a_library_definition_has_no_pieces() -> None:
    facts = toy_with(
        elements=(element(f"{CHECKOUT}::clock", "part"),),
    )

    assert found(facts) == []


def test_an_action_definition_in_the_context_is_behavior_outside() -> None:
    facts = toy_with(elements=(element("BookshopContext::Wait", "action def"),))

    assert found(facts) == [("behavior-outside", "BookshopContext::Wait")]


def test_a_perform_in_a_context_part_definition_is_behavior_outside() -> None:
    facts = toy_with(
        performs=(perform("BookshopContext::CardProvider", "handle", HANDLE),),
    )

    assert ("behavior-outside", "BookshopContext::CardProvider::handle") in found(facts)


def test_an_action_definition_in_the_context_is_not_also_unperformed() -> None:
    facts = toy_with(elements=(element("BookshopContext::Wait", "action def"),))

    assert [c for c, _ in found(facts) if c == "action-unperformed"] == []


# --- a perform names an action definition, and binds each port to one typed as the action takes it
# (rulings R39, point 1: the specification's generator reads the port's elements from the part's
# port, and the step rules from the action's port parameter)

INVOICE_PORT = "Billing::InvoicePort"


def billing_with(parameter: DirectedFeature, typing: PortTyping) -> ModelFacts:
    """The toy's facts with Billing's `invoices` port typed as `typing` says and the action's
    port parameter as `parameter`."""
    parameters = tuple(p for p in THE_TOY.directed if (p.owner, p.name) != (ISSUE, "invoices"))
    return replace(THE_TOY, directed=(*parameters, parameter), ports=(typing,))


def test_a_perform_of_no_action_definition_is_untyped() -> None:
    facts = toy_with(performs=(perform(CHECKOUT, "refund", None, ("gateway", None)),))

    problems = [p for p in perform_problems(facts) if p.code == "perform-untyped"]

    assert [(p.code, p.where) for p in problems] == [("perform-untyped", f"{CHECKOUT}::refund")]
    assert "perform action refund : <ActionDefinition>" in problems[0].message


def test_a_binding_to_a_port_typed_as_the_action_takes_it_passes() -> None:
    facts = billing_with(
        DirectedFeature(ISSUE, "invoices", "in", "port", INVOICE_PORT),
        PortTyping(f"{BILLING}::invoices", INVOICE_PORT, False),
    )

    assert found(facts) == []


def test_a_binding_to_the_conjugate_of_the_port_the_action_takes_is_misbound() -> None:
    facts = billing_with(
        DirectedFeature(ISSUE, "invoices", "in", "port", INVOICE_PORT),
        PortTyping(f"{BILLING}::invoices", INVOICE_PORT, True),
    )

    problems = perform_problems(facts)

    assert [(p.code, p.where) for p in problems] == [
        ("perform-misbound", f"{BILLING}::issueInvoice")
    ]
    assert "`~Billing::InvoicePort`" in problems[0].message
    assert "takes it as `Billing::InvoicePort`" in problems[0].message


def test_a_binding_to_a_port_of_another_definition_is_misbound() -> None:
    facts = billing_with(
        DirectedFeature(ISSUE, "invoices", "in", "port", INVOICE_PORT),
        PortTyping(f"{BILLING}::invoices", "Billing::OtherPort", False),
    )

    assert found(facts) == [("perform-misbound", f"{BILLING}::issueInvoice")]


def test_a_binding_whose_types_the_facts_do_not_give_is_not_judged_for_them() -> None:
    facts = billing_with(
        DirectedFeature(ISSUE, "invoices", "in", "port", None),
        PortTyping(f"{BILLING}::invoices", INVOICE_PORT, True),
    )

    assert found(facts) == []


# --- what an earlier pass published is not this turn's (rulings R30, R34)

CONJUGATE_BOUND = (
    DirectedFeature(ISSUE, "invoices", "in", "port", INVOICE_PORT),
    PortTyping(f"{BILLING}::invoices", INVOICE_PORT, True),
)


def found_after(facts: ModelFacts, *, published: ModelFacts) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in perform_problems(facts, published=published)]


def test_an_untyped_perform_published_as_it_is_is_not_judged() -> None:
    facts = toy_with(performs=(perform(CHECKOUT, "refund", None, ("gateway", None)),))

    assert "perform-untyped" not in [c for c, _ in found_after(facts, published=facts)]


def test_an_untyped_perform_the_turn_wrote_is_judged() -> None:
    facts = toy_with(performs=(perform(CHECKOUT, "refund", None, ("gateway", None)),))

    assert ("perform-untyped", f"{CHECKOUT}::refund") in found_after(facts, published=THE_TOY)


def test_a_binding_of_another_type_published_as_it_is_is_not_judged() -> None:
    facts = billing_with(*CONJUGATE_BOUND)

    assert found_after(facts, published=facts) == []


def test_a_binding_of_another_type_the_turn_wrote_is_judged() -> None:
    facts = billing_with(*CONJUGATE_BOUND)
    published = replace(facts, performs=tuple(p for p in facts.performs if p.performer != BILLING))

    assert found_after(facts, published=published) == [
        ("perform-misbound", f"{BILLING}::issueInvoice")
    ]


def test_an_unbound_port_of_a_published_perform_is_still_misbound() -> None:
    # only the rule R39 widened leaves what was published alone; the binding rules before it hold
    facts = toy_with(
        performs=(
            perform(
                CHECKOUT, "refund", REFUND, ("paymentRequests", f"{CHECKOUT}::paymentRequests")
            ),
        )
    )

    assert found_after(facts, published=facts) == [("perform-misbound", f"{CHECKOUT}::refund")]
