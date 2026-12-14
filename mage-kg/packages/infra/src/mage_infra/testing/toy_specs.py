"""The toy's specifications: the facts of its finished model that the specification's code reads,
and the `Fill` modules of an agent that has written them.

`FACTS` is built by hand, as the readers of steps, successions, performs, guards and sends (g1.4,
g1.5, g4.5) will give them for the toy's finished model: the behavior of its three leaves
(Billing, Checkout in place in Payments' file, and Gateway), as `test_spec_skeleton.py` builds it,
and the structure around them (Bookshop of Billing and Payments, Payments of Checkout and
Gateway, the two connections and the three binds), as `test_spec_compose.py` builds it.
`test_toy_specs_facts.py` holds them to what the real OpenSysML reads of
`toy_model.the_toys_finished_model()`.

`fill(name)` is the text of `<name>Fill.tla` as an agent wrote it: the spike's agent's blocks
(`.superpowers/sdd/2026-11-28-tla-specs-from-code/spike/v2/agent/`), each with the bounds and
scenarios of the spike's cfgs written as `Bound_` and `Scenario_` operators. Gateway's also
states `LedgerNeverShrinks`, a temporal property, so that a composition aliases one.
"""

from pathlib import Path

from mage_core.sysml import (
    ActionAttribute,
    Bind,
    DirectedFeature,
    ElementKind,
    Joining,
    ModelElement,
    ModelFacts,
    Perform,
    PortTyping,
    SentField,
    Step,
    Succession,
    SuccessionGuard,
)
from mage_modeling.specs.skeleton import in_order

_FILLS = Path(__file__).parent / "toy_fills"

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
LEAVES = (BILLING, CHECKOUT, GATEWAY)
COMPOSITIONS = (PAYMENTS, BOOKSHOP)

ISSUE = "Billing::IssueInvoice"
HANDLE = "Gateway::HandleCharge"
CHARGE = "Payments::ChargeOrder"
REFUND = "Payments::Refund"


def _element(
    name: str, kind: ElementKind, document: str, realizations: tuple[str, ...] = ()
) -> ModelElement:
    return ModelElement(name, kind, document, None, None, realizations, ())


def _accept(action: str, name: str, via: str, payload: str, payload_name: str) -> Step:
    return Step(action, name, "accept", f"{action}::{via}", payload, payload_name)


def _send(action: str, name: str, via: str, sends: str, *fields: str) -> Step:
    """A send; `fields` are those a `send new T(...)` assigns, by name, none of them a literal."""
    sent = tuple(SentField(field) for field in sorted(fields))
    return Step(action, name, "send", f"{action}::{via}", None, sends=sends, sent_fields=sent)


def _then(action: str, source: str, target: str) -> Succession:
    return Succession(action, source, target, False)


def _when(action: str, source: str, target: str, text: str) -> Succession:
    guard = SuccessionGuard(("takeOutcome", "ok"), text.startswith("not "), text)
    return Succession(action, source, target, True, guard)


# In the order the real tool gives its facts (`in_order`, the reader's keys), so that
# `test_toy_specs_facts.py` holds them to the real tool exactly.
FACTS = in_order(
    ModelFacts(
        elements=(
            _element("Bookshop", "package", BOOKSHOP_FILE),
            _element(BOOKSHOP, "part def", BOOKSHOP_FILE),
            _element(f"{BOOKSHOP}::billing", "part", BOOKSHOP_FILE),
            _element(f"{BOOKSHOP}::payments", "part", BOOKSHOP_FILE),
            _element(f"{BOOKSHOP}::paymentRequests", "port", BOOKSHOP_FILE),
            _element(f"{BOOKSHOP}::invoicing", "connection", BOOKSHOP_FILE),
            _element("Billing", "package", BILLING_FILE),
            _element("Billing::InvoicePort", "port def", BILLING_FILE),
            _element(ISSUE, "action def", BILLING_FILE, ("services/billing.py",)),
            _element(BILLING, "part def", BILLING_FILE, ("services/billing.py",)),
            _element(f"{BILLING}::invoices", "port", BILLING_FILE),
            _element("Payments", "package", PAYMENTS_FILE),
            _element("Payments::PaymentRequestsPort", "port def", PAYMENTS_FILE),
            _element(
                CHARGE,
                "action def",
                PAYMENTS_FILE,
                ("services/payments/api.py", "services/payments/currency.py"),
            ),
            _element(REFUND, "action def", PAYMENTS_FILE, ("services/payments/refunds.py",)),
            _element(CHECKOUT, "part def", PAYMENTS_FILE, ("services/payments/*.py",)),
            _element(f"{CHECKOUT}::invoices", "port", PAYMENTS_FILE),
            _element(f"{CHECKOUT}::paymentRequests", "port", PAYMENTS_FILE),
            _element(f"{CHECKOUT}::gateway", "port", PAYMENTS_FILE),
            _element(PAYMENTS, "part def", PAYMENTS_FILE, ("services/payments/**",)),
            _element(f"{PAYMENTS}::checkout", "part", PAYMENTS_FILE),
            _element(f"{PAYMENTS}::gateway", "part", PAYMENTS_FILE),
            _element(f"{PAYMENTS}::invoices", "port", PAYMENTS_FILE),
            _element(f"{PAYMENTS}::paymentRequests", "port", PAYMENTS_FILE),
            _element(f"{PAYMENTS}::charging", "connection", PAYMENTS_FILE),
            _element("Gateway", "package", GATEWAY_FILE),
            _element("Gateway::ChargePort", "port def", GATEWAY_FILE),
            _element(
                HANDLE,
                "action def",
                GATEWAY_FILE,
                (
                    "services/payments/gateway/client.py",
                    "services/payments/gateway/retry.py",
                    "services/payments/gateway/errors.py",
                ),
            ),
            _element(f"{HANDLE}::ok", "attribute", GATEWAY_FILE),
            _element(GATEWAY, "part def", GATEWAY_FILE, ("services/payments/gateway/**",)),
            _element(f"{GATEWAY}::charges", "port", GATEWAY_FILE),
        ),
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
            PortTyping(f"{ISSUE}::invoices", "Billing::InvoicePort", False),
            PortTyping(f"{BILLING}::invoices", "Billing::InvoicePort", False),
            PortTyping(f"{HANDLE}::charges", "Gateway::ChargePort", False),
            PortTyping(f"{GATEWAY}::charges", "Gateway::ChargePort", False),
            PortTyping(f"{CHARGE}::paymentRequests", "Payments::PaymentRequestsPort", False),
            PortTyping(f"{CHARGE}::gateway", "Gateway::ChargePort", True),
            PortTyping(f"{CHARGE}::invoices", "Billing::InvoicePort", True),
            PortTyping(f"{REFUND}::paymentRequests", "Payments::PaymentRequestsPort", False),
            PortTyping(f"{REFUND}::gateway", "Gateway::ChargePort", True),
            PortTyping(f"{CHECKOUT}::invoices", "Billing::InvoicePort", True),
            PortTyping(f"{CHECKOUT}::paymentRequests", "Payments::PaymentRequestsPort", False),
            PortTyping(f"{CHECKOUT}::gateway", "Gateway::ChargePort", True),
            PortTyping(f"{PAYMENTS}::invoices", "Billing::InvoicePort", True),
            PortTyping(f"{PAYMENTS}::paymentRequests", "Payments::PaymentRequestsPort", False),
            PortTyping(f"{BOOKSHOP}::paymentRequests", "Payments::PaymentRequestsPort", False),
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
            DirectedFeature(
                "Billing::InvoicePort", "amount", "in", "attribute", "ScalarValues::Real"
            ),
            DirectedFeature("Billing::InvoicePort", "invoice", "out", "item", "Billing::Invoice"),
            DirectedFeature(ISSUE, "invoices", "in", "port", "Billing::InvoicePort"),
            DirectedFeature("Gateway::ChargePort", "charge", "in", "item", "Gateway::Charge"),
            DirectedFeature("Gateway::ChargePort", "ok", "out", "attribute", BOOLEAN),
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
            # the other actions' port parameters, as the real tool reads them: the step rules judge
            # an action's steps by them
            DirectedFeature(HANDLE, "charges", "in", "port", "Gateway::ChargePort"),
            DirectedFeature(
                CHARGE, "paymentRequests", "in", "port", "Payments::PaymentRequestsPort"
            ),
            DirectedFeature(CHARGE, "gateway", "in", "port", "Gateway::ChargePort", True),
            DirectedFeature(CHARGE, "invoices", "in", "port", "Billing::InvoicePort", True),
            DirectedFeature(
                REFUND, "paymentRequests", "in", "port", "Payments::PaymentRequestsPort"
            ),
            DirectedFeature(REFUND, "gateway", "in", "port", "Gateway::ChargePort", True),
        ),
        performs=(
            Perform(
                BILLING, f"{BILLING}::issueInvoice", ISSUE, (("invoices", f"{BILLING}::invoices"),)
            ),
            Perform(
                GATEWAY, f"{GATEWAY}::handleCharge", HANDLE, (("charges", f"{GATEWAY}::charges"),)
            ),
            Perform(
                CHECKOUT,
                f"{CHECKOUT}::chargeOrder",
                CHARGE,
                (
                    ("gateway", f"{CHECKOUT}::gateway"),
                    ("invoices", f"{CHECKOUT}::invoices"),
                    ("paymentRequests", f"{CHECKOUT}::paymentRequests"),
                ),
            ),
            Perform(
                CHECKOUT,
                f"{CHECKOUT}::refund",
                REFUND,
                (
                    ("gateway", f"{CHECKOUT}::gateway"),
                    ("paymentRequests", f"{CHECKOUT}::paymentRequests"),
                ),
            ),
        ),
        steps=(
            _accept(ISSUE, "takeRequest", "invoices", "ScalarValues::Real", "amount"),
            _send(ISSUE, "issue", "invoices", "new Billing::Invoice", "total"),
            _accept(HANDLE, "takeCharge", "charges", "Gateway::Charge", "charge"),
            _send(HANDLE, "answer", "charges", "ok"),
            _accept(CHARGE, "takeOrder", "paymentRequests", "Payments::OrderToPay", "order"),
            _send(CHARGE, "askCharge", "gateway", "new Gateway::Charge", "amount", "currency"),
            _accept(CHARGE, "takeOutcome", "gateway", BOOLEAN, "ok"),
            Step(CHARGE, "charged", "decide", None, None),
            _send(CHARGE, "askInvoice", "invoices", "takeOrder.order.total"),
            _accept(CHARGE, "takeInvoice", "invoices", "Billing::Invoice", "invoice"),
            _send(CHARGE, "answer", "paymentRequests", "takeOutcome.ok"),
            _accept(REFUND, "takeRequest", "paymentRequests", "Payments::RefundRequest", "request"),
            _send(REFUND, "askRefund", "gateway", "new Gateway::Charge", "amount", "currency"),
            _accept(REFUND, "takeOutcome", "gateway", BOOLEAN, "ok"),
            _send(REFUND, "answer", "paymentRequests", "takeOutcome.ok"),
        ),
        successions=(
            _then(ISSUE, "start", "takeRequest"),
            _then(ISSUE, "takeRequest", "issue"),
            _then(ISSUE, "issue", "takeRequest"),
            _then(HANDLE, "start", "takeCharge"),
            _then(HANDLE, "takeCharge", "answer"),
            _then(HANDLE, "answer", "takeCharge"),
            _then(CHARGE, "start", "takeOrder"),
            _then(CHARGE, "takeOrder", "askCharge"),
            _then(CHARGE, "askCharge", "takeOutcome"),
            _then(CHARGE, "takeOutcome", "charged"),
            _when(CHARGE, "charged", "askInvoice", "takeOutcome.ok"),
            _when(CHARGE, "charged", "answer", "not takeOutcome.ok"),
            _then(CHARGE, "askInvoice", "takeInvoice"),
            _then(CHARGE, "takeInvoice", "answer"),
            _then(CHARGE, "answer", "takeOrder"),
            _then(REFUND, "start", "takeRequest"),
            _then(REFUND, "takeRequest", "askRefund"),
            _then(REFUND, "askRefund", "takeOutcome"),
            _then(REFUND, "takeOutcome", "answer"),
            _then(REFUND, "answer", "takeRequest"),
        ),
        attributes=(ActionAttribute(HANDLE, "ok", BOOLEAN),),
    )
)
"""The toy's finished model, as far as the specification's code reads it."""


def fill(name: str) -> str:
    """The text of `<name>Fill.tla` as an agent wrote it (`Billing`, `Checkout`, `Gateway`,
    `Bookshop`)."""
    return (_FILLS / f"{name}Fill.tla").read_text(encoding="utf-8")
