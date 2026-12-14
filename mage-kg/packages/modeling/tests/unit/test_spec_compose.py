"""The composition of a part with pieces: its TLA+ files, written by code from the model and the
pieces' own modules (plan "Taming the turns", group 4, g4.10).

The facts are built by hand as the toy's finished model gives them (the Bookshop: Billing, and
Payments with Checkout in place and Gateway in a file of its own). The leaves' modules are not
written out: what the composition needs of them is what the checker read of each (their constants
and variables, through `EXTENDS`), so the readings are built by hand too, to the shape the
leaf skeleton's plan fixes: `<N>State` holds the generated declarations, `<N>Fill` the agent's, and
`<N>` extends `<N>Fill`.
"""

from dataclasses import replace
from typing import cast

import pytest
from mage_core.specs import SpecReading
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
)
from mage_modeling.specs.compose import (
    JoinedPort,
    LeafPort,
    LeafProperty,
    composed_files,
    joined_ports,
    leaves_under,
    left_out,
    not_followed,
)

BOOLEAN = "ScalarValues::Boolean"
BOOKSHOP_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"

BOOKSHOP = "Bookshop::Bookshop"
BILLING = "Billing::Billing"
PAYMENTS = "Payments::Payments"
CHECKOUT = "Payments::Checkout"
GATEWAY = "Gateway::Gateway"


def element(
    name: str, kind: ElementKind, document: str, realizations: tuple[str, ...] = ()
) -> ModelElement:
    return ModelElement(name, kind, document, None, None, realizations, ())


def accept(action: str, name: str) -> Step:
    return Step(action, name, "accept", None, None)


def send(action: str, name: str) -> Step:
    return Step(action, name, "send", None, None)


def perform(performer: str, name: str, action: str) -> Perform:
    return Perform(performer, f"{performer}::{name}", action, ())


ELEMENTS = (
    element("Bookshop", "package", BOOKSHOP_FILE),
    element(BOOKSHOP, "part def", BOOKSHOP_FILE),
    element(f"{BOOKSHOP}::billing", "part", BOOKSHOP_FILE),
    element(f"{BOOKSHOP}::payments", "part", BOOKSHOP_FILE),
    element(f"{BOOKSHOP}::paymentRequests", "port", BOOKSHOP_FILE),
    element(f"{BOOKSHOP}::invoicing", "connection", BOOKSHOP_FILE),
    element("Billing", "package", BILLING_FILE),
    element("Billing::InvoicePort", "port def", BILLING_FILE),
    element("Billing::IssueInvoice", "action def", BILLING_FILE),
    element(BILLING, "part def", BILLING_FILE, ("services/billing.py",)),
    element(f"{BILLING}::invoices", "port", BILLING_FILE),
    element("Payments", "package", PAYMENTS_FILE),
    element(PAYMENTS, "part def", PAYMENTS_FILE, ("services/payments/**",)),
    element(CHECKOUT, "part def", PAYMENTS_FILE, ("services/payments/*.py",)),
    element("Payments::PaymentRequestsPort", "port def", PAYMENTS_FILE),
    element("Payments::ChargeOrder", "action def", PAYMENTS_FILE),
    element("Payments::Refund", "action def", PAYMENTS_FILE),
    element(f"{PAYMENTS}::checkout", "part", PAYMENTS_FILE),
    element(f"{PAYMENTS}::gateway", "part", PAYMENTS_FILE),
    element(f"{PAYMENTS}::invoices", "port", PAYMENTS_FILE),
    element(f"{PAYMENTS}::paymentRequests", "port", PAYMENTS_FILE),
    element(f"{PAYMENTS}::charging", "connection", PAYMENTS_FILE),
    element(f"{CHECKOUT}::gateway", "port", PAYMENTS_FILE),
    element(f"{CHECKOUT}::invoices", "port", PAYMENTS_FILE),
    element(f"{CHECKOUT}::paymentRequests", "port", PAYMENTS_FILE),
    element("Gateway", "package", GATEWAY_FILE),
    element("Gateway::ChargePort", "port def", GATEWAY_FILE),
    element("Gateway::HandleCharge", "action def", GATEWAY_FILE),
    element(GATEWAY, "part def", GATEWAY_FILE, ("services/payments/gateway/**",)),
    element(f"{GATEWAY}::charges", "port", GATEWAY_FILE),
)

TOY = ModelFacts(
    elements=ELEMENTS,
    libraries=frozenset(),
    joinings=(
        Joining(
            f"{BOOKSHOP}::invoicing",
            "connection",
            BOOKSHOP_FILE,
            BOOKSHOP,
            (PAYMENTS, BILLING),
            None,
            (f"{PAYMENTS}::invoices", f"{BILLING}::invoices"),
        ),
        Joining(
            f"{PAYMENTS}::charging",
            "connection",
            PAYMENTS_FILE,
            PAYMENTS,
            (CHECKOUT, GATEWAY),
            None,
            (f"{CHECKOUT}::gateway", f"{GATEWAY}::charges"),
        ),
    ),
    references=(
        (f"{BOOKSHOP}::billing", BILLING),
        (f"{BOOKSHOP}::payments", PAYMENTS),
        (f"{PAYMENTS}::checkout", CHECKOUT),
        (f"{PAYMENTS}::gateway", GATEWAY),
    ),
    ports=(
        PortTyping(f"{BILLING}::invoices", "Billing::InvoicePort", False),
        PortTyping(f"{PAYMENTS}::invoices", "Billing::InvoicePort", True),
        PortTyping(f"{PAYMENTS}::paymentRequests", "Payments::PaymentRequestsPort", False),
        PortTyping(f"{BOOKSHOP}::paymentRequests", "Payments::PaymentRequestsPort", False),
        PortTyping(f"{CHECKOUT}::gateway", "Gateway::ChargePort", True),
        PortTyping(f"{CHECKOUT}::invoices", "Billing::InvoicePort", True),
        PortTyping(f"{CHECKOUT}::paymentRequests", "Payments::PaymentRequestsPort", False),
        PortTyping(f"{GATEWAY}::charges", "Gateway::ChargePort", False),
    ),
    binds=(
        Bind(
            PAYMENTS,
            PAYMENTS_FILE,
            (f"{CHECKOUT}::paymentRequests", f"{PAYMENTS}::paymentRequests"),
        ),
        Bind(PAYMENTS, PAYMENTS_FILE, (f"{CHECKOUT}::invoices", f"{PAYMENTS}::invoices")),
        Bind(
            BOOKSHOP,
            BOOKSHOP_FILE,
            (f"{PAYMENTS}::paymentRequests", f"{BOOKSHOP}::paymentRequests"),
        ),
    ),
    directed=(
        DirectedFeature("Billing::InvoicePort", "amount", "in", "attribute", "ScalarValues::Real"),
        DirectedFeature("Billing::InvoicePort", "invoice", "out", "item", "Billing::Invoice"),
        DirectedFeature("Gateway::ChargePort", "charge", "in", "item", "Gateway::Charge"),
        DirectedFeature("Gateway::ChargePort", "ok", "out", "attribute", BOOLEAN),
        DirectedFeature("Payments::PaymentRequestsPort", "order", "in", "item", "Payments::Order"),
        DirectedFeature(
            "Payments::PaymentRequestsPort", "refundRequest", "in", "item", "Payments::Refund"
        ),
        DirectedFeature("Payments::PaymentRequestsPort", "done", "out", "attribute", BOOLEAN),
    ),
    performs=(
        perform(BILLING, "issueInvoice", "Billing::IssueInvoice"),
        perform(CHECKOUT, "chargeOrder", "Payments::ChargeOrder"),
        perform(CHECKOUT, "refund", "Payments::Refund"),
        perform(GATEWAY, "handleCharge", "Gateway::HandleCharge"),
    ),
    steps=(
        accept("Billing::IssueInvoice", "takeRequest"),
        send("Billing::IssueInvoice", "issue"),
        accept("Payments::ChargeOrder", "takeOrder"),
        send("Payments::ChargeOrder", "askCharge"),
        accept("Payments::ChargeOrder", "takeOutcome"),
        Step("Payments::ChargeOrder", "charged", "decide", None, None),
        send("Payments::ChargeOrder", "askInvoice"),
        accept("Payments::ChargeOrder", "takeInvoice"),
        send("Payments::ChargeOrder", "answer"),
        accept("Payments::Refund", "takeRequest"),
        send("Payments::Refund", "askRefund"),
        accept("Payments::Refund", "takeOutcome"),
        send("Payments::Refund", "answer"),
        accept("Gateway::HandleCharge", "takeCharge"),
        send("Gateway::HandleCharge", "answer"),
    ),
)


def declared(
    module: str,
    extends: tuple[str, ...] = (),
    constants: tuple[str, ...] = (),
    variables: tuple[str, ...] = (),
) -> SpecReading:
    return SpecReading(module, extends, constants, variables, ())


def leaf_readings(
    name: str,
    constants: tuple[str, ...],
    generated: tuple[str, ...],
    agent_constants: tuple[str, ...] = (),
    agent_variables: tuple[str, ...] = (),
) -> dict[str, SpecReading]:
    """What the checker reads of a leaf's three modules: `<N>State` declares `Req`, the instance
    counts and the generated variables, `<N>Fill` the agent's own, and `<N>` declares nothing."""
    return {
        f"{name}State": declared(
            f"{name}State", ("Naturals", "FiniteSets"), ("Req", *constants), generated
        ),
        f"{name}Fill": declared(f"{name}Fill", (f"{name}State",), agent_constants, agent_variables),
        name: declared(name, (f"{name}Fill",)),
    }


BILLING_READINGS = leaf_readings(
    "Billing",
    ("IssueInvoiceInst",),
    (
        "step_IssueInvoice",
        "cur_IssueInvoice",
        "ch_invoices_amount",
        "ch_invoices_invoice",
        "env_invoices",
    ),
    agent_variables=("counter", "loaded", "phase", "invoices"),
)
CHECKOUT_READINGS = leaf_readings(
    "Checkout",
    ("ChargeOrderInst", "RefundInst"),
    (
        "step_ChargeOrder",
        "cur_ChargeOrder",
        "got_ChargeOrder_takeOutcome",
        "step_Refund",
        "cur_Refund",
        "got_Refund_takeOutcome",
        "ch_invoices_amount",
        "ch_invoices_invoice",
        "ch_paymentRequests_order",
        "ch_paymentRequests_refundRequest",
        "ch_paymentRequests_done",
        "ch_gateway_charge",
        "ch_gateway_ok",
        "env_invoices",
        "env_paymentRequests",
        "env_gateway",
    ),
    agent_variables=("answered",),
)
GATEWAY_READINGS = leaf_readings(
    "Gateway",
    ("HandleChargeInst",),
    (
        "step_HandleCharge",
        "cur_HandleCharge",
        "attr_HandleCharge_ok",
        "ch_charges_charge",
        "ch_charges_ok",
        "env_charges",
    ),
    agent_constants=("MaxAttempts", "Retryable", "NonRetryable", "ErrorLimit", "LostLimit"),
    agent_variables=("attempt", "phase", "ledger", "errors", "lost"),
)
READINGS = {**BILLING_READINGS, **CHECKOUT_READINGS, **GATEWAY_READINGS}


def lines(text: str) -> list[str]:
    return text.splitlines()


# --- the leaves and the joined ports -------------------------------------------------------------


def test_the_leaves_under_a_part_are_flattened_and_sorted_by_name() -> None:
    assert leaves_under(PAYMENTS, TOY) == (CHECKOUT, GATEWAY)
    assert leaves_under(BOOKSHOP, TOY) == (BILLING, CHECKOUT, GATEWAY)


def test_the_leaf_under_a_leaf_is_itself() -> None:
    assert leaves_under(BILLING, TOY) == (BILLING,)


def test_a_connection_joins_the_two_leaf_ports_it_reaches() -> None:
    assert joined_ports(PAYMENTS, TOY) == (
        JoinedPort(
            f"{PAYMENTS}::charging",
            (LeafPort(CHECKOUT, f"{CHECKOUT}::gateway"), LeafPort(GATEWAY, f"{GATEWAY}::charges")),
        ),
    )


def test_a_connection_at_a_part_with_pieces_is_followed_through_its_bind_to_the_leaf() -> None:
    joined = {j.connection: j for j in joined_ports(BOOKSHOP, TOY)}
    assert joined[f"{BOOKSHOP}::invoicing"].ends == (
        LeafPort(CHECKOUT, f"{CHECKOUT}::invoices"),
        LeafPort(BILLING, f"{BILLING}::invoices"),
    )
    assert set(joined) == {f"{BOOKSHOP}::invoicing", f"{PAYMENTS}::charging"}


def _nested() -> ModelFacts:
    """Top has Outer, which has Mid, which has Inner; Top joins Outer's port to Other's. The
    port is Outer's own, bound to Mid's, which is bound to Inner's: two binds."""
    elements = (
        element("Top", "package", "Top.sysml"),
        element("Top::Top", "part def", "Top.sysml"),
        element("Top::Top::outer", "part", "Top.sysml"),
        element("Top::Top::other", "part", "Top.sysml"),
        element("Top::Top::link", "connection", "Top.sysml"),
        element("Outer", "package", "Top/Outer.sysml"),
        element("Outer::Outer", "part def", "Top/Outer.sysml"),
        element("Outer::Outer::mid", "part", "Top/Outer.sysml"),
        element("Outer::Outer::op", "port", "Top/Outer.sysml"),
        element("Mid", "package", "Top/Outer/Mid.sysml"),
        element("Mid::Mid", "part def", "Top/Outer/Mid.sysml"),
        element("Mid::Mid::inner", "part", "Top/Outer/Mid.sysml"),
        element("Mid::Mid::mp", "port", "Top/Outer/Mid.sysml"),
        element("Inner", "package", "Top/Outer/Mid/Inner.sysml"),
        element("Inner::Inner", "part def", "Top/Outer/Mid/Inner.sysml"),
        element("Inner::Inner::p", "port", "Top/Outer/Mid/Inner.sysml"),
        element("Other", "package", "Top/Other.sysml"),
        element("Other::Other", "part def", "Top/Other.sysml"),
        element("Other::Other::q", "port", "Top/Other.sysml"),
    )
    return ModelFacts(
        elements=elements,
        libraries=frozenset(),
        joinings=(
            Joining(
                "Top::Top::link",
                "connection",
                "Top.sysml",
                "Top::Top",
                ("Outer::Outer", "Other::Other"),
                None,
                ("Outer::Outer::op", "Other::Other::q"),
            ),
        ),
        references=(
            ("Top::Top::outer", "Outer::Outer"),
            ("Top::Top::other", "Other::Other"),
            ("Outer::Outer::mid", "Mid::Mid"),
            ("Mid::Mid::inner", "Inner::Inner"),
        ),
        binds=(
            Bind("Mid::Mid", "Top/Outer/Mid.sysml", ("Inner::Inner::p", "Mid::Mid::mp")),
            Bind("Outer::Outer", "Top/Outer.sysml", ("Outer::Outer::op", "Mid::Mid::mp")),
        ),
    )


def test_a_connection_reached_through_two_binds_is_followed_down_to_the_leaf() -> None:
    nested = _nested()
    assert leaves_under("Top::Top", nested) == ("Inner::Inner", "Other::Other")
    assert joined_ports("Top::Top", nested) == (
        JoinedPort(
            "Top::Top::link",
            (
                LeafPort("Inner::Inner", "Inner::Inner::p"),
                LeafPort("Other::Other", "Other::Other::q"),
            ),
        ),
    )


def test_a_connection_whose_end_reaches_no_leaf_port_joins_nothing() -> None:
    nested = _nested()
    unbound = replace(nested, binds=nested.binds[:1])  # Outer's own port is bound to nothing
    assert joined_ports("Top::Top", unbound) == ()


# --- the files -----------------------------------------------------------------------------------


def payments_files(**properties: tuple[LeafProperty, ...]) -> tuple[str, str, str]:
    files = composed_files(PAYMENTS, TOY, READINGS, properties)
    return files.system.text, files.run.text, files.stub.text


def test_the_three_files_are_in_the_folder_named_after_the_part_s_model_file() -> None:
    files = composed_files(PAYMENTS, TOY, READINGS)
    assert files.system.path == "Bookshop/Payments/PaymentsSystem.tla"
    assert files.run.path == "Bookshop/Payments/Payments.tla"
    assert files.stub.path == "Bookshop/Payments/PaymentsFill.tla"
    assert composed_files(BOOKSHOP, TOY, READINGS).run.path == "Bookshop/Bookshop.tla"


def test_the_modules_extend_one_another_system_then_fill_then_the_run_module() -> None:
    system, run, stub = payments_files()
    assert "---- MODULE PaymentsSystem ----" in lines(system)
    assert "EXTENDS Naturals, FiniteSets" in lines(system)
    assert "---- MODULE PaymentsFill ----" in lines(stub)
    assert "EXTENDS PaymentsSystem" in lines(stub)
    assert "---- MODULE Payments ----" in lines(run)
    assert "EXTENDS PaymentsFill" in lines(run)
    for text in (system, run, stub):
        assert lines(text)[-1] == "===="


def test_the_system_declares_every_leaf_constant_and_variable_renamed_with_the_leaf() -> None:
    system = lines(payments_files()[0])
    constants = next(line for line in system if line.startswith("CONSTANTS "))
    assert constants == (
        "CONSTANTS Req, Checkout_ChargeOrderInst, Checkout_RefundInst, Gateway_ErrorLimit, "
        "Gateway_HandleChargeInst, Gateway_LostLimit, Gateway_MaxAttempts, Gateway_NonRetryable, "
        "Gateway_Retryable"
    )
    variables = (
        next(line for line in system if line.startswith("VARIABLES "))
        .removeprefix("VARIABLES ")
        .split(", ")
    )
    assert "Checkout_answered" in variables  # the agent's own, from `CheckoutFill`
    assert "Gateway_ledger" in variables
    assert "Checkout_step_ChargeOrder" in variables  # a generated one, from `CheckoutState`
    assert variables == sorted(variables)


def test_the_two_ends_of_a_connection_share_one_channel_named_for_the_connection() -> None:
    system = lines(payments_files()[0])
    variables = next(line for line in system if line.startswith("VARIABLES "))
    assert "conn_charging_charge" in variables
    assert "conn_charging_ok" in variables
    assert "Checkout_ch_gateway_charge" not in variables
    assert "Gateway_ch_charges_ok" not in variables
    assert "    ch_gateway_charge <- conn_charging_charge," in system
    assert "    ch_charges_charge <- conn_charging_charge," in system
    assert "    ch_gateway_ok <- conn_charging_ok," in system
    assert "    ch_charges_ok <- conn_charging_ok," in system
    assert f"\\* @model conn_charging_charge {PAYMENTS}::charging" in system
    assert f"\\* @model conn_charging_ok {PAYMENTS}::charging" in system


def test_an_inout_element_is_one_channel_each_way_named_for_the_leaf_it_goes_to() -> None:
    model = replace(
        TOY,
        directed=tuple(
            replace(d, direction="inout")
            if (d.owner, d.name) == ("Gateway::ChargePort", "ok")
            else d
            for d in TOY.directed
        ),
    )

    def each_way(readings: dict[str, SpecReading], var: str) -> dict[str, SpecReading]:
        name = next(n for n in readings if n.endswith("State"))
        state = readings[name]
        variables = tuple(
            v for x in state.variables for v in ((f"{x}_in", f"{x}_out") if x == var else (x,))
        )
        return {**readings, name: replace(state, variables=variables)}

    readings = {
        **BILLING_READINGS,
        **each_way(CHECKOUT_READINGS, "ch_gateway_ok"),
        **each_way(GATEWAY_READINGS, "ch_charges_ok"),
    }
    system = lines(composed_files(PAYMENTS, model, readings, {}).system.text)
    assert "    ch_gateway_ok_in <- conn_charging_ok_to_Checkout," in system
    assert "    ch_charges_ok_out <- conn_charging_ok_to_Checkout," in system
    assert "    ch_gateway_ok_out <- conn_charging_ok_to_Gateway," in system
    assert "    ch_charges_ok_in <- conn_charging_ok_to_Gateway," in system
    variables = next(line for line in system if line.startswith("VARIABLES "))
    assert "Checkout_ch_gateway_ok" not in variables
    assert "Gateway_ch_charges_ok" not in variables


def test_an_inout_element_of_an_open_port_has_the_environment_of_both_ways() -> None:
    model = replace(
        TOY,
        directed=tuple(
            replace(d, direction="inout")
            if (d.owner, d.name) == ("Payments::PaymentRequestsPort", "done")
            else d
            for d in TOY.directed
        ),
    )
    run = composed_files(PAYMENTS, model, READINGS, {}).run.text
    assert "Checkout_Env_paymentRequests_done ==" in run
    assert "Checkout_EnvTake_paymentRequests_done ==" in run


def test_each_leaf_is_an_instance_of_its_module_with_every_name_substituted() -> None:
    system = lines(payments_files()[0])
    assert "Checkout == INSTANCE Checkout WITH" in system
    assert "Gateway == INSTANCE Gateway WITH" in system
    assert "    step_ChargeOrder <- Checkout_step_ChargeOrder," in system
    assert "    answered <- Checkout_answered," in system
    assert "    MaxAttempts <- Gateway_MaxAttempts," in system
    assert "    ledger <- Gateway_ledger," in system
    assert system.count("    Req <- Req,") == 2  # the requests are shared: each leaf gets them


def test_every_substitution_of_an_instance_is_listed_once_and_the_last_has_no_comma() -> None:
    system = lines(payments_files()[0])
    start = system.index("Gateway == INSTANCE Gateway WITH")
    block: list[str] = []
    for line in system[start + 1 :]:
        if not line.startswith("    "):
            break
        block.append(line.strip())
    names = [item.split(" <- ")[0] for item in block]
    assert len(names) == len(set(names))
    assert set(names) == {
        "step_HandleCharge",
        "cur_HandleCharge",
        "attr_HandleCharge_ok",
        "ch_charges_charge",
        "ch_charges_ok",
        "env_charges",
        "attempt",
        "phase",
        "ledger",
        "errors",
        "lost",
        "Req",
        "HandleChargeInst",
        "MaxAttempts",
        "Retryable",
        "NonRetryable",
        "ErrorLimit",
        "LostLimit",
    }
    assert not block[-1].endswith(",")
    assert all(b.endswith(",") for b in block[:-1])


def test_every_leaf_action_has_a_named_wrapper_that_leaves_the_other_leaves_unchanged() -> None:
    run = lines(payments_files()[1])
    start = run.index("Gateway_HandleCharge_takeCharge ==")
    assert (
        run[start - 1]
        == "\\* @model Gateway_HandleCharge_takeCharge Gateway::HandleCharge::takeCharge"
    )
    assert run[start + 1 : start + 3] == [
        "    \\E p \\in Gateway_HandleChargeInst :",
        "        /\\ Gateway!HandleCharge_takeCharge(p)",
    ]
    unchanged = run[start + 3]
    assert unchanged.startswith("        /\\ UNCHANGED <<Checkout_answered, ")
    assert "Gateway_" not in unchanged
    assert "conn_charging" not in unchanged  # shared with Gateway: its own


def test_only_the_steps_the_leaf_generates_an_action_for_have_a_wrapper() -> None:
    run = payments_files()[1]
    assert "Checkout_ChargeOrder_takeOrder ==" in run
    assert "Checkout_ChargeOrder_askCharge ==" in run
    assert "Checkout_ChargeOrder_charged ==" not in run  # a decision is no action
    assert "Checkout_Refund_answer ==" in run


def test_a_step_with_no_body_has_a_wrapper_as_the_leaf_generates_it_an_action() -> None:
    convert = Step("Payments::ChargeOrder", "convertAmount", "action", None, None)
    model = replace(TOY, steps=(*TOY.steps, convert))
    run = lines(composed_files(PAYMENTS, model, READINGS, {}).run.text)
    start = run.index("Checkout_ChargeOrder_convertAmount ==")
    assert run[start + 2] == "        /\\ Checkout!ChargeOrder_convertAmount(p)"
    assert "    \\/ Checkout_ChargeOrder_convertAmount" in run


def test_the_agent_s_own_steps_of_a_leaf_are_one_wrapper() -> None:
    run = lines(payments_files()[1])
    assert "\\* @model Gateway_AgentNext Gateway::Gateway" in run
    assert "Gateway_AgentNext ==" in run
    assert "    /\\ Gateway!AgentNext" in run


def test_the_model_s_actions_the_agent_s_and_the_open_environment_make_the_next_state() -> None:
    run = lines(payments_files()[1])
    assert "Init == Checkout!Init /\\ Gateway!Init" in run
    assert "PartNext == ModelNext \\/ AgentNext" in run
    assert "Spec == Init /\\ [][PartNext \\/ EnvNext]_vars" in run
    model = run.index("ModelNext ==")
    assert run[model + 1] == "    \\/ Checkout_ChargeOrder_answer"  # the steps by name
    assert "    \\/ Gateway_HandleCharge_answer" in run[model : run.index("AgentNext ==")]
    agent = run.index("AgentNext ==")
    assert run[agent + 1 : agent + 3] == ["    \\/ Checkout_AgentNext", "    \\/ Gateway_AgentNext"]


def test_the_hold_of_each_leaf_is_held_again_under_the_real_neighbours() -> None:
    """The cfgs ask every module for `AgentKeepsGenerated`; the composition's is the leaves'."""
    run = lines(payments_files()[1])
    assert (
        "AgentKeepsGenerated == Checkout!AgentKeepsGenerated /\\ Gateway!AgentKeepsGenerated" in run
    )


def test_the_environment_stays_only_on_the_ports_no_connection_joins() -> None:
    run = payments_files()[1]
    # Checkout's two open ports and the invoices port; Gateway's only port is joined to Checkout's
    assert "Checkout_Env_paymentRequests_order ==" in run
    assert "Checkout_Env_paymentRequests_refundRequest ==" in run
    assert "Checkout_EnvTake_paymentRequests_done ==" in run
    assert "Checkout_EnvTake_invoices_amount ==" in run  # the port is conjugated: flipped
    assert "Checkout_Env_invoices_invoice ==" in run
    assert "Gateway_Env" not in run  # `Env_` and `EnvTake_`
    assert "Checkout_Env_gateway" not in run
    assert "Checkout_EnvTake_gateway" not in run
    assert run.count("    \\/ Checkout_Env") == 5  # the three `Env` and two `EnvTake` of the leaf


def test_a_composition_with_no_open_port_has_no_environment() -> None:
    both = composed_files(BOOKSHOP, TOY, READINGS).run.text
    assert "EnvNext == FALSE" not in both  # Checkout's paymentRequests is still open
    closed = replace(
        TOY,
        joinings=TOY.joinings,
        ports=tuple(p for p in TOY.ports if "paymentRequests" not in p.port),
    )
    assert "EnvNext == FALSE" in composed_files(BOOKSHOP, closed, READINGS).run.text


def test_a_port_joined_by_a_connection_of_the_composition_keeps_no_environment() -> None:
    run = composed_files(BOOKSHOP, TOY, READINGS).run.text
    assert "Checkout_Env_invoices_invoice ==" not in run  # joined to Billing by invoicing
    assert "Billing_EnvTake_invoices_invoice ==" not in run
    assert "Checkout_Env_paymentRequests_order ==" in run


def test_each_leaf_bound_is_a_bound_of_the_composition() -> None:
    run = lines(payments_files()[1])
    assert "Bound_Checkout_ChargeOrderInst == Bounds_Checkout!Bound_ChargeOrderInst" in run
    assert "Bound_Gateway_MaxAttempts == Bounds_Gateway!Bound_MaxAttempts" in run
    assert not any(line.startswith("Bound_Req") for line in run)  # the stub's, shared


def test_a_bound_is_read_through_an_instance_that_names_no_constant_of_the_composition() -> None:
    """A bound read through the leaf's own instance would be defined by the very constant the cfg
    gives it (`Checkout_ChargeOrderInst <- Bound_Checkout_ChargeOrderInst`), which TLC cannot
    evaluate (a stack overflow, seen on a real run). So the leaf's `Fill` is instantiated a second
    time with every one of its names given the empty set."""
    system = lines(payments_files()[0])
    start = system.index("Bounds_Gateway == INSTANCE GatewayFill WITH")
    block: list[str] = []
    for line in system[start + 1 :]:
        if not line.startswith("    "):
            break
        block.append(line.strip())
    assert all(item.removesuffix(",").endswith(" <- {}") for item in block)
    names = {item.split(" <- ")[0] for item in block}
    assert names == {
        "Req",
        "HandleChargeInst",
        "MaxAttempts",
        "Retryable",
        "NonRetryable",
        "ErrorLimit",
        "LostLimit",
        "step_HandleCharge",
        "cur_HandleCharge",
        "attr_HandleCharge_ok",
        "ch_charges_charge",
        "ch_charges_ok",
        "env_charges",
        "attempt",
        "phase",
        "ledger",
        "errors",
        "lost",
    }
    assert not block[-1].endswith(",")


def test_a_leaf_with_no_fill_module_read_cannot_be_composed() -> None:
    no_fill = {k: v for k, v in READINGS.items() if k != "GatewayFill"}
    with pytest.raises(ValueError, match="GatewayFill"):
        composed_files(PAYMENTS, TOY, no_fill)


def test_code_bounds_the_compositions_requests_to_one_and_the_stub_bounds_nothing() -> None:
    system, _, stub = payments_files()
    assert 'Bound_Req == {"r1"}' in lines(system)
    assert not any(line.startswith("Bound_") for line in lines(stub))


def test_a_leaf_property_is_aliased_with_the_leaf_s_ties() -> None:
    props = {
        "Gateway": (
            LeafProperty(
                "AtMostOneTakePerRequest",
                (GATEWAY,),
                requirement="BookshopRequirements::oneCharge",
            ),
            LeafProperty(
                "OkMeansTaken",
                (f"{GATEWAY}::handleCharge", GATEWAY),
                unstated='nobody says it; "ok" is only sent once taken',
                says="A charge is taken once.",
            ),
        ),
    }
    run = lines(composed_files(PAYMENTS, TOY, READINGS, props).run.text)
    start = run.index("Gateway_AtMostOneTakePerRequest == Gateway!AtMostOneTakePerRequest")
    assert run[start - 2 : start] == [
        f"\\* @model Gateway_AtMostOneTakePerRequest {GATEWAY}",
        "\\* @requirement Gateway_AtMostOneTakePerRequest BookshopRequirements::oneCharge",
    ]
    other = run.index("Gateway_OkMeansTaken == Gateway!OkMeansTaken")
    assert run[other - 4 : other] == [
        f"\\* @model Gateway_OkMeansTaken {GATEWAY}::handleCharge",
        f"\\* @model Gateway_OkMeansTaken {GATEWAY}",
        '\\* @unstated Gateway_OkMeansTaken "nobody says it; \\"ok\\" is only sent once taken"',
        '\\* @says Gateway_OkMeansTaken "A charge is taken once."',
    ]


def test_no_property_is_aliased_unless_the_caller_gives_it() -> None:
    run = payments_files()[1]
    assert "Gateway!AtMostOne" not in run


def test_the_same_facts_give_the_same_text_whatever_the_order_of_the_readings() -> None:
    forward = composed_files(BOOKSHOP, TOY, READINGS)
    reversed_readings = dict(reversed(list(READINGS.items())))
    assert composed_files(BOOKSHOP, TOY, reversed_readings) == forward
    assert composed_files(BOOKSHOP, TOY, READINGS) == forward


def test_the_same_facts_give_the_same_text_whatever_the_order_they_come_in() -> None:
    every_fact_reversed = replace(
        TOY,
        **{
            name: tuple(reversed(cast(tuple[object, ...], value)))
            for name, value in vars(TOY).items()
            if isinstance(value, tuple)
        },
    )
    for part in (BOOKSHOP, PAYMENTS):
        assert composed_files(part, every_fact_reversed, READINGS) == composed_files(
            part, TOY, READINGS
        ), part


def test_the_files_name_the_realizations_of_the_part() -> None:
    system, run, _ = payments_files()
    assert "\\* @files PaymentsSystem services/payments/**" in lines(system)
    assert "\\* @files Payments services/payments/**" in lines(run)
    assert f"\\* @model PaymentsSystem {PAYMENTS}" in lines(system)
    assert f"\\* @model Payments {PAYMENTS}" in lines(run)


def test_a_leaf_with_no_reading_has_no_specification_and_is_left_out() -> None:
    no_billing = {k: v for k, v in READINGS.items() if not k.startswith("Billing")}
    files = composed_files(BOOKSHOP, TOY, no_billing)
    assert "Billing" not in files.system.text
    # invoicing joined Checkout's port to Billing's, which is not there: Checkout's stays open
    assert "Checkout_Env_invoices_invoice ==" in files.run.text
    assert "conn_invoicing" not in files.system.text


def test_a_leaf_is_no_composition() -> None:
    with pytest.raises(ValueError, match="Billing::Billing"):
        composed_files(BILLING, TOY, READINGS)


def test_a_definition_that_is_no_part_is_no_composition() -> None:
    with pytest.raises(ValueError, match="Billing::InvoicePort"):
        composed_files("Billing::InvoicePort", TOY, READINGS)


# --- what the composition cannot follow ----------------------------------------------------------


def test_a_part_the_composition_can_follow_has_every_form_followed() -> None:
    assert not_followed(BOOKSHOP, TOY) == ()
    assert not_followed(PAYMENTS, TOY) == ()


def test_a_leaf_definition_used_by_two_pieces_is_not_followed_and_says_why() -> None:
    # rulings R30: the specification turn cannot change the structure, so it is a reason for a
    # finding, never a problem of the turn
    twice = replace(
        TOY,
        elements=(*TOY.elements, element(f"{BOOKSHOP}::billing2", "part", BOOKSHOP_FILE)),
        references=(*TOY.references, (f"{BOOKSHOP}::billing2", BILLING)),
    )
    (reason,) = not_followed(BOOKSHOP, twice)
    assert reason.where == BILLING
    assert "two pieces" in reason.reason
    assert "not specified" in reason.reason
    assert "@nothing" not in reason.reason
    with pytest.raises(ValueError, match="Billing::Billing"):
        composed_files(BOOKSHOP, twice, READINGS)


def test_a_leaf_port_joined_by_two_connections_is_not_followed() -> None:
    again = replace(
        TOY,
        elements=(*TOY.elements, element(f"{BOOKSHOP}::again", "connection", BOOKSHOP_FILE)),
        joinings=(
            *TOY.joinings,
            Joining(
                f"{BOOKSHOP}::again",
                "connection",
                BOOKSHOP_FILE,
                BOOKSHOP,
                (PAYMENTS, BILLING),
                None,
                (f"{PAYMENTS}::invoices", f"{BILLING}::invoices"),
            ),
        ),
    )
    reasons = not_followed(BOOKSHOP, again)
    assert {r.where for r in reasons} == {f"{BILLING}::invoices", f"{CHECKOUT}::invoices"}
    assert all("not specified" in r.reason for r in reasons)


def test_two_connections_of_one_name_are_not_followed() -> None:
    clash = replace(
        TOY,
        joinings=(
            *TOY.joinings,
            Joining(
                f"{BOOKSHOP}::charging",
                "connection",
                BOOKSHOP_FILE,
                BOOKSHOP,
                (None, None),
                None,
                (f"{PAYMENTS}::paymentRequests", f"{BILLING}::invoices"),
            ),
        ),
    )
    reasons = not_followed(BOOKSHOP, clash)
    assert any(f"{BOOKSHOP}::charging" == r.where and "charging" in r.reason for r in reasons)


# A part with pieces that performs an action itself (rulings R40): its own actions are one more
# instance in its composition and in every composition above it, of the module the skeleton writes
# for them (`<N>Own`), at the part's own ports

AUDIT = "Payments::Audit"
OWN = (
    ("gateway", f"{PAYMENTS}::cards"),
    ("invoices", f"{PAYMENTS}::invoices"),
    ("paymentRequests", f"{PAYMENTS}::paymentRequests"),
)


def payments_performing(facts: ModelFacts = TOY) -> ModelFacts:
    """The toy with Payments performing ChargeOrder and Refund itself, as the real run of
    2026-11-30 (`toy-4`) cut it: Checkout performs nothing, Payments asks Gateway through its own
    port `cards`, joined to `gateway.charges` by `charging`, and Billing through its own
    `invoices`."""
    charging = next(j for j in facts.joinings if j.qualified_name == f"{PAYMENTS}::charging")
    return replace(
        facts,
        elements=(*facts.elements, element(f"{PAYMENTS}::cards", "port", PAYMENTS_FILE)),
        ports=(*facts.ports, PortTyping(f"{PAYMENTS}::cards", "Gateway::ChargePort", True)),
        joinings=tuple(
            replace(j, ends=(None, GATEWAY), ports=(f"{PAYMENTS}::cards", f"{GATEWAY}::charges"))
            if j is charging
            else j
            for j in facts.joinings
        ),
        binds=tuple(b for b in facts.binds if b.owner != PAYMENTS),
        performs=(
            *(p for p in facts.performs if p.performer != CHECKOUT),
            Perform(PAYMENTS, f"{PAYMENTS}::chargeOrder", "Payments::ChargeOrder", OWN),
            Perform(PAYMENTS, f"{PAYMENTS}::refund", "Payments::Refund", (OWN[0], OWN[2])),
        ),
    )


OWN_READINGS = leaf_readings(
    "PaymentsOwn",
    ("ChargeOrderInst", "RefundInst"),
    (
        "step_ChargeOrder",
        "cur_ChargeOrder",
        "step_Refund",
        "cur_Refund",
        "ch_cards_charge",
        "ch_cards_ok",
        "ch_invoices_amount",
        "ch_invoices_invoice",
        "ch_paymentRequests_order",
        "ch_paymentRequests_refundRequest",
        "ch_paymentRequests_done",
        "env_invoices_invoice",
        "env_paymentRequests_order",
        "env_paymentRequests_refundRequest",
        "env_cards_ok",
    ),
    agent_variables=("answered",),
)
PERFORMING_READINGS = {**BILLING_READINGS, **GATEWAY_READINGS, **OWN_READINGS}


def test_a_part_with_pieces_that_performs_is_one_more_instance_in_its_composition() -> None:
    files = composed_files(PAYMENTS, payments_performing(), PERFORMING_READINGS, {})
    system, run = lines(files.system.text), files.run.text

    assert "PaymentsOwn == INSTANCE PaymentsOwn WITH" in system
    assert "    step_ChargeOrder <- PaymentsOwn_step_ChargeOrder," in system
    assert "\\* @model PaymentsOwn_ChargeOrder_takeOrder Payments::ChargeOrder::takeOrder" in run
    assert "        /\\ PaymentsOwn!ChargeOrder_takeOrder(p)" in run
    assert "PaymentsOwn!Init" in next(line for line in lines(run) if line.startswith("Init =="))
    assert "    \\/ PaymentsOwn_AgentNext" in run


def test_a_connection_from_the_parts_own_port_joins_its_own_instance_to_the_piece() -> None:
    facts = payments_performing()

    assert joined_ports(PAYMENTS, facts) == (
        JoinedPort(
            f"{PAYMENTS}::charging",
            (LeafPort(PAYMENTS, f"{PAYMENTS}::cards"), LeafPort(GATEWAY, f"{GATEWAY}::charges")),
        ),
    )
    system = lines(composed_files(PAYMENTS, facts, PERFORMING_READINGS, {}).system.text)
    assert "    ch_cards_charge <- conn_charging_charge," in system
    assert "    ch_charges_charge <- conn_charging_charge," in system


def test_a_connection_above_reaches_the_parts_own_port_it_performs_at() -> None:
    joined = {j.connection: j for j in joined_ports(BOOKSHOP, payments_performing())}

    assert joined[f"{BOOKSHOP}::invoicing"].ends == (
        LeafPort(PAYMENTS, f"{PAYMENTS}::invoices"),
        LeafPort(BILLING, f"{BILLING}::invoices"),
    )


def test_the_parts_own_port_no_connection_joins_is_open_to_the_environment_once() -> None:
    run = composed_files(PAYMENTS, payments_performing(), PERFORMING_READINGS, {}).run.text

    assert run.count("PaymentsOwn_Env_paymentRequests_order ==") == 1
    assert "PaymentsOwn_Env_cards_ok ==" not in run  # joined to Gateway


def test_a_parts_own_actions_not_followed_are_left_out_with_why() -> None:
    facts = payments_performing()
    facts = replace(
        facts, steps=(*facts.steps, Step("Payments::ChargeOrder", "together", "fork", None, None))
    )

    (found,) = left_out(PAYMENTS, facts)

    assert found.where == PAYMENTS
    assert found.reason.startswith(
        f"{PAYMENTS}'s own actions (Payments::ChargeOrder, Payments::Refund) are not specified: "
    )
    assert "Payments::ChargeOrder::together is a fork" in found.reason
    assert [f.where for f in left_out(BOOKSHOP, facts)] == [BOOKSHOP]


def performing_at_a_bound_port() -> ModelFacts:
    """Payments performing at `paymentRequests` while a `bind` joins that port to Checkout's too,
    as the toy's model with H1's `Audit` has it."""
    facts = payments_performing()
    bound = Bind(
        PAYMENTS, PAYMENTS_FILE, (f"{CHECKOUT}::paymentRequests", f"{PAYMENTS}::paymentRequests")
    )
    return replace(facts, binds=(*facts.binds, bound))


def test_own_actions_at_a_port_bound_to_a_piece_too_are_left_out_with_why() -> None:
    facts = performing_at_a_bound_port()

    (found,) = left_out(PAYMENTS, facts)

    assert found.where == PAYMENTS
    assert found.reason.startswith(
        f"{PAYMENTS}'s own actions (Payments::ChargeOrder, Payments::Refund) are not specified: "
    )
    assert "is bound to Payments::Checkout::paymentRequests too" in found.reason
    assert [f.where for f in left_out(BOOKSHOP, facts)] == [BOOKSHOP]


def test_a_composition_whose_own_actions_are_left_out_is_still_written_from_its_leaves() -> None:
    # the port the part performs at is followed through its bind to the piece, as before the
    # part's own actions were followed (rulings R40)
    facts = performing_at_a_bound_port()

    assert not_followed(PAYMENTS, facts) == ()
    assert not_followed(BOOKSHOP, facts) == ()
    system = composed_files(PAYMENTS, facts, PERFORMING_READINGS, {}).system.text
    assert "PaymentsOwn" not in system
    assert "Gateway == INSTANCE Gateway WITH" in system
