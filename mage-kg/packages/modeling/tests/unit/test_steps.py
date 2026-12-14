"""The form of an action's steps (`mage_modeling.steps`): named steps, accepts and sends through
the action's port parameters, an accept of one item the port has, the first step on a port, the
way back to the first step, and a guarded way out of each decision. The facts are built by hand,
as the real OpenSysML tool reads the toy's model."""

from dataclasses import replace

from mage_core.sysml import (
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    SentField,
    Step,
    Succession,
)
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.problems import render
from mage_modeling.steps import step_problems

ISSUE = "Billing::IssueInvoice"
HANDLE = "Gateway::HandleCharge"
CHARGE = "Payments::ChargeOrder"
REFUND = "Payments::Refund"
INVOICE_PORT = "Billing::InvoicePort"
CHARGE_PORT = "Gateway::ChargePort"
REQUESTS_PORT = "Payments::PaymentRequestsPort"


def element(name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(name, kind, document, f"{name}.", None, (), ())


def port(
    owner: str, name: str, definition: str | None, conjugated: bool = False
) -> DirectedFeature:
    return DirectedFeature(owner, name, "in", "port", definition, conjugated)


def accept(action: str, name: str, via: str | None, payload: str | None) -> Step:
    return Step(action, name, "accept", None if via is None else f"{action}::{via}", payload)


def send(
    action: str,
    name: str,
    via: str | None,
    sends: str | None = None,
    sent_fields: tuple[SentField, ...] = (),
) -> Step:
    return Step(
        action,
        name,
        "send",
        None if via is None else f"{action}::{via}",
        None,
        None,
        sends,
        sent_fields,
    )


def first(action: str, source: str, target: str, guarded: bool = False) -> Succession:
    return Succession(action, source, target, guarded)


ELEMENTS = (
    element(INVOICE_PORT, "port def", "Bookshop/Billing.sysml"),
    element(ISSUE, "action def", "Bookshop/Billing.sysml"),
    element(REQUESTS_PORT, "port def", "Bookshop/Payments.sysml"),
    element(CHARGE, "action def", "Bookshop/Payments.sysml"),
    element(REFUND, "action def", "Bookshop/Payments.sysml"),
    element(CHARGE_PORT, "port def", "Bookshop/Payments/Gateway.sysml"),
    element(HANDLE, "action def", "Bookshop/Payments/Gateway.sysml"),
)

PORT_FEATURES = (
    DirectedFeature(INVOICE_PORT, "amount", "in", "attribute", "ScalarValues::Real"),
    DirectedFeature(INVOICE_PORT, "invoice", "out", "item", "Billing::Invoice"),
    DirectedFeature(CHARGE_PORT, "charge", "in", "item", "Gateway::Charge"),
    DirectedFeature(CHARGE_PORT, "ok", "out", "attribute", "ScalarValues::Boolean"),
    DirectedFeature(REQUESTS_PORT, "done", "out", "attribute", "ScalarValues::Boolean"),
    DirectedFeature(REQUESTS_PORT, "order", "in", "item", "Payments::OrderToPay"),
    DirectedFeature(REQUESTS_PORT, "refundRequest", "in", "item", "Payments::RefundRequest"),
)

PARAMETERS = (
    port(ISSUE, "invoices", INVOICE_PORT),
    port(HANDLE, "charges", CHARGE_PORT),
    port(CHARGE, "gateway", CHARGE_PORT, conjugated=True),
    port(CHARGE, "invoices", INVOICE_PORT, conjugated=True),
    port(CHARGE, "paymentRequests", REQUESTS_PORT),
    port(REFUND, "gateway", CHARGE_PORT, conjugated=True),
    port(REFUND, "paymentRequests", REQUESTS_PORT),
)

STEPS = (
    send(ISSUE, "issue", "invoices"),
    accept(ISSUE, "takeRequest", "invoices", "ScalarValues::Real"),
    send(HANDLE, "answer", "charges"),
    accept(HANDLE, "takeCharge", "charges", "Gateway::Charge"),
    send(CHARGE, "answer", "paymentRequests"),
    send(CHARGE, "askCharge", "gateway"),
    send(CHARGE, "askInvoice", "invoices"),
    Step(CHARGE, "charged", "decide", None, None),
    accept(CHARGE, "takeInvoice", "invoices", "Billing::Invoice"),
    accept(CHARGE, "takeOrder", "paymentRequests", "Payments::OrderToPay"),
    accept(CHARGE, "takeOutcome", "gateway", "ScalarValues::Boolean"),
    send(REFUND, "answer", "paymentRequests"),
    send(REFUND, "askRefund", "gateway"),
    accept(REFUND, "takeOutcome", "gateway", "ScalarValues::Boolean"),
    accept(REFUND, "takeRequest", "paymentRequests", "Payments::RefundRequest"),
)

SUCCESSIONS = (
    first(ISSUE, "issue", "takeRequest"),
    first(ISSUE, "start", "takeRequest"),
    first(ISSUE, "takeRequest", "issue"),
    first(HANDLE, "answer", "takeCharge"),
    first(HANDLE, "start", "takeCharge"),
    first(HANDLE, "takeCharge", "answer"),
    first(CHARGE, "answer", "takeOrder"),
    first(CHARGE, "askCharge", "takeOutcome"),
    first(CHARGE, "askInvoice", "takeInvoice"),
    first(CHARGE, "charged", "answer", guarded=True),
    first(CHARGE, "charged", "askInvoice", guarded=True),
    first(CHARGE, "start", "takeOrder"),
    first(CHARGE, "takeInvoice", "answer"),
    first(CHARGE, "takeOrder", "askCharge"),
    first(CHARGE, "takeOutcome", "charged"),
    first(REFUND, "answer", "takeRequest"),
    first(REFUND, "askRefund", "takeOutcome"),
    first(REFUND, "start", "takeRequest"),
    first(REFUND, "takeOutcome", "answer"),
    first(REFUND, "takeRequest", "askRefund"),
)

THE_TOY = ModelFacts(
    elements=ELEMENTS,
    libraries=frozenset({"ScalarValues"}),
    directed=PORT_FEATURES + PARAMETERS,
    steps=STEPS,
    successions=SUCCESSIONS,
)


def toy_with(
    *,
    steps: tuple[Step, ...] = (),
    successions: tuple[Succession, ...] = (),
    without_successions: tuple[tuple[str, str, str], ...] = (),
    parameters: tuple[DirectedFeature, ...] = (),
) -> ModelFacts:
    """The toy's facts with `steps` put in (each in place of the toy's step of its action and
    name, if any), `successions` put in (each in place of the one with its action, source and
    target), `without_successions` taken out, and `parameters` added."""
    gone = {(s.action, s.name) for s in steps}
    left = tuple(s for s in THE_TOY.steps if (s.action, s.name) not in gone)
    cut = set(without_successions) | {(s.action, s.source, s.target) for s in successions}
    kept = tuple(s for s in THE_TOY.successions if (s.action, s.source, s.target) not in cut)
    return replace(
        THE_TOY,
        steps=left + steps,
        successions=kept + successions,
        directed=THE_TOY.directed + parameters,
    )


def codes(facts: ModelFacts) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in step_problems(facts)]


def test_the_toys_four_actions_pass() -> None:
    assert step_problems(THE_TOY) == []


def test_facts_with_no_steps_pass() -> None:
    assert step_problems(ModelFacts(elements=ELEMENTS, libraries=frozenset())) == []


# --- step-unnamed ---------------------------------------------------------------------------------


def test_a_step_with_a_positional_name_is_unnamed() -> None:
    facts = toy_with(steps=(Step(CHARGE, "@12", "action", None, None),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("step-unnamed", CHARGE)]
    assert "@12" in found[0].message
    assert "name" in found[0].message


# --- step-not-through-port ------------------------------------------------------------------------


def test_an_accept_via_an_attribute_of_the_action_is_not_through_a_port() -> None:
    facts = toy_with(
        steps=(accept(CHARGE, "takeOrder", "amount", "Payments::OrderToPay"),),
        parameters=(DirectedFeature(CHARGE, "amount", "in", "attribute", "ScalarValues::Real"),),
    )

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("step-not-through-port", f"{CHARGE}::takeOrder")]
    assert f"{CHARGE}::amount" in found[0].message
    assert "paymentRequests" in found[0].message


def test_an_accept_with_no_via_is_not_through_a_port() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOrder", None, "Payments::OrderToPay"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("step-not-through-port", f"{CHARGE}::takeOrder")]
    assert "no `via`" in found[0].message


def test_a_send_with_no_via_is_not_through_a_port() -> None:
    facts = toy_with(steps=(send(CHARGE, "askInvoice", None),))

    assert codes(facts) == [("step-not-through-port", f"{CHARGE}::askInvoice")]


def test_a_send_via_a_parameter_passes() -> None:
    facts = toy_with(steps=(send(CHARGE, "askInvoice", "invoices"),))

    assert codes(facts) == []


# --- accept-not-an-item ---------------------------------------------------------------------------


def test_an_accept_of_another_item_of_the_port_passes() -> None:
    facts = toy_with(
        steps=(accept(CHARGE, "takeOrder", "paymentRequests", "Payments::RefundRequest"),)
    )

    assert codes(facts) == []


def test_an_accept_of_a_type_the_port_has_no_feature_of_is_not_an_item() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOrder", "paymentRequests", "ScalarValues::Real"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("accept-not-an-item", f"{CHARGE}::takeOrder")]
    assert "ScalarValues::Real" in found[0].message
    assert "Payments::OrderToPay" in found[0].message


def test_an_accept_of_an_out_feature_on_a_port_that_is_not_conjugated_is_not_an_item() -> None:
    # `done` is an `out` attribute of the requests port: Checkout hands it out, it does not take it
    facts = toy_with(
        steps=(accept(CHARGE, "takeOrder", "paymentRequests", "ScalarValues::Boolean"),)
    )

    assert codes(facts) == [("accept-not-an-item", f"{CHARGE}::takeOrder")]


def test_an_accept_of_an_out_attribute_on_the_conjugated_gateway_passes() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOutcome", "gateway", "ScalarValues::Boolean"),))

    assert codes(facts) == []


def test_an_accept_of_an_in_item_on_the_conjugated_gateway_is_not_an_item() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOutcome", "gateway", "Gateway::Charge"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("accept-not-an-item", f"{CHARGE}::takeOutcome")]
    assert "conjugated" in found[0].message


def test_an_untyped_accept_is_not_an_item() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOrder", "paymentRequests", None),))

    assert codes(facts) == [("accept-not-an-item", f"{CHARGE}::takeOrder")]


def test_an_inout_item_is_accepted_on_a_port_either_way() -> None:
    both = "Shop::BothPort"
    facts = ModelFacts(
        elements=(element(both, "port def", "Shop.sysml"),),
        libraries=frozenset(),
        directed=(
            DirectedFeature(both, "note", "inout", "item", "Shop::Note"),
            port("Shop::Plain", "notes", both),
            port("Shop::Turned", "notes", both, conjugated=True),
        ),
        steps=(
            accept("Shop::Plain", "take", "notes", "Shop::Note"),
            accept("Shop::Turned", "take", "notes", "Shop::Note"),
        ),
        successions=(
            first("Shop::Plain", "start", "take"),
            first("Shop::Plain", "take", "take"),
            first("Shop::Turned", "start", "take"),
            first("Shop::Turned", "take", "take"),
        ),
    )

    assert codes(facts) == []


def test_a_second_accept_of_one_item_of_a_port_in_one_action_passes() -> None:
    # rulings R30: the specification's environment gives a request as many messages of an item as
    # its accepts along one run, so the form is followed and no rule refuses it
    again = accept(CHARGE, "takeOrderAgain", "paymentRequests", "Payments::OrderToPay")
    facts = toy_with(
        steps=(again,),
        successions=(
            first(CHARGE, "takeInvoice", "takeOrderAgain"),
            first(CHARGE, "takeOrderAgain", "answer"),
        ),
    )

    assert codes(facts) == []


def test_accepts_of_two_items_of_a_port_pass() -> None:
    refund = accept(CHARGE, "takeRefund", "paymentRequests", "Payments::RefundRequest")
    facts = toy_with(
        steps=(refund,),
        successions=(
            first(CHARGE, "takeInvoice", "takeRefund"),
            first(CHARGE, "takeRefund", "answer"),
        ),
    )

    assert codes(facts) == []


def test_an_accept_on_a_port_typed_by_a_librarys_port_definition_is_not_judged() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOrder", "paymentRequests", "ScalarValues::Real"),))
    library_typed = replace(
        facts,
        directed=tuple(
            replace(d, type="Library::RequestsPort")
            if (d.owner, d.name) == (CHARGE, "paymentRequests")
            else d
            for d in facts.directed
        ),
    )

    assert codes(library_typed) == []


# --- step-order -----------------------------------------------------------------------------------


def test_a_send_before_the_accept_on_the_offered_requests_port_is_out_of_order() -> None:
    # Refund: the answer goes out first, then the request is taken, and the loop comes back to
    # the answer
    facts = toy_with(
        successions=(first(REFUND, "start", "answer"),),
        without_successions=((REFUND, "start", "takeRequest"),),
    )

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("step-order", f"{REFUND}::answer")]
    assert "paymentRequests" in found[0].message
    assert "an accept" in found[0].message


def test_an_accept_before_the_send_on_the_conjugated_gateway_is_out_of_order() -> None:
    # Refund: the outcome is taken before the refund is asked for
    facts = toy_with(
        successions=(
            first(REFUND, "takeRequest", "takeOutcome"),
            first(REFUND, "takeOutcome", "askRefund"),
            first(REFUND, "askRefund", "answer"),
        ),
        without_successions=(
            (REFUND, "takeRequest", "askRefund"),
            (REFUND, "askRefund", "takeOutcome"),
            (REFUND, "takeOutcome", "answer"),
        ),
    )

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("step-order", f"{REFUND}::takeOutcome")]
    assert "gateway" in found[0].message
    assert "a send" in found[0].message


def test_steps_at_the_same_distance_from_start_are_taken_by_name() -> None:
    # `askRefund` and `takeOutcome` both follow `takeRequest`: the first by name is `askRefund`
    facts = toy_with(
        successions=(first(REFUND, "takeRequest", "takeOutcome"),),
        without_successions=((REFUND, "askRefund", "takeOutcome"),),
    )

    assert codes(facts) == []


def test_a_parameter_used_only_by_accepts_is_not_judged_by_order() -> None:
    # IssueInvoice with its answer taken out: `invoices` has an accept only
    facts = toy_with(
        steps=(Step(ISSUE, "issue", "action", None, None),),
    )

    assert codes(facts) == []


def test_a_step_start_does_not_reach_is_not_the_first() -> None:
    # an unreached send on the requests port is not taken as its first step
    facts = toy_with(steps=(send(CHARGE, "aside", "paymentRequests"),))

    assert codes(facts) == []


# --- action-no-return -----------------------------------------------------------------------------


def test_an_action_with_no_way_back_to_its_first_step_does_not_return() -> None:
    facts = toy_with(without_successions=((CHARGE, "answer", "takeOrder"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("action-no-return", CHARGE)]
    assert "takeOrder" in found[0].message


def test_an_action_whose_answer_leads_back_to_its_first_step_returns() -> None:
    facts = toy_with(
        without_successions=((CHARGE, "answer", "takeOrder"),),
        successions=(first(CHARGE, "answer", "takeOrder"),),
    )

    assert codes(facts) == []


def test_an_action_that_accepts_with_no_first_step_does_not_return() -> None:
    facts = toy_with(without_successions=((CHARGE, "start", "takeOrder"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("action-no-return", CHARGE)]
    assert "first start then" in found[0].message


def test_an_action_with_no_accept_is_not_judged_by_return() -> None:
    sender = "Shop::Tell"
    facts = ModelFacts(
        elements=(),
        libraries=frozenset(),
        directed=(port(sender, "orders", None),),
        steps=(send(sender, "tell", "orders"),),
        successions=(first(sender, "start", "tell"), first(sender, "tell", "done")),
    )

    assert codes(facts) == []


# --- decision-unguarded ---------------------------------------------------------------------------


def test_a_decision_with_one_way_out_is_unguarded() -> None:
    facts = toy_with(without_successions=((CHARGE, "charged", "answer"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("decision-unguarded", f"{CHARGE}::charged")]
    assert "one way" in found[0].message


def test_a_decision_with_an_unguarded_way_out_is_unguarded() -> None:
    facts = toy_with(successions=(first(CHARGE, "charged", "answer", guarded=False),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("decision-unguarded", f"{CHARGE}::charged")]
    assert "answer" in found[0].message


def test_a_decision_with_two_guarded_ways_passes() -> None:
    assert codes(THE_TOY) == []
    assert [s for s in THE_TOY.successions if s.source == "charged"] == [
        first(CHARGE, "charged", "answer", guarded=True),
        first(CHARGE, "charged", "askInvoice", guarded=True),
    ]


def test_a_merge_is_not_a_decision() -> None:
    facts = toy_with(steps=(Step(CHARGE, "again", "merge", None, None),))

    assert codes(facts) == []


# --- send-not-an-item (rulings R39, point 1: what the specification's generator cannot follow) --


def test_a_send_of_a_new_item_the_port_sends_passes() -> None:
    facts = toy_with(steps=(send(ISSUE, "issue", "invoices", "new Billing::Invoice"),))

    assert codes(facts) == []


def test_a_send_of_a_new_item_of_a_type_the_port_does_not_send_is_not_an_item() -> None:
    facts = toy_with(steps=(send(ISSUE, "issue", "invoices", "new Billing::Receipt"),))

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("send-not-an-item", f"{ISSUE}::issue")]
    assert "Billing::Receipt" in found[0].message
    assert "Billing::Invoice" in found[0].message


def test_a_send_of_a_new_item_the_conjugated_port_sends_passes() -> None:
    # the gateway port is conjugated: Checkout sends the definition's `in` items through it
    facts = toy_with(steps=(send(CHARGE, "askCharge", "gateway", "new Gateway::Charge"),))

    assert codes(facts) == []


def test_a_send_through_a_port_that_sends_nothing_is_not_an_item() -> None:
    nothing_out = "Shop::QuietPort"
    facts = ModelFacts(
        elements=(element(nothing_out, "port def", "Shop.sysml"),),
        libraries=frozenset(),
        directed=(
            DirectedFeature(nothing_out, "note", "in", "item", "Shop::Note"),
            port("Shop::Listen", "notes", nothing_out),
        ),
        steps=(
            accept("Shop::Listen", "take", "notes", "Shop::Note"),
            send("Shop::Listen", "answer", "notes", "done"),
        ),
        successions=(
            first("Shop::Listen", "start", "take"),
            first("Shop::Listen", "take", "answer"),
            first("Shop::Listen", "answer", "take"),
        ),
    )

    assert codes(facts) == [("send-not-an-item", "Shop::Listen::answer")]


def test_a_send_of_a_value_that_is_no_new_item_is_not_judged_for_its_type() -> None:
    # `send ok` through charges: the generator reads no type from a feature chain
    facts = toy_with(steps=(send(HANDLE, "answer", "charges", "ok"),))

    assert codes(facts) == []


def test_a_send_an_earlier_pass_published_as_it_is_is_not_judged() -> None:
    facts = toy_with(steps=(send(ISSUE, "issue", "invoices", "new Billing::Receipt"),))

    assert codes_after(facts, published=facts) == []


def test_a_send_the_turn_changed_is_judged() -> None:
    facts = toy_with(steps=(send(ISSUE, "issue", "invoices", "new Billing::Receipt"),))

    assert codes_after(facts, published=THE_TOY) == [("send-not-an-item", f"{ISSUE}::issue")]


def codes_after(facts: ModelFacts, *, published: ModelFacts) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in step_problems(facts, published=published)]


# --- the remedy of an item a port lacks, by where its definition is declared (`mtk-r1u.66`) -----

PROVIDER_PORT = "BookshopContext::CardProviderPort"
"""A port definition the system's file declares with no items, as a real run's structure left it
(`toy-acp-10`): Payments' actions may not change it."""


def through_the_provider(*steps: Step) -> ModelFacts:
    """The toy's facts with the provider's port definition in the system's file, no items in it,
    `provider` a conjugated port parameter of ChargeOrder and Refund, and `steps` put in."""
    facts = toy_with(
        steps=steps,
        parameters=(
            port(CHARGE, "provider", PROVIDER_PORT, conjugated=True),
            port(REFUND, "provider", PROVIDER_PORT, conjugated=True),
        ),
    )
    return replace(
        facts, elements=(*facts.elements, element(PROVIDER_PORT, "port def", "Bookshop.sysml"))
    )


def test_a_send_through_another_parts_definition_with_no_item_asks_for_it_in_requests() -> None:
    facts = through_the_provider(
        send(CHARGE, "askProvider", "provider", "new Payments::CardRequest")
    )

    (found,) = step_problems(facts)

    assert (found.code, found.where) == ("send-not-an-item", f"{CHARGE}::askProvider")
    assert f"`{PROVIDER_PORT}` is declared in another part's file" in found.message
    assert "take the step out for now and ask for the item in `requests`" in found.message
    assert (
        f"`element` `{PROVIDER_PORT}`, `direction` `in`, an `item` name, `item_type` "
        "`Payments::CardRequest`, and `asked_by` the action this step is in"
    ) in found.message
    assert "MAGE runs your part again with the answer" in found.message
    assert "the port that has it" not in found.message


def test_an_accept_through_another_parts_definition_with_no_item_asks_for_it_in_requests() -> None:
    facts = through_the_provider(
        accept(CHARGE, "takeProvider", "provider", "Payments::ChargeResult")
    )

    (found,) = step_problems(facts)

    assert (found.code, found.where) == ("accept-not-an-item", f"{CHARGE}::takeProvider")
    assert (
        f"`element` `{PROVIDER_PORT}`, `direction` `out`, an `item` name, `item_type` "
        "`Payments::ChargeResult`, and `asked_by` the action this step is in"
    ) in found.message
    assert "the port that has it" not in found.message


def test_a_send_through_a_definition_of_the_actions_own_file_gives_it_the_item() -> None:
    facts = toy_with(steps=(send(ISSUE, "issue", "invoices", "new Billing::Receipt"),))

    (found,) = step_problems(facts)

    assert f"`{INVOICE_PORT}` is declared in your own file" in found.message
    assert "give it the item, `out item <name> : Billing::Receipt;`" in found.message
    assert "with an `item def` for it" in found.message
    assert "`requests`" not in found.message
    assert "the port that has it" not in found.message


def test_an_accept_through_a_definition_of_the_actions_own_file_gives_it_the_item() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeOrder", "paymentRequests", "Payments::Receipt"),))

    (found,) = step_problems(facts)

    assert f"`{REQUESTS_PORT}` is declared in your own file" in found.message
    assert "give it the item, `in item <name> : Payments::Receipt;`" in found.message
    assert "`requests`" not in found.message


def test_a_send_names_another_port_of_the_action_that_sends_the_item() -> None:
    # the conjugated gateway sends a Gateway::Charge; invoices sends none
    facts = toy_with(steps=(send(CHARGE, "askInvoice", "invoices", "new Gateway::Charge"),))

    (found,) = step_problems(facts)

    assert (found.code, found.where) == ("send-not-an-item", f"{CHARGE}::askInvoice")
    assert "or send it through `gateway`, which sends it" in found.message


def test_an_accept_names_another_port_of_the_action_that_receives_the_item() -> None:
    facts = toy_with(steps=(accept(CHARGE, "takeInvoice", "paymentRequests", "Billing::Invoice"),))

    (found,) = step_problems(facts)

    assert "or accept it through `invoices`, which receives it" in found.message


def test_the_same_step_in_two_actions_is_one_message_for_all() -> None:
    facts = through_the_provider(
        send(CHARGE, "askProvider", "provider", "new Payments::CardRequest"),
        send(REFUND, "askProvider", "provider", "new Payments::CardRequest"),
        accept(CHARGE, "takeProvider", "provider", "Payments::ChargeResult"),
        accept(REFUND, "takeProvider", "provider", "Payments::ChargeResult"),
    )

    text = render(step_problems(facts))

    assert "accept-not-an-item (2 problems, one message for all" in text
    assert "send-not-an-item (2 problems, one message for all" in text


# --- send-constant-field (ruling R43, point 3) -------------------------------------------------


OUTCOME_PORT = "Payments::RefundPort"
OUTCOME_TYPE = "Payments::RefundOutcome"


def _outcome_action(
    steps: tuple[Step, ...],
    successions: tuple[Succession, ...],
    *,
    extra_ports: tuple[DirectedFeature, ...] = (),
) -> ModelFacts:
    return ModelFacts(
        elements=(
            element(OUTCOME_PORT, "port def", "Bookshop/Payments.sysml"),
            element(REFUND, "action def", "Bookshop/Payments.sysml"),
        ),
        libraries=frozenset(),
        directed=(
            DirectedFeature(OUTCOME_PORT, "request", "in", "item", "Payments::RefundRequest"),
            DirectedFeature(OUTCOME_PORT, "outcome", "out", "item", OUTCOME_TYPE),
            port(REFUND, "refundRequests", OUTCOME_PORT),
            *extra_ports,
        ),
        steps=steps,
        successions=successions,
    )


def test_a_send_with_a_constant_boolean_field_and_no_decision_is_refused() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            send(
                REFUND,
                "answer",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "answer"),
            first(REFUND, "answer", "takeRequest"),
        ),
    )

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("send-constant-field", f"{REFUND}::answer")]
    message = found[0].message
    assert "succeeded" in message
    assert "false" in message
    assert "decide" in message
    assert "leave `succeeded` out of the `new`" in message


def test_a_send_with_a_constant_enum_field_and_no_decision_is_refused() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            send(
                REFUND,
                "answer",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("status", "Payments::Status::declined"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "answer"),
            first(REFUND, "answer", "takeRequest"),
        ),
    )

    found = step_problems(facts)

    assert [(p.code, p.where) for p in found] == [("send-constant-field", f"{REFUND}::answer")]
    assert "Payments::Status::declined" in found[0].message


def test_sends_with_different_boolean_literals_on_different_branches_of_a_decide_pass() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            Step(REFUND, "refunded", "decide", None, None),
            send(
                REFUND,
                "answerOk",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "true"),),
            ),
            send(
                REFUND,
                "answerFail",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "refunded"),
            first(REFUND, "refunded", "answerOk", guarded=True),
            first(REFUND, "refunded", "answerFail", guarded=True),
            first(REFUND, "answerOk", "takeRequest"),
            first(REFUND, "answerFail", "takeRequest"),
        ),
    )

    assert codes(facts) == []


def test_a_literal_on_one_branch_and_a_non_literal_value_on_another_branch_pass() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            Step(REFUND, "refunded", "decide", None, None),
            send(
                REFUND,
                "answerFromProvider",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", None),),
            ),
            send(
                REFUND,
                "answerRejected",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "refunded"),
            first(REFUND, "refunded", "answerFromProvider", guarded=True),
            first(REFUND, "refunded", "answerRejected", guarded=True),
            first(REFUND, "answerFromProvider", "takeRequest"),
            first(REFUND, "answerRejected", "takeRequest"),
        ),
    )

    assert codes(facts) == []


def test_two_branches_sending_the_same_literal_are_both_refused() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            Step(REFUND, "refunded", "decide", None, None),
            send(
                REFUND,
                "answerOne",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
            send(
                REFUND,
                "answerTwo",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "refunded"),
            first(REFUND, "refunded", "answerOne", guarded=True),
            first(REFUND, "refunded", "answerTwo", guarded=True),
            first(REFUND, "answerOne", "takeRequest"),
            first(REFUND, "answerTwo", "takeRequest"),
        ),
    )

    assert codes(facts) == [
        ("send-constant-field", f"{REFUND}::answerOne"),
        ("send-constant-field", f"{REFUND}::answerTwo"),
    ]


def test_two_sends_with_different_literals_not_separated_by_a_decide_are_refused() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            Step(REFUND, "preCheck", "decide", None, None),
            Step(REFUND, "pathA", "action", None, None),
            Step(REFUND, "pathB", "action", None, None),
            send(
                REFUND,
                "firstSend",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "true"),),
            ),
            send(
                REFUND,
                "secondSend",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "preCheck"),
            first(REFUND, "preCheck", "pathA", guarded=True),
            first(REFUND, "preCheck", "pathB", guarded=True),
            first(REFUND, "pathA", "firstSend"),
            first(REFUND, "pathB", "firstSend"),
            first(REFUND, "firstSend", "secondSend"),
            first(REFUND, "secondSend", "takeRequest"),
        ),
    )

    assert codes(facts) == [
        ("send-constant-field", f"{REFUND}::firstSend"),
        ("send-constant-field", f"{REFUND}::secondSend"),
    ]


def test_different_literals_on_different_ports_do_not_clear_each_other() -> None:
    other_port = "Payments::AuditPort"
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            Step(REFUND, "refunded", "decide", None, None),
            send(
                REFUND,
                "answerMain",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "true"),),
            ),
            send(
                REFUND,
                "answerOther",
                "audit",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "refunded"),
            first(REFUND, "refunded", "answerMain", guarded=True),
            first(REFUND, "refunded", "answerOther", guarded=True),
            first(REFUND, "answerMain", "takeRequest"),
            first(REFUND, "answerOther", "takeRequest"),
        ),
        extra_ports=(
            DirectedFeature(other_port, "outcome", "out", "item", OUTCOME_TYPE),
            port(REFUND, "audit", other_port),
        ),
    )

    assert [p for p in codes(facts) if p[0] == "send-constant-field"] == [
        ("send-constant-field", f"{REFUND}::answerMain"),
        ("send-constant-field", f"{REFUND}::answerOther"),
    ]


def test_nested_decides_and_a_retry_loop_still_separate_enum_outcomes() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            Step(REFUND, "attempt", "action", None, None),
            Step(REFUND, "firstCheck", "decide", None, None),
            Step(REFUND, "secondCheck", "decide", None, None),
            Step(REFUND, "waitAndRetry", "action", None, None),
            send(
                REFUND,
                "answerOk",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("status", "Payments::Status::ok"),),
            ),
            send(
                REFUND,
                "answerDeclined",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("status", "Payments::Status::declined"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "attempt"),
            first(REFUND, "attempt", "firstCheck"),
            first(REFUND, "firstCheck", "answerOk", guarded=True),
            first(REFUND, "firstCheck", "secondCheck", guarded=True),
            first(REFUND, "secondCheck", "waitAndRetry", guarded=True),
            first(REFUND, "secondCheck", "answerDeclined", guarded=True),
            first(REFUND, "waitAndRetry", "attempt"),
            first(REFUND, "answerOk", "takeRequest"),
            first(REFUND, "answerDeclined", "takeRequest"),
        ),
    )

    assert codes(facts) == []


def test_send_constant_field_is_gated_on_behavior_duty_and_ignores_published_actions() -> None:
    facts = _outcome_action(
        (
            accept(REFUND, "takeRequest", "refundRequests", "Payments::RefundRequest"),
            send(
                REFUND,
                "answer",
                "refundRequests",
                f"new {OUTCOME_TYPE}",
                (SentField("succeeded", "false"),),
            ),
        ),
        (
            first(REFUND, "start", "takeRequest"),
            first(REFUND, "takeRequest", "answer"),
            first(REFUND, "answer", "takeRequest"),
        ),
    )

    # R34: no duty held, or before behavior, does not fire
    assert step_problems(facts, held=frozenset()) == []
    assert step_problems(facts, held=frozenset({"parts", "structure"})) == []
    # behavior duty held: fires
    assert [(p.code, p.where) for p in step_problems(facts, held=frozenset({"behavior"}))] == [
        ("send-constant-field", f"{REFUND}::answer")
    ]
    # already published unchanged: not judged
    assert step_problems(facts, published=facts, held=frozenset({"behavior"})) == []
    # wired through exact_checks with CheckInput.held
    given = CheckInput(
        problems=(),
        facts=facts,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset({"Bookshop.sysml", "Bookshop/Payments.sysml"}),
        held=frozenset({"parts", "structure", "behavior"}),
    )
    assert ("send-constant-field", f"{REFUND}::answer") in [
        (p.code, p.where) for p in exact_checks(given)
    ]
    assert "send-constant-field" not in [
        p.code for p in exact_checks(replace(given, held=frozenset()))
    ]
