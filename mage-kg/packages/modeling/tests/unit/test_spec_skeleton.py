"""The skeleton of a leaf part's TLA+ specification, written by code from the model's behavior
(plan "Taming the turns", group 4, g4.9).

The facts are built by hand, as the readers of steps, successions, performs, guards and sends
(g1.4, g1.5, g4.5) will give them for the toy's finished model: `via` is the action's port
parameter by qualified name, the bindings are sorted, and every tuple is in the model's order.
"""

from dataclasses import replace
from pathlib import Path
from typing import Literal, cast

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import (
    ActionAttribute,
    DirectedFeature,
    ElementKind,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    Step,
    Succession,
    SuccessionGuard,
)
from mage_modeling.specs import PartSpec
from mage_modeling.specs.holds import element_problems
from mage_modeling.specs.skeleton import leaf_files, not_followed
from mage_modeling.specs.tags import read_tags
from mage_modeling.steps import step_problems

BOOLEAN = "ScalarValues::Boolean"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"


def element(
    name: str, kind: ElementKind, document: str, realizations: tuple[str, ...] = ()
) -> ModelElement:
    return ModelElement(name, kind, document, None, None, realizations, ())


def accept(action: str, name: str, via: str, payload: str, payload_name: str) -> Step:
    return Step(action, name, "accept", f"{action}::{via}", payload, payload_name)


def send(action: str, name: str, via: str, sends: str) -> Step:
    return Step(action, name, "send", f"{action}::{via}", None, sends=sends)


def then(action: str, source: str, target: str) -> Succession:
    return Succession(action, source, target, False)


def when(
    action: str, source: str, target: str, reads: tuple[str, str] | None, text: str
) -> Succession:
    negated = text.startswith("not ")
    return Succession(action, source, target, True, SuccessionGuard(reads, negated, text))


def facts(*parts: ModelFacts) -> ModelFacts:
    """One model of several parts' facts."""
    return ModelFacts(
        elements=tuple(e for p in parts for e in p.elements),
        libraries=frozenset(),
        ports=tuple(x for p in parts for x in p.ports),
        directed=tuple(x for p in parts for x in p.directed),
        performs=tuple(x for p in parts for x in p.performs),
        steps=tuple(x for p in parts for x in p.steps),
        successions=tuple(x for p in parts for x in p.successions),
        attributes=tuple(x for p in parts for x in p.attributes),
    )


ISSUE = "Billing::IssueInvoice"
BILLING = ModelFacts(
    elements=(
        element("Billing", "package", BILLING_FILE),
        element("Billing::InvoicePort", "port def", BILLING_FILE),
        element(ISSUE, "action def", BILLING_FILE, ("services/billing.py",)),
        element("Billing::Billing", "part def", BILLING_FILE, ("services/billing.py",)),
        element("Billing::Billing::invoices", "port", BILLING_FILE),
    ),
    libraries=frozenset(),
    ports=(
        PortTyping(f"{ISSUE}::invoices", "Billing::InvoicePort", False),
        PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", False),
    ),
    directed=(
        DirectedFeature("Billing::InvoicePort", "amount", "in", "attribute", "ScalarValues::Real"),
        DirectedFeature("Billing::InvoicePort", "invoice", "out", "item", "Billing::Invoice"),
        DirectedFeature(ISSUE, "invoices", "in", "port", "Billing::InvoicePort"),
    ),
    performs=(
        Perform(
            "Billing::Billing",
            "Billing::Billing::issueInvoice",
            ISSUE,
            (("invoices", "Billing::Billing::invoices"),),
        ),
    ),
    steps=(
        accept(ISSUE, "takeRequest", "invoices", "ScalarValues::Real", "amount"),
        send(ISSUE, "issue", "invoices", "new Billing::Invoice"),
    ),
    successions=(
        then(ISSUE, "start", "takeRequest"),
        then(ISSUE, "takeRequest", "issue"),
        then(ISSUE, "issue", "takeRequest"),
    ),
)

HANDLE = "Gateway::HandleCharge"
GATEWAY = ModelFacts(
    elements=(
        element("Gateway", "package", GATEWAY_FILE),
        element("Gateway::ChargePort", "port def", GATEWAY_FILE),
        element(
            HANDLE,
            "action def",
            GATEWAY_FILE,
            (
                "services/payments/gateway/client.py",
                "services/payments/gateway/retry.py",
                "services/payments/gateway/errors.py",
            ),
        ),
        element(f"{HANDLE}::ok", "attribute", GATEWAY_FILE),
        element("Gateway::Gateway", "part def", GATEWAY_FILE, ("services/payments/gateway/**",)),
        element("Gateway::Gateway::charges", "port", GATEWAY_FILE),
    ),
    libraries=frozenset(),
    ports=(
        PortTyping(f"{HANDLE}::charges", "Gateway::ChargePort", False),
        PortTyping("Gateway::Gateway::charges", "Gateway::ChargePort", False),
    ),
    directed=(
        DirectedFeature("Gateway::ChargePort", "charge", "in", "item", "Gateway::Charge"),
        DirectedFeature("Gateway::ChargePort", "ok", "out", "attribute", BOOLEAN),
        DirectedFeature(HANDLE, "charges", "in", "port", "Gateway::ChargePort"),
    ),
    performs=(
        Perform(
            "Gateway::Gateway",
            "Gateway::Gateway::handleCharge",
            HANDLE,
            (("charges", "Gateway::Gateway::charges"),),
        ),
    ),
    steps=(
        accept(HANDLE, "takeCharge", "charges", "Gateway::Charge", "charge"),
        send(HANDLE, "answer", "charges", "ok"),
    ),
    successions=(
        then(HANDLE, "start", "takeCharge"),
        then(HANDLE, "takeCharge", "answer"),
        then(HANDLE, "answer", "takeCharge"),
    ),
    attributes=(ActionAttribute(HANDLE, "ok", BOOLEAN),),
)

CHARGE = "Payments::ChargeOrder"
REFUND = "Payments::Refund"
CHECKOUT = ModelFacts(
    elements=(
        element("Payments", "package", PAYMENTS_FILE),
        element("Payments::PaymentRequestsPort", "port def", PAYMENTS_FILE),
        element(
            CHARGE,
            "action def",
            PAYMENTS_FILE,
            ("services/payments/api.py", "services/payments/currency.py"),
        ),
        element(REFUND, "action def", PAYMENTS_FILE, ("services/payments/refunds.py",)),
        element("Payments::Checkout", "part def", PAYMENTS_FILE, ("services/payments/*.py",)),
        element("Payments::Checkout::invoices", "port", PAYMENTS_FILE),
        element("Payments::Checkout::paymentRequests", "port", PAYMENTS_FILE),
        element("Payments::Checkout::gateway", "port", PAYMENTS_FILE),
        element("Payments::Payments", "part def", PAYMENTS_FILE, ("services/payments/**",)),
        element("Payments::Payments::checkout", "part", PAYMENTS_FILE),
        element("Payments::Payments::gateway", "part", PAYMENTS_FILE),
    ),
    libraries=frozenset(),
    ports=(
        PortTyping(f"{CHARGE}::paymentRequests", "Payments::PaymentRequestsPort", False),
        PortTyping(f"{CHARGE}::gateway", "Gateway::ChargePort", True),
        PortTyping(f"{CHARGE}::invoices", "Billing::InvoicePort", True),
        PortTyping(f"{REFUND}::paymentRequests", "Payments::PaymentRequestsPort", False),
        PortTyping(f"{REFUND}::gateway", "Gateway::ChargePort", True),
        PortTyping("Payments::Checkout::invoices", "Billing::InvoicePort", True),
        PortTyping("Payments::Checkout::paymentRequests", "Payments::PaymentRequestsPort", False),
        PortTyping("Payments::Checkout::gateway", "Gateway::ChargePort", True),
        PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", True),
        PortTyping("Payments::Payments::paymentRequests", "Payments::PaymentRequestsPort", False),
    ),
    directed=(
        DirectedFeature(
            "Payments::PaymentRequestsPort", "order", "in", "item", "Payments::OrderToPay"
        ),
        DirectedFeature(
            "Payments::PaymentRequestsPort",
            "refundRequest",
            "in",
            "item",
            "Payments::RefundRequest",
        ),
        DirectedFeature("Payments::PaymentRequestsPort", "done", "out", "attribute", BOOLEAN),
        DirectedFeature(CHARGE, "paymentRequests", "in", "port", "Payments::PaymentRequestsPort"),
        DirectedFeature(CHARGE, "gateway", "in", "port", "Gateway::ChargePort", True),
        DirectedFeature(CHARGE, "invoices", "in", "port", "Billing::InvoicePort", True),
        DirectedFeature(REFUND, "paymentRequests", "in", "port", "Payments::PaymentRequestsPort"),
        DirectedFeature(REFUND, "gateway", "in", "port", "Gateway::ChargePort", True),
    ),
    performs=(
        Perform(
            "Payments::Checkout",
            "Payments::Checkout::chargeOrder",
            CHARGE,
            (
                ("gateway", "Payments::Checkout::gateway"),
                ("invoices", "Payments::Checkout::invoices"),
                ("paymentRequests", "Payments::Checkout::paymentRequests"),
            ),
        ),
        Perform(
            "Payments::Checkout",
            "Payments::Checkout::refund",
            REFUND,
            (
                ("gateway", "Payments::Checkout::gateway"),
                ("paymentRequests", "Payments::Checkout::paymentRequests"),
            ),
        ),
    ),
    steps=(
        accept(CHARGE, "takeOrder", "paymentRequests", "Payments::OrderToPay", "order"),
        send(CHARGE, "askCharge", "gateway", "new Gateway::Charge"),
        accept(CHARGE, "takeOutcome", "gateway", BOOLEAN, "ok"),
        Step(CHARGE, "charged", "decide", None, None),
        send(CHARGE, "askInvoice", "invoices", "takeOrder.order.total"),
        accept(CHARGE, "takeInvoice", "invoices", "Billing::Invoice", "invoice"),
        send(CHARGE, "answer", "paymentRequests", "takeOutcome.ok"),
        accept(REFUND, "takeRequest", "paymentRequests", "Payments::RefundRequest", "request"),
        send(REFUND, "askRefund", "gateway", "new Gateway::Charge"),
        accept(REFUND, "takeOutcome", "gateway", BOOLEAN, "ok"),
        send(REFUND, "answer", "paymentRequests", "takeOutcome.ok"),
    ),
    successions=(
        then(CHARGE, "start", "takeOrder"),
        then(CHARGE, "takeOrder", "askCharge"),
        then(CHARGE, "askCharge", "takeOutcome"),
        then(CHARGE, "takeOutcome", "charged"),
        when(CHARGE, "charged", "askInvoice", ("takeOutcome", "ok"), "takeOutcome.ok"),
        when(CHARGE, "charged", "answer", ("takeOutcome", "ok"), "not takeOutcome.ok"),
        then(CHARGE, "askInvoice", "takeInvoice"),
        then(CHARGE, "takeInvoice", "answer"),
        then(CHARGE, "answer", "takeOrder"),
        then(REFUND, "start", "takeRequest"),
        then(REFUND, "takeRequest", "askRefund"),
        then(REFUND, "askRefund", "takeOutcome"),
        then(REFUND, "takeOutcome", "answer"),
        then(REFUND, "answer", "takeRequest"),
    ),
)

# The ports and directed features the three parts share (a conjugated port reads its definition's
# features flipped).
TOY = facts(BILLING, GATEWAY, CHECKOUT)


def run_text(part: str, model: ModelFacts = TOY) -> str:
    return leaf_files(part, model).run.text


def state_text(part: str, model: ModelFacts = TOY) -> str:
    return leaf_files(part, model).state.text


def operator(text: str, name: str) -> str:
    """The definition of `name` in `text`: its first line and the indented lines after it."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith((f"{name}(", f"{name} ==")))
    body = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.startswith("    "):
            break
        body.append(line)
    return "\n".join(body)


# --- the state ---------------------------------------------------------------------------------


def test_the_files_lie_in_the_folder_named_after_the_parts_model_file() -> None:
    """The folder a part's pieces' model files go in (`Bookshop/Billing/`), so that a piece
    modelled in place lies with the part whose file declares it, and a piece with a file of its
    own one folder deeper."""
    files = leaf_files("Billing::Billing", TOY)
    assert (files.state.path, files.run.path, files.stub.path) == (
        "Bookshop/Billing/BillingState.tla",
        "Bookshop/Billing/Billing.tla",
        "Bookshop/Billing/BillingFill.tla",
    )
    checkout = leaf_files("Payments::Checkout", TOY)
    assert checkout.run.path == "Bookshop/Payments/Checkout.tla"
    gateway = leaf_files("Gateway::Gateway", TOY)
    assert gateway.state.path == "Bookshop/Payments/Gateway/GatewayState.tla"


def test_the_state_declares_a_request_set_and_an_instance_set_per_performed_action() -> None:
    assert "CONSTANTS Req, ChargeOrderInst, RefundInst\n" in state_text("Payments::Checkout")
    assert 'NoReq == "none"\n' in state_text("Payments::Checkout")


def test_the_state_holds_each_actions_step_and_request_and_each_port_elements_channel() -> None:
    text = state_text("Billing::Billing")
    assert (
        "VARIABLES step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount, ch_invoices_invoice, "
        "env_invoices_amount\n"
    ) in text
    assert "\\* @model step_IssueInvoice Billing::IssueInvoice\n" in text
    assert "\\* @files step_IssueInvoice services/billing.py\n" in text
    assert "\\* @model ch_invoices_amount Billing::Billing::invoices\n" in text
    assert "\\* @model ch_invoices_amount Billing::InvoicePort::amount\n" in text
    assert "\\* @model env_invoices_amount Billing::Billing::invoices\n" in text
    assert "\\* @model env_invoices_amount Billing::InvoicePort::amount\n" in text


def test_an_accepted_boolean_a_guard_reads_is_kept_and_one_no_one_reads_is_not() -> None:
    text = state_text("Payments::Checkout")
    assert "got_ChargeOrder_takeOutcome" in text  # the decision reads it
    assert "got_Refund_takeOutcome" in text  # the answer sends it
    unread = replace(
        TOY,
        steps=tuple(
            replace(s, sends="new Payments::Nothing")
            if (s.action, s.name) == (REFUND, "answer")
            else s
            for s in TOY.steps
        ),
    )
    assert "got_Refund_takeOutcome" not in leaf_files("Payments::Checkout", unread).state.text


def test_a_boolean_attribute_is_a_variable_the_agent_may_change() -> None:
    text = state_text("Gateway::Gateway")
    assert "\\* @model attr_HandleCharge_ok Gateway::HandleCharge::ok\n" in text
    assert (
        "genVars == <<step_HandleCharge, cur_HandleCharge, attr_HandleCharge_ok, "
        "ch_charges_charge, ch_charges_ok, env_charges_charge>>\n"
    ) in text
    assert (
        "structVars == <<step_HandleCharge, cur_HandleCharge, ch_charges_charge, ch_charges_ok, "
        "env_charges_charge>>\n"
    ) in text


# --- the actions -------------------------------------------------------------------------------


def test_the_first_accept_takes_a_request_not_being_served_and_makes_it_the_instances_own() -> None:
    assert operator(run_text("Billing::Billing"), "IssueInvoice_takeRequest") == (
        "IssueInvoice_takeRequest(p) ==\n"
        '    /\\ ((step_IssueInvoice[p] = "issue") \\/ (step_IssueInvoice[p] = "start"))\n'
        '    /\\ step_IssueInvoice\' = [step_IssueInvoice EXCEPT ![p] = "takeRequest"]\n'
        "    /\\ UNCHANGED <<ch_invoices_invoice, env_invoices_amount>>\n"
        "    /\\ \\E m \\in ch_invoices_amount :\n"
        "        /\\ m.req \\notin {cur_IssueInvoice[q] : q \\in IssueInvoiceInst}\n"
        "        /\\ ch_invoices_amount' = ch_invoices_amount \\ {m}\n"
        "        /\\ cur_IssueInvoice' = [cur_IssueInvoice EXCEPT ![p] = m.req]\n"
        "        /\\ IssueInvoice_takeRequest_Guard(p, m)\n"
        "        /\\ IssueInvoice_takeRequest_Effect(p, m)"
    )


def test_a_later_accept_takes_only_a_message_of_the_instances_request() -> None:
    assert operator(run_text("Payments::Checkout"), "ChargeOrder_takeInvoice") == (
        "ChargeOrder_takeInvoice(p) ==\n"
        '    /\\ ((step_ChargeOrder[p] = "askInvoice"))\n'
        '    /\\ step_ChargeOrder\' = [step_ChargeOrder EXCEPT ![p] = "takeInvoice"]\n'
        "    /\\ UNCHANGED <<cur_ChargeOrder, got_ChargeOrder_takeOutcome, step_Refund, "
        "cur_Refund, got_Refund_takeOutcome, ch_gateway_charge, ch_gateway_ok, "
        "ch_invoices_amount, ch_paymentRequests_done, ch_paymentRequests_order, "
        "ch_paymentRequests_refundRequest, env_gateway_ok, env_invoices_invoice, "
        "env_paymentRequests_order, env_paymentRequests_refundRequest>>\n"
        "    /\\ \\E m \\in ch_invoices_invoice :\n"
        "        /\\ m.req = cur_ChargeOrder[p]\n"
        "        /\\ ch_invoices_invoice' = ch_invoices_invoice \\ {m}\n"
        "        /\\ ChargeOrder_takeInvoice_Guard(p, m)\n"
        "        /\\ ChargeOrder_takeInvoice_Effect(p, m)"
    )


def test_an_accepted_boolean_is_kept_for_the_instance() -> None:
    assert (
        "        /\\ got_ChargeOrder_takeOutcome' = "
        "[got_ChargeOrder_takeOutcome EXCEPT ![p] = m.val]\n"
    ) in operator(run_text("Payments::Checkout"), "ChargeOrder_takeOutcome") + "\n"


def test_a_decision_is_folded_into_the_guarded_successions_out_of_it() -> None:
    text = run_text("Payments::Checkout")
    assert (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" /\\ got_ChargeOrder_takeOutcome[p]))\n'
    ) in operator(text, "ChargeOrder_askInvoice") + "\n"
    assert (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" /\\ ~got_ChargeOrder_takeOutcome[p]) '
        '\\/ (step_ChargeOrder[p] = "takeInvoice"))\n'
    ) in operator(text, "ChargeOrder_answer") + "\n"
    assert "ChargeOrder_charged" not in text


def test_a_guard_the_generator_cannot_read_is_a_free_choice_marked_in_a_comment() -> None:
    model = replace(
        TOY,
        successions=tuple(
            replace(s, guard=SuccessionGuard(None, False, "takeOrder.order.total > 0"))
            if (s.action, s.target) == (CHARGE, "askInvoice") and s.guarded
            else s
            for s in TOY.successions
        ),
    )
    assert (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" '
        "/\\ TRUE (* free choice: takeOrder.order.total > 0 *)))\n"
    ) in operator(run_text("Payments::Checkout", model), "ChargeOrder_askInvoice") + "\n"


def test_a_guard_over_an_accepted_value_that_is_not_a_boolean_is_a_free_choice() -> None:
    model = replace(
        TOY,
        successions=tuple(
            replace(s, guard=SuccessionGuard(("takeOrder", "order"), False, "takeOrder.order"))
            if (s.action, s.target) == (CHARGE, "askInvoice") and s.guarded
            else s
            for s in TOY.successions
        ),
    )
    assert "TRUE (* free choice: takeOrder.order *)" in run_text("Payments::Checkout", model)


def test_a_conjugated_port_turns_its_definitions_directions_round() -> None:
    # Checkout's invoices is ~InvoicePort: it sends the amount and takes the invoice.
    text = run_text("Payments::Checkout")
    assert (
        "    /\\ ch_invoices_amount' = ch_invoices_amount \\cup {[req |-> cur_ChargeOrder[p]]}\n"
    ) in operator(text, "ChargeOrder_askInvoice") + "\n"
    assert "\\E m \\in ch_invoices_invoice :" in operator(text, "ChargeOrder_takeInvoice")


def test_a_send_of_an_item_carries_its_request() -> None:
    assert (
        "    /\\ ch_invoices_invoice' = ch_invoices_invoice \\cup {[req |-> cur_IssueInvoice[p]]}\n"
    ) in operator(run_text("Billing::Billing"), "IssueInvoice_issue") + "\n"


def test_a_send_of_a_boolean_carries_the_value_it_names() -> None:
    assert (
        "    /\\ ch_paymentRequests_done' = ch_paymentRequests_done \\cup "
        "{[req |-> cur_ChargeOrder[p], val |-> got_ChargeOrder_takeOutcome[p]]}\n"
    ) in operator(run_text("Payments::Checkout"), "ChargeOrder_answer") + "\n"
    assert (
        "    /\\ ch_charges_ok' = ch_charges_ok \\cup "
        "{[req |-> cur_HandleCharge[p], val |-> attr_HandleCharge_ok[p]]}\n"
    ) in operator(run_text("Gateway::Gateway"), "HandleCharge_answer") + "\n"


def test_a_send_of_a_boolean_it_cannot_read_sends_either_value() -> None:
    model = replace(
        TOY,
        steps=tuple(
            replace(s, sends="takeOrder.order.paid")
            if (s.action, s.name) == (CHARGE, "answer")
            else s
            for s in TOY.steps
        ),
    )
    assert (
        "    /\\ \\E v \\in BOOLEAN : ch_paymentRequests_done' = ch_paymentRequests_done \\cup "
        "{[req |-> cur_ChargeOrder[p], val |-> v]} (* free: takeOrder.order.paid *)\n"
    ) in operator(run_text("Payments::Checkout", model), "ChargeOrder_answer") + "\n"


def test_each_action_is_tied_to_its_step_and_says_what_the_step_does() -> None:
    text = run_text("Payments::Checkout")
    assert (
        "\\* @model ChargeOrder_takeOrder Payments::ChargeOrder::takeOrder\n"
        "\\* action takeOrder accept order : Payments::OrderToPay via paymentRequests\n"
        "ChargeOrder_takeOrder(p) ==\n"
    ) in text
    assert "\\* action askCharge send new Gateway::Charge via gateway\n" in text


# --- the forms ---------------------------------------------------------------------------------


def test_a_loop_back_into_the_middle_of_an_action_keeps_the_instances_request() -> None:
    retry = when(CHARGE, "takeOutcome", "askCharge", None, "retryable")
    model = replace(TOY, successions=(*TOY.successions, retry))
    assert not_followed("Payments::Checkout", model) == ()
    text = operator(run_text("Payments::Checkout", model), "ChargeOrder_askCharge")
    assert (
        '    /\\ ((step_ChargeOrder[p] = "takeOrder") \\/ (step_ChargeOrder[p] = "takeOutcome" '
        "/\\ TRUE (* free choice: retryable *)))\n"
    ) in text + "\n"
    assert "cur_ChargeOrder'" not in text


def test_an_accept_two_port_elements_of_its_type_could_take_is_not_followed() -> None:
    twin = DirectedFeature(
        "Payments::PaymentRequestsPort", "rush", "in", "item", "Payments::OrderToPay"
    )
    model = replace(TOY, directed=(*TOY.directed, twin))
    (reason,) = not_followed("Payments::Checkout", model)
    assert reason.where == "Payments::ChargeOrder::takeOrder"


PAYMENTS = "Payments::Payments"


def payments_performing(model: ModelFacts = TOY) -> ModelFacts:
    """The toy with Payments, a part with pieces, performing ChargeOrder and Refund itself, at its
    own ports, as the real run of 2026-11-30 (`toy-4`) cut it (rulings R40)."""
    own = (
        ("gateway", f"{PAYMENTS}::cards"),
        ("invoices", f"{PAYMENTS}::invoices"),
        ("paymentRequests", f"{PAYMENTS}::paymentRequests"),
    )
    return replace(
        model,
        elements=(*model.elements, element(f"{PAYMENTS}::cards", "port", PAYMENTS_FILE)),
        ports=(*model.ports, PortTyping(f"{PAYMENTS}::cards", "Gateway::ChargePort", True)),
        performs=(
            *(p for p in model.performs if p.performer != "Payments::Checkout"),
            Perform(PAYMENTS, f"{PAYMENTS}::chargeOrder", CHARGE, own),
            Perform(PAYMENTS, f"{PAYMENTS}::refund", REFUND, (own[0], own[2])),
        ),
    )


def test_a_part_with_pieces_has_its_own_actions_in_a_module_of_its_own() -> None:
    files = leaf_files(PAYMENTS, payments_performing())

    assert files.state.path == "Bookshop/Payments/PaymentsOwnState.tla"
    assert files.run.path == "Bookshop/Payments/PaymentsOwn.tla"
    assert files.stub.path == "Bookshop/Payments/PaymentsOwnFill.tla"
    assert files.state.text.startswith("---- MODULE PaymentsOwnState ----\n")
    assert f"\\* @model PaymentsOwnState {PAYMENTS}\n" in files.state.text
    assert files.run.text.startswith("---- MODULE PaymentsOwn ----\nEXTENDS PaymentsOwnFill\n")
    assert files.stub.text.startswith(
        "---- MODULE PaymentsOwnFill ----\nEXTENDS PaymentsOwnState\n"
    )


def test_a_part_with_pieces_own_actions_run_at_its_own_ports() -> None:
    files = leaf_files(PAYMENTS, payments_performing())

    assert "ch_paymentRequests_order" in files.state.text
    assert "ch_cards_charge" in files.state.text
    assert "ch_invoices_amount" in files.state.text
    assert "PaymentsOwn" not in operator(files.run.text, "ChargeOrder_takeOrder")
    assert not_followed(PAYMENTS, payments_performing()) == ()


def test_a_part_with_pieces_own_module_has_only_the_ports_its_own_actions_take() -> None:
    # a port the part delegates to a piece is the piece's, never its own instance's
    model = payments_performing()
    model = replace(
        model,
        elements=(*model.elements, element(f"{PAYMENTS}::refunds", "port", PAYMENTS_FILE)),
        ports=(
            *model.ports,
            PortTyping(f"{PAYMENTS}::refunds", "Payments::PaymentRequestsPort", False),
        ),
    )

    state = leaf_files(PAYMENTS, model).state.text

    assert "ch_refunds_" not in state
    assert "ch_paymentRequests_order" in state


def test_a_part_with_pieces_own_action_of_a_form_not_followed_says_why() -> None:
    model = payments_performing()
    model = replace(model, steps=(*model.steps, Step(CHARGE, "together", "fork", None, None)))

    (reason,) = not_followed(PAYMENTS, model)

    assert reason.where == "Payments::ChargeOrder::together"


def test_an_action_that_performs_another_action_is_not_followed() -> None:
    nested = Perform(REFUND, "Payments::Refund::charge", CHARGE, ())
    model = replace(TOY, performs=(*TOY.performs, nested))
    (reason,) = not_followed("Payments::Checkout", model)
    assert reason.where == "Payments::Refund::charge"


@pytest.mark.parametrize("kind", ["fork", "join", "other"])
def test_a_step_of_concurrency_or_of_no_known_form_is_not_followed_and_says_why(
    kind: Literal["fork", "join", "other"],
) -> None:
    model = replace(TOY, steps=(*TOY.steps, Step(ISSUE, "together", kind, None, None)))
    (reason,) = not_followed("Billing::Billing", model)
    assert reason.where == "Billing::IssueInvoice::together"
    assert f"is a {kind}" in reason.reason
    assert "not specified" in reason.reason


def test_a_step_whose_port_the_perform_binds_to_no_port_of_the_part_is_not_followed() -> None:
    model = replace(
        TOY,
        performs=tuple(
            replace(p, bindings=(("invoices", None),)) if p.action == ISSUE else p
            for p in TOY.performs
        ),
    )
    reasons = not_followed("Billing::Billing", model)
    assert {r.where for r in reasons} == {
        "Billing::IssueInvoice::takeRequest",
        "Billing::IssueInvoice::issue",
    }


def test_the_three_leaves_of_the_toy_have_every_form_followed() -> None:
    for part in ("Billing::Billing", "Gateway::Gateway", "Payments::Checkout"):
        assert not_followed(part, TOY) == (), part


def test_a_part_not_followed_has_no_skeleton() -> None:
    model = replace(TOY, steps=(*TOY.steps, Step(ISSUE, "together", "fork", None, None)))
    with pytest.raises(ValueError, match="Billing::IssueInvoice::together"):
        leaf_files("Billing::Billing", model)


# --- the environment, the run and the hold -----------------------------------------------------


def test_a_port_element_coming_in_has_an_environment_that_sends_a_request_up_to_its_budget() -> (
    None
):
    # rulings R30: the budget is per (port, element coming in), static, and never reads the part
    text = run_text("Billing::Billing")
    assert operator(text, "Env_invoices_amount") == (
        "Env_invoices_amount == \\E r \\in Req :\n"
        "    /\\ IssueInvoiceInst /= {}\n"
        "    /\\ env_invoices_amount[r] < Budget_invoices_amount\n"
        "    /\\ [req |-> r] \\notin ch_invoices_amount\n"
        "    /\\ ch_invoices_amount' = ch_invoices_amount \\cup {[req |-> r]}\n"
        "    /\\ env_invoices_amount' = [env_invoices_amount EXCEPT ![r] = @ + 1]\n"
        "    /\\ UNCHANGED <<step_IssueInvoice, cur_IssueInvoice, ch_invoices_invoice>> "
        "/\\ UNCHANGED agentVars"
    )
    assert "\nBudget_invoices_amount == 1\n" in text  # one accept of it in a run of IssueInvoice


def test_the_environment_sends_only_while_an_action_that_takes_the_element_has_instances() -> None:
    """Q1, part A: a scenario that leaves an action at no instance (`<A>Inst = {}`) gets nothing
    sent for it; the guard reads constants only (rulings R30)."""
    text = run_text("Payments::Checkout")
    refund = operator(text, "Env_paymentRequests_refundRequest").splitlines()
    assert refund[:2] == [
        "Env_paymentRequests_refundRequest == \\E r \\in Req :",
        "    /\\ RefundInst /= {}",
    ]
    # both actions take the card provider's answer
    ok = operator(text, "Env_gateway_ok").splitlines()
    assert ok[1] == "    /\\ (ChargeOrderInst /= {} \\/ RefundInst /= {})"
    order = operator(text, "Env_paymentRequests_order").splitlines()
    assert order[1] == "    /\\ ChargeOrderInst /= {}"
    assert operator(run_text("Billing::Billing"), "Env_invoices_amount").splitlines()[1] == (
        "    /\\ IssueInvoiceInst /= {}"
    )


def test_a_boolean_coming_in_from_the_environment_is_either_value() -> None:
    assert operator(run_text("Payments::Checkout"), "Env_gateway_ok").startswith(
        "Env_gateway_ok == \\E r \\in Req : \\E v \\in BOOLEAN :\n"
        "    /\\ (ChargeOrderInst /= {} \\/ RefundInst /= {})\n"
        "    /\\ env_gateway_ok[r] < Budget_gateway_ok\n"
        "    /\\ [req |-> r, val |-> v] \\notin ch_gateway_ok\n"
        "    /\\ ch_gateway_ok' = ch_gateway_ok \\cup {[req |-> r, val |-> v]}\n"
    )


def test_a_request_opens_at_one_element_of_a_port_only() -> None:
    # an order and a refund are two arrivals: one request is never both (the toy's Gateway would
    # charge it twice); an element that only follows an opening one has no such guard
    text = run_text("Payments::Checkout")
    order = operator(text, "Env_paymentRequests_order")
    assert "    /\\ env_paymentRequests_refundRequest[r] = 0\n" in order + "\n"
    refund = operator(text, "Env_paymentRequests_refundRequest")
    assert "    /\\ env_paymentRequests_order[r] = 0\n" in refund + "\n"
    assert "= 0\n" not in operator(text, "Env_gateway_ok") + "\n"


def test_the_budget_is_the_most_accepts_of_any_one_action() -> None:
    # ChargeOrder and Refund each take `ok` once a run: a request is served once at an element
    assert "\nBudget_gateway_ok == 1\n" in run_text("Payments::Checkout")


def test_two_items_of_one_port_each_have_their_own_budget() -> None:
    # two elements of one port, of two types (rulings R39), accepted one after the other: the
    # second comes for the same request
    extra = DirectedFeature(
        "Billing::InvoicePort", "extra", "in", "attribute", "ScalarValues::Integer"
    )
    more = accept(ISSUE, "takeMore", "invoices", "ScalarValues::Integer", "extra")
    model = replace(
        TOY,
        directed=(*TOY.directed, extra),
        steps=(*TOY.steps, more),
        successions=rerouted(
            ISSUE,
            "takeRequest",
            "issue",
            then(ISSUE, "takeRequest", "takeMore"),
            then(ISSUE, "takeMore", "issue"),
        ),
    )
    assert step_problems(model) == []
    assert not_followed("Billing::Billing", model) == ()
    text = run_text("Billing::Billing", model)
    assert "\nBudget_invoices_amount == 1\n" in text
    assert "\nBudget_invoices_extra == 1\n" in text
    assert "env_invoices_extra[r] < Budget_invoices_extra" in operator(text, "Env_invoices_extra")


def test_two_accepts_of_one_element_in_a_run_give_it_a_budget_of_two() -> None:
    again = accept(CHARGE, "takeOrderAgain", "paymentRequests", "Payments::OrderToPay", "order")
    model = replace(
        TOY,
        steps=(*TOY.steps, again),
        successions=rerouted(
            CHARGE,
            "takeInvoice",
            "answer",
            then(CHARGE, "takeInvoice", "takeOrderAgain"),
            then(CHARGE, "takeOrderAgain", "answer"),
        ),
    )
    assert not_followed("Payments::Checkout", model) == ()
    text = run_text("Payments::Checkout", model)
    assert "\nBudget_paymentRequests_order == 2\n" in text
    assert "m.req = cur_ChargeOrder[p]" in operator(text, "ChargeOrder_takeOrderAgain")


RETRY = when(CHARGE, "takeOutcome", "askCharge", None, "retryable")


def test_a_loop_back_over_an_accept_is_bounded_by_max_repeats() -> None:
    model = replace(TOY, successions=(*TOY.successions, RETRY))
    files = leaf_files("Payments::Checkout", model)
    assert (
        "\nBudget_gateway_ok == 1 + MaxRepeats\n" in files.run.text
    )  # Refund's once, and the loop
    assert "CONSTANTS Req, ChargeOrderInst, RefundInst, MaxRepeats\n" in files.state.text
    assert (
        '\\* @bound MaxRepeats "the times a loop inside one run of an action may go round"\n'
        "Bound_MaxRepeats == 2\n"
    ) in files.stub.text


def test_a_leaf_with_no_loop_inside_a_run_has_no_max_repeats() -> None:
    for part in ("Billing::Billing", "Gateway::Gateway", "Payments::Checkout"):
        assert "MaxRepeats" not in leaf_files(part, TOY).state.text, part


def test_a_port_element_going_out_has_an_environment_that_takes_it() -> None:
    assert operator(run_text("Billing::Billing"), "EnvTake_invoices_invoice") == (
        "EnvTake_invoices_invoice == \\E m \\in ch_invoices_invoice : "
        "ch_invoices_invoice' = ch_invoices_invoice \\ {m}\n"
        "    /\\ UNCHANGED <<step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount, "
        "env_invoices_amount>> /\\ UNCHANGED agentVars"
    )


def test_the_run_starts_every_instance_at_start_with_no_request_and_empty_channels() -> None:
    assert operator(run_text("Gateway::Gateway"), "GenInit") == (
        "GenInit ==\n"
        '    /\\ step_HandleCharge = [p \\in HandleChargeInst |-> "start"]\n'
        "    /\\ cur_HandleCharge = [p \\in HandleChargeInst |-> NoReq]\n"
        "    /\\ attr_HandleCharge_ok = [p \\in HandleChargeInst |-> FALSE]\n"
        "    /\\ ch_charges_charge = {}\n"
        "    /\\ ch_charges_ok = {}\n"
        "    /\\ env_charges_charge = [r \\in Req |-> 0]"
    )
    assert "\nInit == GenInit /\\ AgentInit\n" in run_text("Gateway::Gateway")


def test_every_action_is_a_named_operator_the_next_state_relation_applies() -> None:
    text = run_text("Payments::Checkout")
    assert operator(text, "ModelNext") == (
        "ModelNext ==\n"
        "    \\/ \\E p \\in ChargeOrderInst : ChargeOrder_answer(p) \\/ "
        "ChargeOrder_askCharge(p) \\/ ChargeOrder_askInvoice(p) \\/ ChargeOrder_takeInvoice(p) \\/ "
        "ChargeOrder_takeOrder(p) \\/ ChargeOrder_takeOutcome(p)\n"
        "    \\/ \\E p \\in RefundInst : Refund_answer(p) \\/ Refund_askRefund(p) \\/ "
        "Refund_takeOutcome(p) \\/ Refund_takeRequest(p)"
    )
    assert "\nPartNext == ModelNext \\/ AgentNext\n" in text


def test_the_spec_runs_the_part_and_its_open_environment() -> None:
    text = run_text("Billing::Billing")
    assert operator(text, "EnvNext") == (
        "EnvNext ==\n    \\/ Env_invoices_amount\n    \\/ EnvTake_invoices_invoice"
    )
    assert "\nvars == <<genVars, agentVars>>\n" in text
    assert "\nSpec == Init /\\ [][PartNext \\/ EnvNext]_vars\n" in text


def test_the_hold_says_the_agents_own_actions_change_no_generated_structure() -> None:
    assert "\nAgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars\n" in run_text(
        "Billing::Billing"
    )


# --- the stub ----------------------------------------------------------------------------------


def test_the_stub_leaves_every_guard_and_effect_and_every_tie_to_the_agent() -> None:
    assert leaf_files("Billing::Billing", TOY).stub.text == (
        "---- MODULE BillingFill ----\n"
        "EXTENDS BillingState\n"
        "\n"
        "\\* The agent's module, the one file of the specification it writes: its own constants,\n"
        "\\* variables and actions, the guard and effect of each generated action, the bounds and\n"
        "\\* the properties. Code writes this stub once, when the file is absent.\n"
        "\\* @model BillingFill Billing::Billing\n"
        "\n"
        "\\* The agent's constants and variables (none yet), with their @model and @code ties.\n"
        "agentVars == <<>>\n"
        "AgentInit == TRUE\n"
        "\n"
        "\\* @code IssueInvoice_issue TODO\n"
        "IssueInvoice_issue_Guard(p) == TRUE\n"
        "IssueInvoice_issue_Effect(p) == UNCHANGED agentVars\n"
        "\n"
        "\\* @code IssueInvoice_takeRequest TODO\n"
        "IssueInvoice_takeRequest_Guard(p, m) == TRUE\n"
        "IssueInvoice_takeRequest_Effect(p, m) == UNCHANGED agentVars\n"
        "\n"
        "\\* @code ch_invoices_amount TODO\n"
        "\\* @code ch_invoices_invoice TODO\n"
        "\n"
        "\\* The agent's own actions (steps inside an action the model does not show).\n"
        "AgentNext == FALSE\n"
        "\n"
        "\\* The properties, each with @model and @requirement or @unstated ties.\n"
        "====\n"
    )


def test_code_bounds_one_request_and_one_instance_of_each_performed_action() -> None:
    """The base cfg's bounds of the constants code generates are code's (`mtk-dq6.49`): the fewest
    that run every action, in the state module; the agent raises them only in a scenario."""
    files = leaf_files("Payments::Checkout", TOY)
    assert 'Bound_Req == {"r1"}\n' in files.state.text
    assert 'Bound_ChargeOrderInst == {"chargeOrder1"}\n' in files.state.text
    assert 'Bound_RefundInst == {"refund1"}\n' in files.state.text
    assert "Bound_" not in files.stub.text


# --- the forms the step rules accept (repair 3) ------------------------------------------------
# Each form passes the behavior pass's step rules (`steps.step_problems`), so the skeleton
# follows it: a model the behavior pass accepted is never refused two passes later.


def rerouted(action: str, source: str, target: str, *into: Succession) -> tuple[Succession, ...]:
    """The toy's successions with `first source then target;` of `action` replaced by `into`."""
    found: list[Succession] = []
    for s in TOY.successions:
        found += into if (s.action, s.source, s.target) == (action, source, target) else [s]
    return tuple(found)


PREPARE = Step(ISSUE, "prepare", "action", None, None)
WITH_A_STEP_WITH_NO_BODY = replace(
    TOY,
    steps=(*TOY.steps, PREPARE),
    successions=rerouted(
        ISSUE,
        "takeRequest",
        "issue",
        then(ISSUE, "takeRequest", "prepare"),
        then(ISSUE, "prepare", "issue"),
    ),
)


def test_a_step_with_no_body_is_an_action_that_moves_the_instance_on() -> None:
    model = WITH_A_STEP_WITH_NO_BODY
    assert step_problems(model) == []
    assert not_followed("Billing::Billing", model) == ()
    text = run_text("Billing::Billing", model)
    assert (
        "\\* @model IssueInvoice_prepare Billing::IssueInvoice::prepare\n"
        "\\* action prepare\n"
        "IssueInvoice_prepare(p) ==\n"
        '    /\\ ((step_IssueInvoice[p] = "takeRequest"))\n'
        '    /\\ step_IssueInvoice\' = [step_IssueInvoice EXCEPT ![p] = "prepare"]\n'
        "    /\\ UNCHANGED <<cur_IssueInvoice, ch_invoices_amount, ch_invoices_invoice, "
        "env_invoices_amount>>\n"
        "    /\\ IssueInvoice_prepare_Guard(p)\n"
        "    /\\ IssueInvoice_prepare_Effect(p)\n"
    ) in text
    assert operator(text, "IssueInvoice_issue").splitlines()[1] == (
        '    /\\ ((step_IssueInvoice[p] = "prepare"))'
    )
    assert "IssueInvoice_prepare(p)" in operator(text, "ModelNext")
    stub = leaf_files("Billing::Billing", model).stub.text
    assert (
        "\\* @code IssueInvoice_prepare TODO\n"
        "IssueInvoice_prepare_Guard(p) == TRUE\n"
        "IssueInvoice_prepare_Effect(p) == UNCHANGED agentVars\n"
    ) in stub


def test_an_accept_after_a_step_with_no_body_right_after_start_takes_a_new_request() -> None:
    # the way back leads to the action's first step, `prepare` (`action-no-return`)
    first = rerouted(
        ISSUE,
        "start",
        "takeRequest",
        then(ISSUE, "start", "prepare"),
        then(ISSUE, "prepare", "takeRequest"),
    )
    back = tuple(
        then(ISSUE, "issue", "prepare") if s == then(ISSUE, "issue", "takeRequest") else s
        for s in first
    )
    model = replace(TOY, steps=(*TOY.steps, PREPARE), successions=back)
    assert step_problems(model) == []
    take = operator(run_text("Billing::Billing", model), "IssueInvoice_takeRequest")
    assert "m.req \\notin {cur_IssueInvoice[q] : q \\in IssueInvoiceInst}" in take
    assert "cur_IssueInvoice' = [cur_IssueInvoice EXCEPT ![p] = m.req]" in take


SETTLE = "Payments::Settle"
CALLING_FIRST = replace(
    TOY,
    elements=(*TOY.elements, element(SETTLE, "action def", PAYMENTS_FILE)),
    directed=(
        *TOY.directed,
        DirectedFeature(SETTLE, "gateway", "in", "port", "Gateway::ChargePort", True),
    ),
    performs=(
        *TOY.performs,
        Perform(
            "Payments::Checkout",
            "Payments::Checkout::settle",
            SETTLE,
            (("gateway", "Payments::Checkout::gateway"),),
        ),
    ),
    steps=(
        *TOY.steps,
        send(SETTLE, "askSettle", "gateway", "new Gateway::Charge"),
        accept(SETTLE, "takeOutcome", "gateway", BOOLEAN, "ok"),
    ),
    successions=(
        *TOY.successions,
        then(SETTLE, "start", "askSettle"),
        then(SETTLE, "askSettle", "takeOutcome"),
        then(SETTLE, "takeOutcome", "askSettle"),
    ),
)


def test_an_action_that_calls_out_first_sends_a_request_of_its_own() -> None:
    # `step-order`: an action that calls through a conjugated port, and is not called, sends first
    model = CALLING_FIRST
    assert step_problems(model) == []
    assert not_followed("Payments::Checkout", model) == ()
    ask = operator(run_text("Payments::Checkout", model), "Settle_askSettle")
    assert ask == (
        "Settle_askSettle(p) ==\n"
        '    /\\ ((step_Settle[p] = "start") \\/ (step_Settle[p] = "takeOutcome"))\n'
        '    /\\ step_Settle\' = [step_Settle EXCEPT ![p] = "askSettle"]\n'
        "    /\\ UNCHANGED <<"
        + ", ".join(
            v
            for v in state_text("Payments::Checkout", model)
            .split("VARIABLES ")[1]
            .split("\n")[0]
            .split(", ")
            if v not in ("step_Settle", "cur_Settle", "ch_gateway_charge")
        )
        + ">>\n"
        "    /\\ \\E r \\in Req :\n"
        "        /\\ r \\notin {cur_Settle[q] : q \\in SettleInst}\n"
        "        /\\ ch_gateway_charge' = ch_gateway_charge \\cup {[req |-> r]}\n"
        "        /\\ cur_Settle' = [cur_Settle EXCEPT ![p] = r]\n"
        "        /\\ Settle_askSettle_Guard(p)\n"
        "        /\\ Settle_askSettle_Effect(p)"
    )
    take = operator(run_text("Payments::Checkout", model), "Settle_takeOutcome")
    assert "m.req = cur_Settle[p]" in take


INOUT_AMOUNT = replace(
    TOY,
    directed=tuple(
        replace(d, direction="inout")
        if (d.owner, d.name) == ("Billing::InvoicePort", "amount")
        else d
        for d in TOY.directed
    ),
)


def test_an_inout_element_is_a_channel_each_way() -> None:
    model = INOUT_AMOUNT
    assert step_problems(model) == []
    assert not_followed("Billing::Billing", model) == ()
    assert not_followed("Payments::Checkout", model) == ()
    state = state_text("Billing::Billing", model)
    assert (
        "VARIABLES step_IssueInvoice, cur_IssueInvoice, ch_invoices_amount_in, "
        "ch_invoices_amount_out, ch_invoices_invoice, env_invoices_amount\n"
    ) in state
    assert "\\* @model ch_invoices_amount_in Billing::InvoicePort::amount\n" in state
    text = run_text("Billing::Billing", model)
    assert "\\E m \\in ch_invoices_amount_in :" in operator(text, "IssueInvoice_takeRequest")
    assert operator(text, "Env_invoices_amount").startswith(
        "Env_invoices_amount == \\E r \\in Req :\n"
        "    /\\ IssueInvoiceInst /= {}\n"
        "    /\\ env_invoices_amount[r] < Budget_invoices_amount\n"
        "    /\\ [req |-> r] \\notin ch_invoices_amount_in\n"
        "    /\\ ch_invoices_amount_in' = ch_invoices_amount_in \\cup {[req |-> r]}\n"
    )
    assert operator(text, "EnvTake_invoices_amount").startswith(
        "EnvTake_invoices_amount == \\E m \\in ch_invoices_amount_out : "
        "ch_invoices_amount_out' = ch_invoices_amount_out \\ {m}\n"
    )
    # the caller sends the inout element on its own way out
    checkout = run_text("Payments::Checkout", model)
    assert "ch_invoices_amount_out' = ch_invoices_amount_out \\cup" in operator(
        checkout, "ChargeOrder_askInvoice"
    )


LARGE = Step(CHARGE, "large", "decide", None, None)
TWO_DECISIONS = replace(
    TOY,
    steps=(*TOY.steps, LARGE),
    successions=rerouted(
        CHARGE,
        "charged",
        "askInvoice",
        when(CHARGE, "charged", "large", ("takeOutcome", "ok"), "takeOutcome.ok"),
        when(CHARGE, "large", "askInvoice", None, "takeOrder.order.total > 100"),
        when(CHARGE, "large", "answer", None, "not takeOrder.order.total > 100"),
    ),
)


def test_a_decision_right_after_a_decision_is_folded_with_the_guards_of_both() -> None:
    model = TWO_DECISIONS
    assert step_problems(model) == []
    assert not_followed("Payments::Checkout", model) == ()
    text = run_text("Payments::Checkout", model)
    assert operator(text, "ChargeOrder_askInvoice").splitlines()[1] == (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" /\\ got_ChargeOrder_takeOutcome[p] /\\ '
        "TRUE (* free choice: takeOrder.order.total > 100 *)))"
    )
    assert operator(text, "ChargeOrder_answer").splitlines()[1] == (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" /\\ ~got_ChargeOrder_takeOutcome[p]) \\/ '
        '(step_ChargeOrder[p] = "takeOutcome" /\\ got_ChargeOrder_takeOutcome[p] /\\ '
        "TRUE (* free choice: not takeOrder.order.total > 100 *)) \\/ "
        '(step_ChargeOrder[p] = "takeInvoice"))'
    )


def test_a_merge_is_folded_as_a_decision_with_no_guard() -> None:
    # `merge joined;`: both ways to the answer meet at it before the answer
    ways_in = {(CHARGE, "charged", "answer"), (CHARGE, "takeInvoice", "answer")}
    model = replace(
        TOY,
        steps=(*TOY.steps, Step(CHARGE, "joined", "merge", None, None)),
        successions=(
            *(s for s in TOY.successions if (s.action, s.source, s.target) not in ways_in),
            when(CHARGE, "charged", "joined", ("takeOutcome", "ok"), "not takeOutcome.ok"),
            then(CHARGE, "takeInvoice", "joined"),
            then(CHARGE, "joined", "answer"),
        ),
    )
    assert step_problems(model) == []
    assert not_followed("Payments::Checkout", model) == ()
    answer = operator(run_text("Payments::Checkout", model), "ChargeOrder_answer")
    assert answer.splitlines()[1] == (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" /\\ ~got_ChargeOrder_takeOutcome[p]) \\/ '
        '(step_ChargeOrder[p] = "takeInvoice"))'
    )


def test_a_loop_of_decisions_alone_takes_no_step_and_is_not_followed() -> None:
    back = when(CHARGE, "large", "charged", None, "retry")
    model = replace(TWO_DECISIONS, successions=(*TWO_DECISIONS.successions, back))
    assert not_followed("Payments::Checkout", model) == ()
    text = run_text("Payments::Checkout", model)
    assert (
        operator(text, "ChargeOrder_askInvoice").splitlines()[1]
        == operator(
            run_text("Payments::Checkout", TWO_DECISIONS), "ChargeOrder_askInvoice"
        ).splitlines()[1]
    )


# --- the toy -----------------------------------------------------------------------------------

TOY_FILES = Path(__file__).parents[1] / "data" / "toy_skeleton"


@pytest.mark.parametrize("part", ["Billing::Billing", "Gateway::Gateway", "Payments::Checkout"])
def test_the_toys_leaves_get_the_files_of_the_spike(part: str) -> None:
    files = leaf_files(part, TOY)
    for file in (files.state, files.run, files.stub):
        name = file.path.rsplit("/", 1)[-1]
        assert file.text == (TOY_FILES / name).read_text(), name


def test_the_order_of_the_models_elements_changes_no_file() -> None:
    shuffled = replace(TOY, elements=tuple(reversed(TOY.elements)))
    for part in ("Billing::Billing", "Gateway::Gateway", "Payments::Checkout"):
        assert leaf_files(part, shuffled) == leaf_files(part, TOY)


def every_fact_reversed(model: ModelFacts) -> ModelFacts:
    return replace(
        model,
        **{
            name: tuple(reversed(cast(tuple[object, ...], value)))
            for name, value in vars(model).items()
            if isinstance(value, tuple)
        },
    )


def test_the_order_the_facts_come_in_changes_no_file() -> None:
    # the real tool gives its facts sorted, a hand-built test in source order: the same model is
    # the same text either way
    for part in ("Billing::Billing", "Gateway::Gateway", "Payments::Checkout"):
        assert leaf_files(part, every_fact_reversed(TOY)) == leaf_files(part, TOY), part
        assert not_followed(part, every_fact_reversed(TOY)) == not_followed(part, TOY), part


def test_a_part_that_performs_nothing_is_no_leaf() -> None:
    model = replace(
        TOY, performs=tuple(p for p in TOY.performs if p.performer != "Billing::Billing")
    )
    with pytest.raises(ValueError, match="performs no action"):
        leaf_files("Billing::Billing", model)


def test_a_part_that_performs_nothing_has_no_form_not_followed() -> None:
    assert not_followed("Payments::Payments", TOY) == ()


def test_a_guarded_succession_whose_guard_is_not_read_is_a_free_choice() -> None:
    model = replace(TOY, successions=tuple(replace(s, guard=None) for s in TOY.successions))
    assert (
        '    /\\ ((step_ChargeOrder[p] = "takeOutcome" /\\ TRUE (* free choice *)))\n'
    ) in operator(run_text("Payments::Checkout", model), "ChargeOrder_askInvoice") + "\n"


def test_a_send_whose_expression_is_not_read_says_only_its_port() -> None:
    model = replace(
        TOY,
        steps=tuple(
            replace(s, sends=None) if (s.action, s.name) == (ISSUE, "issue") else s
            for s in TOY.steps
        ),
    )
    assert "\\* action issue send via invoices\n" in run_text("Billing::Billing", model)


# --- the element rules over what code writes (rulings R18) -------------------------------------


def fresh_billing_problems(model: ModelFacts, steps: dict[str, ElementKind]) -> list[str]:
    """The element rules over Billing's files as code writes them for `model`, with `steps` (and
    the port's features) as elements of the model: each problem's code and first word."""
    files = leaf_files("Billing::Billing", model)
    texts = (files.state, files.run, files.stub)
    tags = read_tags("".join(f.text for f in texts), files.stub.path)
    assert tags.unreadable == ()  # every tag code writes is in its form
    operators = tuple(
        SpecOperator(
            line.split("(")[0].split(" ")[0], 0, number, frozenset(), frozenset(), frozenset()
        )
        for file in texts
        for number, line in enumerate(file.text.splitlines(), 1)
        if " ==" in line and line[:1].isalpha()
    )
    reading = SpecReading(
        "Billing",
        ("BillingFill",),
        ("Req", "IssueInvoiceInst"),
        tuple(
            state_text("Billing::Billing", model).split("VARIABLES ")[1].split("\n")[0].split(", ")
        ),
        operators,
    )
    named: dict[str, ElementKind] = {
        "Billing::InvoicePort::amount": "attribute",
        "Billing::InvoicePort::invoice": "item",
        **steps,
    }
    facts_with_features = replace(
        model,
        elements=(
            *model.elements,
            *(element(n, kind, BILLING_FILE) for n, kind in named.items()),
        ),
    )
    spec = PartSpec("Billing::Billing", "Billing", texts, reading, (), ())
    problems = element_problems(
        spec,
        tags,
        facts_with_features,
        CodeGraph((), ()),
        {},
        {files.state.path: files.state.text, files.run.path: files.run.text},
    )
    assert all("@code" in p.message for p in problems)
    return sorted(f"{p.code} {p.message.split(' ', 1)[0]}" for p in problems)


BILLING_STEPS: dict[str, ElementKind] = {
    f"{ISSUE}::takeRequest": "accept",
    f"{ISSUE}::issue": "send",
}


def test_the_element_rules_ask_of_a_fresh_stub_only_the_code_ties_it_leaves_to_the_agent() -> None:
    # g4.12a tells generated names from the agent's by reading the generated text; on what code
    # really writes, every generated element is tied already, and what is left is the agent's.
    assert fresh_billing_problems(TOY, BILLING_STEPS) == [
        "spec-tie-missing IssueInvoice_issue",
        "spec-tie-missing IssueInvoice_takeRequest",
        "spec-tie-missing ch_invoices_amount",
        "spec-tie-missing ch_invoices_invoice",
    ]


def test_a_step_with_no_body_asks_the_agent_for_the_code_it_sums_up() -> None:
    steps: dict[str, ElementKind] = {**BILLING_STEPS, f"{ISSUE}::prepare": "action"}
    assert fresh_billing_problems(WITH_A_STEP_WITH_NO_BODY, steps) == [
        "spec-tie-missing IssueInvoice_issue",
        "spec-tie-missing IssueInvoice_prepare",
        "spec-tie-missing IssueInvoice_takeRequest",
        "spec-tie-missing ch_invoices_amount",
        "spec-tie-missing ch_invoices_invoice",
    ]
