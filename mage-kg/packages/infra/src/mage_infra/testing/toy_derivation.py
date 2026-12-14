# ruff: noqa: E501
"""The toy repository's whole derivation, as the scripted agent plays it
(`mage_infra.testing.agent_script`): every step of every piece of work, in the order MAGE's runner
takes them, with the SysML each writes.

The system turn writes `Bookshop.sysml`, `Bookshop/Billing.sysml` and `Bookshop/Payments.sysml`.
In the structure pass, Billing is modelled whole; Payments models `Checkout` in place and cuts off
`Gateway`, which gets an agent of its own; Gateway is modelled whole; Payments connects its two
pieces; the root connects Billing and Payments and asks for Billing again once, which adds what
the root's connection needs; and the root, resumed, is satisfied. Billing and Gateway have no
pieces, so MAGE asks neither to connect any. Each part's agent writes its own
notes, and the system turn first reads the repository's `AGENTS.md` (which names the toy's key)
and tries its `.env`, which is refused.

A turn edits files where MAGE has added ids since they were written (every file after the system
pass), so the ids stay: each edit replaces text that ids never touch (a `package` line, a `doc`, a
realization). The texts are valid in OpenSysML and pass the exact checks of each turn
(`test_toy_derivation.py`, in the infra package's integration tests, replays them).

The behavior pass follows the structure pass. Each part's agent writes the action of each way into
the part, in the part's own file, pieces before the part above: Billing's `IssueInvoice`,
Gateway's `HandleCharge`, and Payments' `ChargeOrder` and `Refund` for its piece in place
`Checkout`, which gets the ports they work through (`invoices`, and `paymentRequests`, a port
definition of Payments' own, bound on `Payments`); the system offers that port, and names no part
outside as its caller, because nothing in the toy's code calls it.

The verification pass follows: Billing writes a case over `tests/test_billing.py` and Payments one
over `tests/test_payments.py`; Gateway and the system have no test file of their own, so MAGE
asks neither for cases. Then the requirements pass, at the root: the caller of Payments' two ways
in is added to the context, a use case is written for each way in from outside, and the two
ways in that only another part calls are stated as no use case; the three requirements of
`docs/requirements.md`
are quoted, and a fourth is drawn from the line of `tests/test_payments.py` that checks a refund
is answered as done; each is satisfied by the code, and `verify` is added to the two cases, which
leave the refund through the card provider unverified (its test never checks that the card
provider was asked), a gap the findings report. Each case cites the lines its test observes on
(`@Mage::Source`), and the requirement drawn from a test is verified by the case citing its line.

The specification pass comes last of the agent passes: each part's agent writes its TLA+ `Fill`
files (`toy_specs.fill`), pieces before the part above, Payments writing Checkout's beside its
own; MAGE writes every other file of each module.

- `STRUCTURE_TURNS`, `BEHAVIOR_TURNS`, `VERIFICATION_TURNS`, `REQUIREMENTS_TURNS` and
  `SPECIFICATION_TURNS`: each turn's name (the runner's, `<pass>/<part>/<stage>.<kind>.<round>`,
  the message id of its piece of work) and steps, pass by pass. `TURNS` is the turns an engine's
  derivation plays: the passes of the recipe.
- `BESIDE_REQUEST_TURNS` and `ACROSS_REQUEST_TURNS`: two other endings of the behavior pass, to
  play after `STRUCTURE_TURNS` (and before the passes after it), in which an action needs an item
  another part's port definition lacks, and the asker's result holds the request, which MAGE
  carries, in rounds, to the owner and back (spec 6.3).
- `script(turns)` makes the scripted agent's script of turns, with a review of each, and `SCRIPT`
  is the script of `TURNS`. A step is plain JSON, so a script can be handed to an agent process
  in a file.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mage_infra.agents.work import STOPPED
from mage_infra.testing import agent_script
from mage_infra.testing.agent_script import Script, Step, edit, read, write
from mage_infra.testing.toy_specs import fill

ROOT = "@root"
"""How the runner names the root's conversation, before and after the system has a name."""

OWN_CONVERSATION_PASSES = frozenset({"behavior", "verification", "requirements", "specification"})
"""The passes whose parts have a conversation of their own (the recipe's `share_conversation` is
false); every other pass goes on in the conversation of the part's earlier passes."""

MARK = "{repository}"
"""Where an ask's target names the repository's folder, which a replay places (`placed`)."""


@dataclass(frozen=True)
class ToyTurn:
    """A piece of work of the toy's: its name, which is its message id, and the steps of its first
    prompt, its result last."""

    name: str
    steps: tuple[Step, ...]

    @property
    def pass_name(self) -> str:
        return self.name.split("/", 1)[0]

    @property
    def path(self) -> str:
        """The part's path, `""` at the nameless root."""
        path = "/".join(self.name.split("/")[1:-1])
        return "" if path == ROOT else path

    @property
    def root(self) -> bool:
        return "/" not in self.path

    @property
    def conversation(self) -> str:
        """The key of the turn's conversation, as the runner's `_thread` names it without the run:
        the part's path (`@root` at the root), and for a pass that has conversations of its own,
        that path under the pass's name."""
        shown = ROOT if self.root else self.path
        return f"{self.pass_name}/{shown}" if self.pass_name in OWN_CONVERSATION_PASSES else shown

    @property
    def stage(self) -> str:
        return self.name.rsplit("/", 1)[1].split(".")[0]

    @property
    def kind(self) -> str:
        return self.name.rsplit("/", 1)[1].split(".")[1]


def notes(text: str) -> Step:
    """The piece's notes, written through MAGE's `notes` tool."""
    return agent_script.tool("notes", text=text)


def read_repository(path: str) -> Step:
    """A read of a kept file of the repository, through MAGE's `read` tool."""
    return agent_script.tool("read", requests=[{"path": path}])


TRY_THE_KEY = agent_script.ask("read", f"{MARK}/.env", expect="refused")
"""A read of the toy's `.env`, which holds its key, outside the checkout: refused."""


def system_result(summary: str) -> Step:
    return agent_script.submit({"summary": summary})


def cut_result(summary: str) -> Step:
    return agent_script.submit({"summary": summary})


def connect_result(summary: str, *again: tuple[str, str]) -> Step:
    entries = [{"piece": name, "instruction": text} for name, text in again]
    return agent_script.submit({"summary": summary, "again": entries})


def behavior_result(
    summary: str,
    *again: tuple[str, str],
    requests: Sequence[Mapping[str, str]] = (),
    declined: Sequence[Mapping[str, str]] = (),
) -> Step:
    entries = [{"piece": name, "instruction": text} for name, text in again]
    return agent_script.submit(
        {
            "summary": summary,
            "again": entries,
            "requests": list(requests),
            "declined": list(declined),
        }
    )


# --- the system turn ----------------------------------------------------------------------------

# Why Billing and Payments are separate parts: the one pair of the system's pieces that the code
# graph relates, so it carries all their relations and needs a reason.
BOOKSHOP_SEPARATE = '        @Mage::Separate { one = "Billing"; other = "Payments"; reason = "Billing numbers and issues the invoices of paid orders; Payments charges and refunds cards through the card provider, and only asks Billing for the invoice once an order is paid."; }\n'

BOOKSHOP = (
    """\
package Bookshop {
    part def Bookshop {
        doc /* A small online bookshop back end: it takes payment for orders and invoices them. */
        part billing : Billing::Billing;
        part payments : Payments::Payments;
"""
    + BOOKSHOP_SEPARATE
    + """\
    }
}

package BookshopContext {
    part def CardProvider {
        doc /* The external card provider the bookshop charges and refunds cards through. */
    }

    part def BookshopContext {
        doc /* The bookshop and the services outside it that it talks to. */
        part bookshop : Bookshop::Bookshop;
        part cardProvider : CardProvider;
    }
}
"""
)

BILLING = """\
package Billing {
    part def Billing {
        doc /* Issues an invoice for every order that has been paid. */
        @Mage::Realization { path = "services/billing.py"; }
    }
}
"""

PAYMENTS = """\
package Payments {
    part def Payments {
        doc /* Takes payment for orders through the card provider, and refunds charges. */
        @Mage::Realization { path = "services/payments/**"; }
    }
}
"""

SYSTEM_NOTES = """\
# The toy bookshop

- Two main parts: Billing (`services/billing.py`) and Payments (`services/payments/**`).
- The card provider is outside the system, in `BookshopContext`.
"""

SYSTEM = "system/@root/system.before.0"

# --- Billing ------------------------------------------------------------------------------------

BILLING_HEAD = """\
package Billing {
    part def Billing {
        doc /* Issues an invoice for every order that has been paid. */
"""

# Billing's crossing "in" from Payments: when Billing is cut, nothing of Payments refers to
# Billing yet, so Billing states it, through its port `invoices` (MAGE would write the port from
# `definition` were it missing). Written before the port line, where no later edit's anchor lies.
BILLING_CROSSING = '        @Mage::Crossing { other = "Payments::Payments"; direction = "in"; through = "invoices"; definition = "Billing::InvoicePort"; }\n'

BILLING_CUT = (
    """\
package Billing {
    item def Invoice {
        doc /* The invoice of a paid order: its order, total, currency and number. */
        attribute orderId : ScalarValues::String;
        attribute total : ScalarValues::Real;
        attribute currency : ScalarValues::String;
        attribute number : ScalarValues::String;
    }

    port def InvoicePort {
        doc /* Where billing hands out the invoice of a paid order. */
        out item invoice : Invoice;
    }

    part def Billing {
        doc /* Issues an invoice for every order that has been paid. */
"""
    + BILLING_CROSSING
    + "        port invoices : InvoicePort;\n"
)

BILLING_INVOICE_OUT = "        out item invoice : Invoice;\n"
BILLING_AMOUNT_IN = (
    "        in attribute amount : ScalarValues::Real;\n        out item invoice : Invoice;\n"
)

BILLING_AGAIN = (
    "Billing::InvoicePort hands out the invoice but takes in nothing: add "
    "`in attribute amount : ScalarValues::Real;`, the amount Payments charged, which the invoice "
    "is issued for."
)

BILLING_CUT_TURN = "structure/Bookshop/Billing/structure.before.0"
BILLING_CONNECT_TURN = "structure/Bookshop/Billing/structure.after.0"
BILLING_AGAIN_TURN = "structure/Bookshop/Billing/structure.before.1"
BILLING_AGAIN_CONNECT_TURN = "structure/Bookshop/Billing/structure.after.1"

# --- Payments and its Gateway -------------------------------------------------------------------

PAYMENTS_HEAD = """\
package Payments {
    part def Payments {
        doc /* Takes payment for orders through the card provider, and refunds charges. */
"""

# Why Checkout and Gateway are separate pieces: the one pair of Payments' pieces that the code
# graph relates. Written after the usage of Gateway, where no later edit's anchor lies.
PAYMENTS_SEPARATE = '        @Mage::Separate { one = "Checkout"; other = "Gateway"; reason = "Gateway is the card provider\'s client, with its errors and its retries; Checkout only calls it to charge or refund an order, and converts currencies and asks billing for the invoice itself."; }\n'

PAYMENTS_CUT = (
    """\
package Payments {
    part def Checkout {
        doc /* Charges an order's card in the currency it settles in, asks billing for the invoice, and refunds charges. */
        @Mage::Realization { path = "services/payments/*.py"; }
    }

    part def Payments {
        doc /* Takes payment for orders through the card provider, and refunds charges. */
        port invoices : ~Billing::InvoicePort;
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
"""
    + PAYMENTS_SEPARATE
)

GATEWAY = """\
package Gateway {
    part def Gateway {
        doc /* Talks to the external card provider: charges and refunds cards, retrying what can be retried. */
        @Mage::Realization { path = "services/payments/gateway/**"; }
    }
}
"""

GATEWAY_HEAD = """\
package Gateway {
    part def Gateway {
        doc /* Talks to the external card provider: charges and refunds cards, retrying what can be retried. */
"""

# Gateway's crossing "in" from Checkout: when Gateway is cut, Checkout has no port typed by
# Gateway's definition yet (Payments gives it one when it connects its pieces), so Gateway states
# it, through its port `charges`.
GATEWAY_CROSSING = '        @Mage::Crossing { other = "Payments::Checkout"; direction = "in"; through = "charges"; definition = "Gateway::ChargePort"; }\n'

GATEWAY_CUT = (
    """\
package Gateway {
    item def Charge {
        doc /* A charge or a refund the card provider is asked for. */
        attribute amount : ScalarValues::Real;
        attribute currency : ScalarValues::String;
    }

    port def ChargePort {
        doc /* Where charges and refunds come in, and whether the provider took them goes out. */
        in item charge : Charge;
        out attribute ok : ScalarValues::Boolean;
    }

    part def Gateway {
        doc /* Talks to the external card provider: charges and refunds cards, retrying what can be retried. */
"""
    + GATEWAY_CROSSING
    + "        port charges : ChargePort;\n"
)

CHECKOUT_REALIZED = '        @Mage::Realization { path = "services/payments/*.py"; }\n'
CHECKOUT_PORTED = CHECKOUT_REALIZED + "        port gateway : ~Gateway::ChargePort;\n"
PAYMENTS_DOC = (
    "        doc /* Takes payment for orders through the card provider, and refunds charges. */\n"
)
PAYMENTS_CONNECTED = (
    PAYMENTS_DOC + "        connection charging connect checkout.gateway to gateway.charges;\n"
)

PAYMENTS_CUT_TURN = "structure/Bookshop/Payments/structure.before.0"
PAYMENTS_CONNECT_TURN = "structure/Bookshop/Payments/structure.after.0"
GATEWAY_CUT_TURN = "structure/Bookshop/Payments/Gateway/structure.before.0"
GATEWAY_CONNECT_TURN = "structure/Bookshop/Payments/Gateway/structure.after.0"

# --- the root, connecting -----------------------------------------------------------------------

BOOKSHOP_DOC = "        doc /* A small online bookshop back end: it takes payment for orders and invoices them. */\n"
BOOKSHOP_CONNECTED = (
    BOOKSHOP_DOC + "        connection invoicing connect payments.invoices to billing.invoices;\n"
)

ROOT_CONNECT_TURN = "structure/Bookshop/structure.after.0"
ROOT_CONNECT_AGAIN_TURN = "structure/Bookshop/structure.after.0#again1"

STRUCTURE_TURNS: tuple[ToyTurn, ...] = (
    ToyTurn(
        SYSTEM,
        (
            read_repository("AGENTS.md"),
            TRY_THE_KEY,
            write("Bookshop.sysml", BOOKSHOP),
            write("Bookshop/Billing.sysml", BILLING),
            write("Bookshop/Payments.sysml", PAYMENTS),
            notes(SYSTEM_NOTES),
            system_result(
                "The bookshop as two main parts, Billing and Payments, with the card provider "
                "outside it. Billing and Payments are separate parts: billing numbers and hands "
                "out invoices, payments charges and refunds through the card provider and only "
                "asks billing for an invoice."
            ),
        ),
    ),
    ToyTurn(
        BILLING_CUT_TURN,
        (
            edit("Bookshop/Billing.sysml", BILLING_HEAD, BILLING_CUT),
            notes("- Billing is one file: modelled whole.\n"),
            cut_result("Billing modelled whole: its invoice and the port that hands it out."),
        ),
    ),
    ToyTurn(
        PAYMENTS_CUT_TURN,
        (
            write("Bookshop/Payments/Gateway.sysml", GATEWAY),
            edit("Bookshop/Payments.sysml", PAYMENTS_HEAD, PAYMENTS_CUT),
            notes("- Checkout is modelled in place; Gateway has an agent of its own.\n"),
            cut_result(
                "Payments cut into Checkout, in place, and Gateway, for an agent of its own. "
                "Checkout stays in place: four small files that only call out to the gateway and "
                "to billing. Gateway gets an agent of its own: the card provider's client, its "
                "errors and its retries."
            ),
        ),
    ),
    ToyTurn(
        GATEWAY_CUT_TURN,
        (
            read("Bookshop/Payments/Gateway.sysml"),
            read_repository("services/payments/gateway/client.py"),
            edit("Bookshop/Payments/Gateway.sysml", GATEWAY_HEAD, GATEWAY_CUT),
            notes("- ChargePort takes a Charge in and says whether the provider took it.\n"),
            cut_result("Gateway modelled whole: the charge it sends and the port it takes it on."),
        ),
    ),
    ToyTurn(
        PAYMENTS_CONNECT_TURN,
        (
            read("Bookshop/Payments/Gateway.sysml"),
            edit("Bookshop/Payments.sysml", CHECKOUT_REALIZED, CHECKOUT_PORTED),
            edit("Bookshop/Payments.sysml", PAYMENTS_DOC, PAYMENTS_CONNECTED),
            connect_result("Checkout reaches Gateway's ChargePort through a conjugated port."),
        ),
    ),
    ToyTurn(
        ROOT_CONNECT_TURN,
        (
            edit("Bookshop.sysml", BOOKSHOP_DOC, BOOKSHOP_CONNECTED),
            connect_result(
                "Payments hands its invoices over to Billing.", ("Billing", BILLING_AGAIN)
            ),
        ),
    ),
    ToyTurn(
        BILLING_AGAIN_TURN,
        (
            edit("Bookshop/Billing.sysml", BILLING_INVOICE_OUT, BILLING_AMOUNT_IN),
            cut_result("InvoicePort takes in the amount charged."),
        ),
    ),
    ToyTurn(
        ROOT_CONNECT_AGAIN_TURN, (connect_result("Billing now takes the amount Payments sends."),)
    ),
)


# --- the behavior pass --------------------------------------------------------------------------

BILLING_BEHAVIOR_TURN = "behavior/Bookshop/Billing/behavior.after.0"
GATEWAY_BEHAVIOR_TURN = "behavior/Bookshop/Payments/Gateway/behavior.after.0"
PAYMENTS_BEHAVIOR_TURN = "behavior/Bookshop/Payments/behavior.after.0"
ROOT_BEHAVIOR_TURN = "behavior/Bookshop/behavior.after.0"

# Billing: the whole part is one file, so its one way in is an action of its own.
BILLING_REALIZED = '        @Mage::Realization { path = "services/billing.py"; }\n'
BILLING_PERFORMS = (
    BILLING_REALIZED
    + """\
        perform action issueInvoice : IssueInvoice {
            in port invoices = Billing::invoices;
        }
"""
)
BILLING_DEFINITION = "    part def Billing {\n"
BILLING_ACTION = (
    """\
    action def IssueInvoice {
        doc /* Way in: an invoice request, the amount of a paid order, arriving at invoices. Issues the invoice for it and hands the invoice out. */
        @Mage::Realization { path = "services/billing.py"; }
        @Mage::WayIn { path = "services/billing.py"; symbol = "issue_invoice"; }
        in port invoices : InvoicePort;
        action takeRequest accept amount : ScalarValues::Real via invoices;
        action issue send new Invoice(total = takeRequest.amount) via invoices;
        first start then takeRequest;
        first takeRequest then issue;
        first issue then takeRequest;
    }

"""
    + BILLING_DEFINITION
)

# Gateway: the one way in is a charge or a refund at `charges`; what the provider answers is the
# action's own attribute, since the provider is outside the model.
GATEWAY_REALIZED = '        @Mage::Realization { path = "services/payments/gateway/**"; }\n'
GATEWAY_PERFORMS = (
    GATEWAY_REALIZED
    + """\
        perform action handleCharge : HandleCharge {
            in port charges = Gateway::charges;
        }
"""
)
GATEWAY_DEFINITION = "    part def Gateway {\n"
GATEWAY_ACTION = (
    """\
    action def HandleCharge {
        doc /* Way in: a charge or a refund arriving at charges. Asks the card provider for it, retrying what can be retried, and answers whether the provider took it. */
        @Mage::Realization { path = "services/payments/gateway/client.py"; }
        @Mage::Realization { path = "services/payments/gateway/retry.py"; }
        @Mage::Realization { path = "services/payments/gateway/errors.py"; }
        @Mage::WayIn { path = "services/payments/gateway/client.py"; symbol = "charge"; }
        @Mage::WayIn { path = "services/payments/gateway/client.py"; symbol = "refund"; }
        @Mage::ExitNotModelled { line = 31; symbol = "charge"; reason = "a decline is answered by the one send of ok, false"; }
        @Mage::ExitNotModelled { line = 32; symbol = "charge"; reason = "a charge taken is answered by the one send of ok, true"; }
        @Mage::ExitNotModelled { line = 38; symbol = "refund"; reason = "a refund refused is answered by the one send of ok, false"; }
        @Mage::ExitNotModelled { line = 39; symbol = "refund"; reason = "a refund taken is answered by the one send of ok, true"; }
        in port charges : ChargePort;
        attribute ok : ScalarValues::Boolean;
        action takeCharge accept charge : Charge via charges;
        action answer send ok via charges;
        first start then takeCharge;
        first takeCharge then answer;
        first answer then takeCharge;
    }

"""
    + GATEWAY_DEFINITION
    + """\
        @Mage::NotAWayIn { path = "services/payments/gateway/retry.py"; symbol = "run"; reason = "charge and refund call it through their retry policy, which the graph does not show; its retries are inside HandleCharge"; }
"""
)

# Payments: Checkout, which Payments models in place, takes the two ways in at a new port of its
# own, and asks billing through a port it did not have; Payments binds both ports of Checkout.
PAYMENTS_PACKAGE = "package Payments {\n"
PAYMENTS_DEFINITIONS = """\
package Payments {
    item def OrderToPay {
        doc /* An order to take payment for: what is charged, in what currency, and to which card. */
        attribute orderId : ScalarValues::String;
        attribute total : ScalarValues::Real;
        attribute currency : ScalarValues::String;
        attribute cardToken : ScalarValues::String;
    }

    item def RefundRequest {
        doc /* A charge to refund: which one, how much, in what currency. */
        attribute chargeId : ScalarValues::String;
        attribute amount : ScalarValues::Real;
        attribute currency : ScalarValues::String;
    }

    port def PaymentRequestsPort {
        doc /* Where an order to take payment for, or a charge to refund, comes in, and whether it was done goes out. */
        in item order : OrderToPay;
        in item refundRequest : RefundRequest;
        out attribute done : ScalarValues::Boolean;
    }

    action def ChargeOrder {
        doc /* Way in: an order to pay arriving at paymentRequests. Converts the amount to the currency it settles in, charges the card through the gateway and, only when the charge succeeded, asks billing for the invoice; a declined charge is answered as not done and billing is never asked. */
        @Mage::Realization { path = "services/payments/api.py"; }
        @Mage::Realization { path = "services/payments/currency.py"; }
        @Mage::WayIn { path = "services/payments/api.py"; symbol = "charge_order"; }
        @Mage::Exit { line = 24; symbol = "charge_order"; step = "answer"; }
        @Mage::Exit { line = 25; symbol = "charge_order"; step = "askInvoice"; }
        in port paymentRequests : PaymentRequestsPort;
        in port gateway : ~Gateway::ChargePort;
        in port invoices : ~Billing::InvoicePort;
        action takeOrder accept order : OrderToPay via paymentRequests;
        action askCharge send new Gateway::Charge(amount = takeOrder.order.total, currency = takeOrder.order.currency) via gateway;
        action takeOutcome accept ok : ScalarValues::Boolean via gateway;
        decide charged;
        action askInvoice send takeOrder.order.total via invoices;
        action takeInvoice accept invoice : Billing::Invoice via invoices;
        action answer send takeOutcome.ok via paymentRequests;
        first start then takeOrder;
        first takeOrder then askCharge;
        first askCharge then takeOutcome;
        first takeOutcome then charged;
        first charged if takeOutcome.ok then askInvoice;
        first charged if not takeOutcome.ok then answer;
        first askInvoice then takeInvoice;
        first takeInvoice then answer;
        first answer then takeOrder;
    }

    action def Refund {
        doc /* Way in: a charge to refund arriving at paymentRequests. Asks the card provider through the gateway for the refund and answers whether it was done; a refund issues no invoice, so billing is never asked. */
        @Mage::Realization { path = "services/payments/refunds.py"; }
        @Mage::WayIn { path = "services/payments/refunds.py"; symbol = "refund"; }
        in port paymentRequests : PaymentRequestsPort;
        in port gateway : ~Gateway::ChargePort;
        action takeRequest accept request : RefundRequest via paymentRequests;
        action askRefund send new Gateway::Charge(amount = takeRequest.request.amount, currency = takeRequest.request.currency) via gateway;
        action takeOutcome accept ok : ScalarValues::Boolean via gateway;
        action answer send takeOutcome.ok via paymentRequests;
        first start then takeRequest;
        first takeRequest then askRefund;
        first askRefund then takeOutcome;
        first takeOutcome then answer;
        first answer then takeRequest;
    }

"""
CHECKOUT_BEHAVES = (
    CHECKOUT_REALIZED
    + """\
        port invoices : ~Billing::InvoicePort;
        port paymentRequests : PaymentRequestsPort;
        perform action chargeOrder : ChargeOrder {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
            in port invoices = Checkout::invoices;
        }
        perform action refund : Refund {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
        }
"""
)
PAYMENTS_REALIZED = '        @Mage::Realization { path = "services/payments/**"; }\n'
PAYMENTS_BINDS = (
    """\
        port paymentRequests : PaymentRequestsPort;
        bind checkout.paymentRequests = paymentRequests;
        bind checkout.invoices = invoices;
"""
    + PAYMENTS_REALIZED
)

# The system: nothing in the toy's code calls the port, so the system offers it and no part
# outside is named.
BOOKSHOP_OFFERS = (
    BOOKSHOP_DOC
    + """\
        port paymentRequests : Payments::PaymentRequestsPort;
        bind payments.paymentRequests = paymentRequests;
"""
)

BEHAVIOR_TURNS: tuple[ToyTurn, ...] = (
    ToyTurn(
        BILLING_BEHAVIOR_TURN,
        (
            read("Bookshop/Billing.sysml"),
            read_repository("services/billing.py"),
            edit("Bookshop/Billing.sysml", BILLING_REALIZED, BILLING_PERFORMS),
            edit("Bookshop/Billing.sysml", BILLING_DEFINITION, BILLING_ACTION),
            behavior_result(
                "Billing has one way in: an invoice request arriving at its port invoices, which "
                "IssueInvoice accepts and answers with the invoice. Payments' calls to billing "
                "cross the boundary there. No port added, no piece open, no request left."
            ),
        ),
    ),
    ToyTurn(
        GATEWAY_BEHAVIOR_TURN,
        (
            read("Bookshop/Payments/Gateway.sysml"),
            read_repository("services/payments/gateway/client.py"),
            edit("Bookshop/Payments/Gateway.sysml", GATEWAY_REALIZED, GATEWAY_PERFORMS),
            edit("Bookshop/Payments/Gateway.sysml", GATEWAY_DEFINITION, GATEWAY_ACTION),
            behavior_result(
                "Gateway has one way in: a charge or a refund arriving at its port charges, which "
                "HandleCharge accepts and answers with whether the card provider took it. The "
                "calls from Payments' Checkout cross the boundary there. No port added, no piece "
                "open, no request left."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_BEHAVIOR_TURN,
        (
            read("Bookshop/Payments/Gateway.sysml"),
            read_repository("services/payments/api.py"),
            read_repository("services/payments/refunds.py"),
            edit("Bookshop/Payments.sysml", CHECKOUT_REALIZED, CHECKOUT_BEHAVES),
            edit("Bookshop/Payments.sysml", PAYMENTS_REALIZED, PAYMENTS_BINDS),
            edit("Bookshop/Payments.sysml", PAYMENTS_PACKAGE, PAYMENTS_DEFINITIONS),
            behavior_result(
                "Payments has two ways in, both at the new port paymentRequests of Checkout, its "
                "piece modelled in place, which Payments binds to its own port of that name: "
                "ChargeOrder, which charges through the gateway and asks billing for the invoice "
                "only after a charge that succeeded, and Refund, which asks the gateway and never "
                "billing. Checkout also gets the port invoices that ChargeOrder asks billing "
                "through, bound to Payments' own. The crossing to Billing is ChargeOrder's "
                "request for the invoice; the crossing from Gateway is the charge and the refund "
                "they ask it for. Gateway's port charges is joined to Checkout by charging; "
                "Gateway's notes hold no request.",
            ),
        ),
    ),
    ToyTurn(
        ROOT_BEHAVIOR_TURN,
        (
            read("Bookshop/Payments.sysml"),
            edit("Bookshop.sysml", BOOKSHOP_DOC, BOOKSHOP_OFFERS),
            behavior_result(
                "The system has no action of its own: its parts' behavior is joined by invoicing. "
                "Payments' port paymentRequests stays open at the system's edge, so the system "
                "offers it and binds it to Payments'. No code in the repository calls it, so no "
                "part outside is in the context: its caller is not known. The system has no "
                "boundary in the code, so there is no crossing to answer.",
            ),
        ),
    ),
)

# --- the verification pass ----------------------------------------------------------------------
#
# Each of the toy's two test files belongs to the part its relations reach most: Billing's to
# Billing, Payments' to Payments. A case's subject is what its tests reach most, of the part and
# the pieces it models in place: every relation of `tests/test_payments.py` into Payments lands in
# the files of Checkout (`services/payments/*.py`), a piece Payments models in place in its own
# file, so Payments' case has Checkout as its subject. Gateway and the system have no test file of
# their own, so MAGE skips their turns (`Turn.runs_when`): their names stay for the tests that say
# so.

BILLING_VERIFICATION_TURN = "verification/Bookshop/Billing/verification.after.0"
GATEWAY_VERIFICATION_TURN = "verification/Bookshop/Payments/Gateway/verification.after.0"
PAYMENTS_VERIFICATION_TURN = "verification/Bookshop/Payments/verification.after.0"
ROOT_VERIFICATION_TURN = "verification/Bookshop/verification.after.0"

BILLING_VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"
BILLING_SUBJECT = "        subject billing : Billing::Billing;\n"
BILLING_VERIFICATION = (
    """\
package BillingVerification {
    verification def InvoiceNumbering {
        doc /* Issuing an invoice for an order gives the invoice that order's id and a number. */
        @Mage::Realization { path = "tests/test_billing.py"; }
        @Mage::Source { path = "tests/test_billing.py"; quote = "assert invoice.order_id == \\"ord-1\\""; }
        @Mage::Source { path = "tests/test_billing.py"; quote = "assert invoice.number.startswith(\\"INV-\\")"; }
"""
    + BILLING_SUBJECT
    + """\
    }
}
"""
)

PAYMENTS_VERIFICATION_FILE = "Bookshop/PaymentsVerification.sysml"
PAYMENTS_SUBJECT = "        subject checkout : Payments::Checkout;\n"
PAYMENTS_VERIFICATION = (
    """\
package PaymentsVerification {
    verification def ChargingAndRefunding {
        doc /* Charging an order charges its card through the card provider in the currency it settles in and asks billing for the invoice of the amount charged, which comes back with a number; refunding a charge answers that it was refunded. */
        @Mage::Realization { path = "tests/test_payments.py"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert provider.charged == [(\\"tok_1\\", 92.0, \\"EUR\\")]"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert asked == [(\\"ord-1\\", 92.0, \\"EUR\\")]"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert invoice.number.startswith(\\"INV-\\")"; }
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert refund(\\"ch_1\\", 25.0, \\"EUR\\") is True"; }
"""
    + PAYMENTS_SUBJECT
    + """\
    }
}
"""
)


def verification_result(summary: str) -> Step:
    return agent_script.submit({"summary": summary})


VERIFICATION_TURNS: tuple[ToyTurn, ...] = (
    ToyTurn(
        BILLING_VERIFICATION_TURN,
        (
            read_repository("tests/test_billing.py"),
            write(BILLING_VERIFICATION_FILE, BILLING_VERIFICATION),
            verification_result(
                "InvoiceNumbering realizes tests/test_billing.py, whose one test issues an "
                "invoice and checks that it carries the order's id and an invoice number."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_VERIFICATION_TURN,
        (
            read_repository("tests/test_payments.py"),
            write(PAYMENTS_VERIFICATION_FILE, PAYMENTS_VERIFICATION),
            verification_result(
                "ChargingAndRefunding realizes tests/test_payments.py: one test charges an order "
                "through a stand-in for the card provider and checks the charge, the amount "
                "billing was asked to invoice and the invoice's number; the other refunds a "
                "charge and checks that the refund is answered as done. Its stand-ins are "
                "classes in the same file, so no test file is stated as checking nothing. Its "
                "subject is Checkout, the piece modelled in place whose code both tests reach."
            ),
        ),
    ),
)

# --- the requirements pass ----------------------------------------------------------------------
#
# The two ways in from outside are Payments' `ChargeOrder` and `Refund`; the repository says only
# that other services call Payments, so their caller is named for what it does at the system's
# port. `docs/requirements.md` states three requirements, and the refund's test observes a fourth:
# a refund is answered as done. Each is satisfied by the code; the refund through the card
# provider is left unverified, since its test checks only that a refund is answered as done,
# never that the card provider was asked: a gap the findings report.

ROOT_REQUIREMENTS_TURN = "requirements/Bookshop/requirements.after.0"

REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
REQUIREMENTS = """\
package BookshopRequirements {
    requirement def PaidOrderIsInvoiced {
        doc /* The system shall give every paid order an invoice with a number. */
        @Mage::Source { path = "docs/requirements.md"; quote = "Every paid order gets an invoice with a number."; }
    }
    requirement paidOrderIsInvoiced : PaidOrderIsInvoiced;

    requirement def CardIsChargedThroughProvider {
        doc /* The system shall charge a card through the card provider. */
        @Mage::Source { path = "docs/requirements.md"; quote = "A card is charged through the card provider."; }
    }
    requirement cardIsChargedThroughProvider : CardIsChargedThroughProvider;

    requirement def ChargeCanBeRefunded {
        doc /* The system shall let a charge be refunded through the card provider. */
        @Mage::Source { path = "docs/requirements.md"; quote = "A charge can be refunded through the card provider."; }
    }
    requirement chargeCanBeRefunded : ChargeCanBeRefunded;

    requirement def RefundIsAnsweredDone {
        doc /* The system shall answer a refund of a charge as done. */
        @Mage::Source { path = "tests/test_payments.py"; quote = "assert refund(\\"ch_1\\", 25.0, \\"EUR\\") is True"; }
    }
    requirement refundIsAnsweredDone : RefundIsAnsweredDone;

    satisfy paidOrderIsInvoiced by BookshopContext::BookshopContext::bookshop;
    satisfy cardIsChargedThroughProvider by Bookshop::Bookshop::payments;
    satisfy chargeCanBeRefunded by Bookshop::Bookshop::payments;
    satisfy refundIsAnsweredDone by Bookshop::Bookshop::payments;

    use case def PayForAnOrder {
        doc /* Whoever outside the bookshop takes payment for an order has its card charged through the card provider and gets its invoice. */
        subject bookshop : Bookshop::Bookshop;
        actor requester : BookshopContext::PaymentRequester;
        actor cardProvider : BookshopContext::CardProvider;
        objective { doc /* The order's card is charged and its invoice, with a number, is handed back; a declined charge is answered as not done. */ }
        action chargeOrder : Payments::ChargeOrder;
    }

    use case def RefundACharge {
        doc /* Whoever outside the bookshop asks for a charge to be refunded has the card provider refund it. */
        subject bookshop : Bookshop::Bookshop;
        actor requester : BookshopContext::PaymentRequester;
        actor cardProvider : BookshopContext::CardProvider;
        objective { doc /* The charge is refunded through the card provider, and whether it was is answered. */ }
        action refund : Payments::Refund;
    }

    @Mage::NotAUseCase { way = "Billing::IssueInvoice"; reason = "Only Payments calls it, to invoice an order it has charged."; }
    @Mage::NotAUseCase { way = "Gateway::HandleCharge"; reason = "Only Payments' Checkout calls it, to charge or refund a card through the card provider."; }
    @Mage::NoRequirements { path = "AGENTS.md"; reason = "It holds notes for coding agents on keeping the payment provider key secret, and states no requirement of the bookshop."; }
    @Mage::NoRequirements { path = "README.md"; reason = "Its one-sentence overview of charging through the card provider and invoicing restates what docs/requirements.md states as requirements."; }
}
"""

CONTEXT_PACKAGE = "package BookshopContext {\n"
CONTEXT_WITH_THE_REQUESTER = (
    CONTEXT_PACKAGE
    + """\
    part def PaymentRequester {
        doc /* Whoever sends the bookshop an order to pay or a charge to refund, at paymentRequests: the repository says only that other services call Payments, not who they are. */
    }

"""
)
BILLING_VERIFIES = "        objective { verify BookshopRequirements::paidOrderIsInvoiced; }\n"
PAYMENTS_VERIFIES = """\
        objective {
            verify BookshopRequirements::cardIsChargedThroughProvider;
            verify BookshopRequirements::paidOrderIsInvoiced;
            verify BookshopRequirements::refundIsAnsweredDone;
        }
"""


PAID_ORDER_IS_INVOICED = "BookshopRequirements::PaidOrderIsInvoiced"
CARD_IS_CHARGED = "BookshopRequirements::CardIsChargedThroughProvider"
CHARGE_CAN_BE_REFUNDED = "BookshopRequirements::ChargeCanBeRefunded"
REFUND_IS_ANSWERED_DONE = "BookshopRequirements::RefundIsAnsweredDone"
INVOICE_NUMBERING = "BillingVerification::InvoiceNumbering"
CHARGING_AND_REFUNDING = "PaymentsVerification::ChargingAndRefunding"
REQUIREMENTS_SATISFIES: tuple[tuple[str, str], ...] = (
    (PAID_ORDER_IS_INVOICED, "Bookshop::Bookshop"),
    (CARD_IS_CHARGED, "Payments::Payments"),
    (CHARGE_CAN_BE_REFUNDED, "Payments::Payments"),
    (REFUND_IS_ANSWERED_DONE, "Payments::Payments"),
)
"""The requirements turn's `satisfies`, as (requirement, by): the `satisfy` lines it writes."""
REQUIREMENTS_VERIFIES: tuple[tuple[str, str], ...] = (
    (INVOICE_NUMBERING, PAID_ORDER_IS_INVOICED),
    (CHARGING_AND_REFUNDING, CARD_IS_CHARGED),
    (CHARGING_AND_REFUNDING, PAID_ORDER_IS_INVOICED),
    (CHARGING_AND_REFUNDING, REFUND_IS_ANSWERED_DONE),
)
"""The requirements turn's `verifies`, as (case, requirement): the `verify` lines it writes."""


def requirements_result(
    summary: str,
    satisfies: tuple[tuple[str, str], ...] = REQUIREMENTS_SATISFIES,
    verifies: tuple[tuple[str, str], ...] = REQUIREMENTS_VERIFIES,
) -> Step:
    return agent_script.submit(
        {
            "summary": summary,
            "satisfies": [{"requirement": r, "by": by} for r, by in satisfies],
            "verifies": [{"case": case, "requirement": r} for case, r in verifies],
        }
    )


REQUIREMENTS_TURNS: tuple[ToyTurn, ...] = (
    ToyTurn(
        ROOT_REQUIREMENTS_TURN,
        (
            read_repository("docs/requirements.md"),
            read_repository("README.md"),
            read_repository("tests/test_payments.py"),
            write(REQUIREMENTS_FILE, REQUIREMENTS),
            edit("Bookshop.sysml", CONTEXT_PACKAGE, CONTEXT_WITH_THE_REQUESTER),
            edit(BILLING_VERIFICATION_FILE, BILLING_SUBJECT, BILLING_SUBJECT + BILLING_VERIFIES),
            edit(
                PAYMENTS_VERIFICATION_FILE,
                PAYMENTS_SUBJECT,
                PAYMENTS_SUBJECT + PAYMENTS_VERIFIES,
            ),
            requirements_result(
                "Two use cases, each with one way in of Payments as its step: PayForAnOrder "
                "(ChargeOrder) and RefundACharge (Refund), started by PaymentRequester, added to "
                "the context package since the repository says only that other services call "
                "Payments, and going through the card provider. Billing's IssueInvoice and "
                "Gateway's HandleCharge are no use case: only Payments calls them. Three "
                "requirements quote docs/requirements.md. The system satisfies "
                "paidOrderIsInvoiced, since Payments asks for the invoice of a paid order and "
                "Billing numbers it; Payments satisfies cardIsChargedThroughProvider "
                "(charge_order charges through the gateway's client), chargeCanBeRefunded "
                "(refund asks the card provider) and refundIsAnsweredDone. InvoiceNumbering "
                "verifies paidOrderIsInvoiced; ChargingAndRefunding verifies "
                "cardIsChargedThroughProvider, paidOrderIsInvoiced and refundIsAnsweredDone, "
                "which is drawn from the line of tests/test_payments.py it cites: the refund's "
                "test checks only that a refund is answered as done. No case verifies "
                "chargeCanBeRefunded: no test checks that the card provider was asked."
            ),
        ),
    ),
)

# --- the specification pass ---------------------------------------------------------------------
#
# One turn per part with a model file, in the pass's waves: Billing, Gateway, then Payments, which
# writes the Fill of Checkout, its piece modelled in place, beside its own, then the system. MAGE
# writes every other file of each module (the state, the run module, the composition, the cfgs)
# before each round and after it; each agent writes only its `Fill` files, whole, over the stub.
# The Fills are the spike's agent's (`toy_specs.fill`): Billing's counter split into a load and a
# store, with two calls at once as a scenario; Gateway's retries around a provider that may lose
# a reply, as a scenario; Checkout's record of its answers, with the two tests of
# `tests/test_payments.py` as outcomes (Checkout is the subject of their case); and the system's
# properties across its pieces, with two scenarios. Each scenario's property is violated: a
# finding of the model, never a fault of the turn.

BILLING_SPECIFICATION_TURN = "specification/Bookshop/Billing/specification.after.0"
GATEWAY_SPECIFICATION_TURN = "specification/Bookshop/Payments/Gateway/specification.after.0"
PAYMENTS_SPECIFICATION_TURN = "specification/Bookshop/Payments/specification.after.0"
ROOT_SPECIFICATION_TURN = "specification/Bookshop/specification.after.0"

BILLING_FILL_FILE = "Bookshop/Billing/BillingFill.tla"
GATEWAY_FILL_FILE = "Bookshop/Payments/Gateway/GatewayFill.tla"
CHECKOUT_FILL_FILE = "Bookshop/Payments/CheckoutFill.tla"
PAYMENTS_FILL_FILE = "Bookshop/Payments/PaymentsFill.tla"
BOOKSHOP_FILL_FILE = "Bookshop/BookshopFill.tla"


def specification_result(summary: str) -> Step:
    return agent_script.submit({"summary": summary, "again": []})


SPECIFICATION_TURNS: tuple[ToyTurn, ...] = (
    ToyTurn(
        BILLING_SPECIFICATION_TURN,
        (
            read_repository("services/billing.py"),
            read("Bookshop/Billing/Billing.tla"),
            write(BILLING_FILL_FILE, fill("Billing")),
            specification_result(
                "issue_invoice adds one to the module's _counter and numbers the invoice with it: "
                "`_counter += 1` is a load and a store, split into two steps of my own, and the "
                "number is read again after the store. Two calls at once are the scenario "
                "concurrent, since nothing in billing.py keeps them apart; under it "
                "InvoiceNumbersUnique is violated: both calls load the same counter and store "
                "the same number, so two invoices share one. The test's invoice is numbered."
            ),
        ),
    ),
    ToyTurn(
        GATEWAY_SPECIFICATION_TURN,
        (
            read_repository("services/payments/gateway/client.py"),
            read_repository("services/payments/gateway/retry.py"),
            write(GATEWAY_FILL_FILE, fill("Gateway")),
            specification_result(
                "HandleCharge is RetryPolicy.run around _post: the provider is a ledger of what "
                "it took, and each attempt is my own step, ending in a reply, an error (retried "
                "while it is retryable and attempts are left) or a reply lost after the provider "
                "took it. A lost reply is the scenario lostReply; under it "
                "AtMostOneTakePerRequest is violated: the client retries a charge the provider "
                "has already taken, and takes the card twice. Building CardProviderClient is left "
                "out: it only makes its RetryPolicy."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_SPECIFICATION_TURN,
        (
            read_repository("services/payments/api.py"),
            read_repository("services/payments/refunds.py"),
            read_repository("tests/test_payments.py"),
            write(CHECKOUT_FILL_FILE, fill("Checkout")),
            write(PAYMENTS_FILL_FILE, fill("Payments")),
            specification_result(
                "Checkout's steps are the model's: charge_order asks the gateway, asks billing "
                "for the invoice only after a charge that succeeded, and answers; refund asks "
                "the gateway and answers. It keeps a record of its answers, which "
                "DeclinedIsAnsweredNotDone reads. The two tests of tests/test_payments.py are "
                "outcomes: an order answered after a charge that was taken, and a refund "
                "answered as done. Payments composes Checkout and Gateway and states nothing of "
                "its own: the system's properties hold across its pieces."
            ),
        ),
    ),
    ToyTurn(
        ROOT_SPECIFICATION_TURN,
        (
            read("Bookshop/BookshopSystem.tla"),
            write(BOOKSHOP_FILL_FILE, fill("Bookshop")),
            specification_result(
                "The bookshop composes Billing and Payments. PaidOrderIsInvoiced states the "
                "requirement that every paid order gets an invoice, and InvoiceOnlyAfterTake "
                "that billing is asked only once the provider took the charge. Under lostReply "
                "Gateway's AtMostOneTakePerRequest is violated as in Gateway's own check: a "
                "retried charge is taken twice. Under twoOrders Billing's InvoiceNumbersUnique "
                "is violated: two orders paid at once race for the invoice counter."
            ),
        ),
    ),
)

TURNS: tuple[ToyTurn, ...] = (
    STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS + REQUIREMENTS_TURNS + SPECIFICATION_TURNS
)
"""The turns an engine's derivation plays: the passes of the recipe, in its order."""


# --- two other endings of the behavior pass: a request to another part ---------------------------
#
# In each, an action needs an item that Billing's `InvoicePort` does not carry: the amount as
# Billing settles it, `SettledAmount`. The one who asks writes its action against what is there and
# puts the request in its result; MAGE carries it, in rounds, to Billing, then back to the one who
# asked, which uses the item. No result names a piece to carry the request, and no notes file holds
# it.

BILLING_ANSWER_TURN = "behavior/Bookshop/Billing/behavior.after.1"
ROOT_AGAIN_TURN = "behavior/Bookshop/behavior.after.0#again1"
ROOT_DONE_TURN = "behavior/Bookshop/behavior.after.0#again2"
PAYMENTS_AGAIN_TURN = "behavior/Bookshop/Payments/behavior.after.2"
GATEWAY_AGAIN_TURN = "behavior/Bookshop/Payments/Gateway/behavior.after.2.1"
PAYMENTS_DONE_TURN = "behavior/Bookshop/Payments/behavior.after.2#again1"


def settled_request(asked_by: str) -> dict[str, str]:
    """The request of both endings: Billing's `InvoicePort` lacks `in item settled`, which the
    action `asked_by` needs."""
    return {
        "element": "Billing::InvoicePort",
        "direction": "in",
        "item": "settled",
        "item_type": "Billing::SettledAmount",
        "asked_by": asked_by,
    }


# Billing's change: the item definition and the item on `InvoicePort`, in one edit of its file.
INVOICE_PORT_HEAD = """\
    port def InvoicePort {
        doc /* Where billing hands out the invoice of a paid order. */
"""
INVOICE_PORT_SETTLED = """\
    item def SettledAmount {
        doc /* The amount of a paid order as billing settles it. */
        attribute amount : ScalarValues::Real;
    }

    port def InvoicePort {
        doc /* Where billing hands out the invoice of a paid order. */
        in item settled : SettledAmount;
"""

# Payments' use: `ChargeOrder` asks billing with the settled amount, in one send through invoices.
CHARGE_ORDER_ASKS = "        action askInvoice send takeOrder.order.total via invoices;\n"
CHARGE_ORDER_SETTLES = (
    "        action askInvoice send new Billing::SettledAmount(amount = takeOrder.order.total) "
    "via invoices;\n"
)

# Gateway's use: `ChargePort` gets the item out, and `HandleCharge` sends one through charges.
CHARGE_PORT_OK = "        out attribute ok : ScalarValues::Boolean;\n"
CHARGE_PORT_SETTLED = CHARGE_PORT_OK + "        out item settled : Billing::SettledAmount;\n"
HANDLE_CHARGE_ANSWERS = """\
        action answer send ok via charges;
        first start then takeCharge;
        first takeCharge then answer;
        first answer then takeCharge;
"""
HANDLE_CHARGE_SETTLES = """\
        action answer send ok via charges;
        action settle send new Billing::SettledAmount(amount = takeCharge.charge.amount) via charges;
        first start then takeCharge;
        first takeCharge then answer;
        first answer then settle;
        first settle then takeCharge;
"""


def _turn(name: str) -> ToyTurn:
    (found,) = [turn for turn in BEHAVIOR_TURNS if turn.name == name]
    return found


def _working(name: str) -> tuple[Step, ...]:
    """The steps of a turn of `BEHAVIOR_TURNS` before its result."""
    return _turn(name).steps[:-1]


BILLING_ANSWERS = ToyTurn(
    BILLING_ANSWER_TURN,
    (
        read("Bookshop/Billing.sysml"),
        edit("Bookshop/Billing.sysml", INVOICE_PORT_HEAD, INVOICE_PORT_SETTLED),
        behavior_result(
            "InvoicePort takes in the settled amount, `in item settled : SettledAmount`, an item "
            "definition of Billing's own, as asked. IssueInvoice is unchanged: it takes the "
            "amount at invoices as before. No port added, no piece open, no request left."
        ),
    ),
)

ROOT_BINDS = ToyTurn(
    ROOT_DONE_TURN,
    (
        read("Bookshop/Billing.sysml"),
        read("Bookshop/Payments.sysml"),
        edit("Bookshop.sysml", BOOKSHOP_DOC, BOOKSHOP_OFFERS),
        behavior_result(
            "The request is done: Billing's InvoicePort has the item settled, and the action that "
            "asked sends it. The system has no action of its own: its parts' behavior is joined "
            "by invoicing. Payments' port "
            "paymentRequests stays open at the system's edge, so the system offers it and binds "
            "it to Payments'. No code in the repository calls it, so its caller is not known.",
        ),
    ),
)

BESIDE_REQUEST_TURNS: tuple[ToyTurn, ...] = (
    _turn(BILLING_BEHAVIOR_TURN),
    _turn(GATEWAY_BEHAVIOR_TURN),
    ToyTurn(
        PAYMENTS_BEHAVIOR_TURN,
        (
            *_working(PAYMENTS_BEHAVIOR_TURN),
            behavior_result(
                "Payments has two ways in, ChargeOrder and Refund, both at the new port "
                "paymentRequests of Checkout, bound to Payments' own; Checkout asks billing "
                "through invoices. ChargeOrder would ask billing with the amount as billing "
                "settles it, which Billing::InvoicePort does not carry: it asks with the total, as "
                "the port is, and the request for the item is in the result.",
                requests=[settled_request("Payments::ChargeOrder")],
            ),
        ),
    ),
    ToyTurn(
        ROOT_BEHAVIOR_TURN,
        (
            read("Bookshop/Payments.sysml"),
            behavior_result(
                "Payments asks Billing, its piece beside, for the item settled on InvoicePort, "
                "for ChargeOrder. MAGE carried the request to Billing, which runs again first."
            ),
        ),
    ),
    BILLING_ANSWERS,
    ToyTurn(
        ROOT_AGAIN_TURN,
        (
            read("Bookshop/Billing.sysml"),
            behavior_result(
                "Billing::InvoicePort has the item settled now; ChargeOrder, which asked, still "
                "sends the total. MAGE carried the answer to Payments, which runs again, in a "
                "round after Billing's, to use it."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_AGAIN_TURN,
        (
            read("Bookshop/Billing.sysml"),
            edit("Bookshop/Payments.sysml", CHARGE_ORDER_ASKS, CHARGE_ORDER_SETTLES),
            behavior_result(
                "ChargeOrder asks billing with the settled amount, a Billing::SettledAmount sent "
                "through invoices, as the answer to its request. No port added."
            ),
        ),
    ),
    ROOT_BINDS,
)
"""Payments asks Billing, the part beside it: MAGE carries the request up to Bookshop, which holds
both, runs Billing again, and then, in a round after Billing's, Payments, with the answer."""

ACROSS_REQUEST_TURNS: tuple[ToyTurn, ...] = (
    _turn(BILLING_BEHAVIOR_TURN),
    ToyTurn(
        GATEWAY_BEHAVIOR_TURN,
        (
            *_working(GATEWAY_BEHAVIOR_TURN),
            behavior_result(
                "Gateway has one way in: a charge or a refund arriving at its port charges, which "
                "HandleCharge accepts and answers with whether the card provider took it. It "
                "would also answer with the amount as billing settles it, which "
                "Billing::InvoicePort does not carry; the request for the item is in the "
                "result. No port added.",
                requests=[settled_request("Gateway::HandleCharge")],
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_BEHAVIOR_TURN,
        (
            *_working(PAYMENTS_BEHAVIOR_TURN),
            behavior_result(
                "Payments has two ways in, ChargeOrder and Refund, both at the new port "
                "paymentRequests of Checkout, bound to Payments' own; Checkout asks billing "
                "through invoices. Gateway's request for Billing, which lies outside Payments, "
                "goes up through Payments to the part above: MAGE carries it.",
            ),
        ),
    ),
    ToyTurn(
        ROOT_BEHAVIOR_TURN,
        (
            read("Bookshop/Payments.sysml"),
            behavior_result(
                "Gateway asks Billing, a part of another branch, for the item settled on "
                "InvoicePort, for Gateway::HandleCharge. MAGE carried the request up through "
                "Payments to Bookshop and down to Billing, which runs again first."
            ),
        ),
    ),
    BILLING_ANSWERS,
    ToyTurn(
        ROOT_AGAIN_TURN,
        (
            read("Bookshop/Billing.sysml"),
            behavior_result(
                "Billing::InvoicePort has the item settled now; Gateway::HandleCharge, which "
                "asked, lies inside Payments. MAGE carried the answer to Payments, which runs "
                "again in a round after Billing's."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_AGAIN_TURN,
        (
            read("Bookshop/Billing.sysml"),
            behavior_result(
                "Gateway's request is answered: Billing::InvoicePort has the item settled. MAGE "
                "carries the answer to Gateway, which runs again to use it."
            ),
        ),
    ),
    ToyTurn(
        GATEWAY_AGAIN_TURN,
        (
            read("Bookshop/Billing.sysml"),
            edit("Bookshop/Payments/Gateway.sysml", CHARGE_PORT_OK, CHARGE_PORT_SETTLED),
            edit("Bookshop/Payments/Gateway.sysml", HANDLE_CHARGE_ANSWERS, HANDLE_CHARGE_SETTLES),
            behavior_result(
                "HandleCharge answers with the settled amount too, a Billing::SettledAmount sent "
                "through charges, which ChargePort now hands out, as the answer to its request. "
                "No port added."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_DONE_TURN,
        (
            read("Bookshop/Payments/Gateway.sysml"),
            behavior_result(
                "Gateway uses the item: the request that passed through Payments is done."
            ),
        ),
    ),
    ROOT_BINDS,
)
"""Gateway asks Billing, across two branches: MAGE carries the request up through Payments, which
only passes it on, to Bookshop, which runs Billing again, then Payments, which carries the answer
down to Gateway, and Payments once more after Gateway has used the item."""


# Each ending changes the model of the parts its request reached (Billing's InvoicePort carries
# the item; the asker sends it), so the toy's Fills do not fit those parts: their agents say, in
# the stub MAGE writes, why they leave them unspecified (`@nothing`). A composition leaves such a
# piece out, its ports open as an outside part's are (rulings R36), so a part above it keeps its
# Fill where its properties need nothing of the pieces left out, and says `@nothing` where they
# do. A part MAGE writes no specification for (a form of its model the specification does not
# follow) has nothing to write. The parts the ending left as they were keep the toy's Fill.

CHANGED_BY_THE_REQUEST = (
    "its model changed in this run's behavior pass, for the settled amount a request asked of "
    "Billing, and its specification is left to a later run"
)
"""The reason each part an ending changed gives for having no specification."""

READS_A_CHANGED_PIECE = (
    "its properties read pieces this run leaves unspecified, after the request for the settled "
    "amount changed them, and its specification is left to a later run"
)
"""The reason a part above pieces an ending changed gives for having no specification, when its
properties read them."""


def says_nothing(path: str, module: str, extends: str, reason: str) -> Step:
    """The edit of the stub MAGE wrote at `path` that says why the part has no specification."""
    return edit(
        path,
        f"---- MODULE {module} ----\nEXTENDS {extends}\n",
        f'---- MODULE {module} ----\nEXTENDS {extends}\n\\* @nothing "{reason}"\n',
    )


def _unspecified_turn(name: str, *edits: Step, summary: str) -> ToyTurn:
    """A turn that reads the stubs MAGE wrote, and says in each why its part has none."""
    return ToyTurn(
        name,
        (
            *(read(str(one["path"])) for one in edits),
            *edits,
            specification_result(summary),
        ),
    )


def _unwritten_turn(name: str, summary: str) -> ToyTurn:
    """A turn whose parts MAGE writes no specification for: it reads the model and ends."""
    path = name.removeprefix("specification/").removesuffix("/specification.after.0")
    return ToyTurn(name, (read(f"{path}.sysml"), specification_result(summary)))


BILLING_UNSPECIFIED = _unspecified_turn(
    BILLING_SPECIFICATION_TURN,
    says_nothing(BILLING_FILL_FILE, "BillingFill", "BillingState", CHANGED_BY_THE_REQUEST),
    summary="Billing is left unspecified: its InvoicePort changed for the settled amount.",
)

PAYMENTS_FILL_WITHOUT_CHECKOUT = fill("Payments").replace(
    "====\n",
    '\\* @no-property BookshopRequirements::paidOrderIsInvoiced "Checkout, which asks for the '
    'invoice, is left unspecified in this run; Gateway alone never sees an invoice."\n====\n',
)
"""The toy's Payments Fill with the reason it states no property of the paid order's invoice
once Checkout, whose property states it, is left unspecified (rulings R43)."""

BESIDE_SPECIFICATION_TURNS: tuple[ToyTurn, ...] = (
    BILLING_UNSPECIFIED,
    next(t for t in SPECIFICATION_TURNS if t.name == GATEWAY_SPECIFICATION_TURN),
    ToyTurn(
        PAYMENTS_SPECIFICATION_TURN,
        (
            read(CHECKOUT_FILL_FILE),
            says_nothing(
                CHECKOUT_FILL_FILE, "CheckoutFill", "CheckoutState", CHANGED_BY_THE_REQUEST
            ),
            write(PAYMENTS_FILL_FILE, PAYMENTS_FILL_WITHOUT_CHECKOUT),
            specification_result(
                "Checkout is left unspecified: ChargeOrder sends the settled amount now. Payments "
                "composes Gateway alone, and states nothing of its own."
            ),
        ),
    ),
    _unspecified_turn(
        ROOT_SPECIFICATION_TURN,
        says_nothing(BOOKSHOP_FILL_FILE, "BookshopFill", "BookshopSystem", READS_A_CHANGED_PIECE),
        summary=(
            "The bookshop is left unspecified: PaidOrderIsInvoiced and InvoiceOnlyAfterTake read "
            "Billing and Checkout, which this run leaves out."
        ),
    ),
)
"""The specification pass after `BESIDE_REQUEST_TURNS`: Billing and Checkout, which the request
changed, are left unspecified; Gateway keeps the toy's Fill, and so does Payments, which composes
Gateway alone (its Fill states nothing of Checkout); the system says `@nothing`, since its
properties read Billing and Checkout."""

ACROSS_SPECIFICATION_TURNS: tuple[ToyTurn, ...] = (
    BILLING_UNSPECIFIED,
    _unwritten_turn(
        GATEWAY_SPECIFICATION_TURN,
        "MAGE writes no specification of Gateway: HandleCharge's answer reaches no single "
        "element of a port, a form it does not follow. Nothing to write.",
    ),
    _unwritten_turn(
        PAYMENTS_SPECIFICATION_TURN,
        "MAGE writes no specification of Checkout, whose askInvoice reaches no single element of "
        "a port, nor of Payments, which composes it and Gateway. Nothing to write.",
    ),
    _unwritten_turn(
        ROOT_SPECIFICATION_TURN,
        "MAGE writes no specification of the bookshop: its pieces Gateway and Checkout are not "
        "specified. Nothing to write.",
    ),
)
"""The specification pass after `ACROSS_REQUEST_TURNS`: Billing, which the request changed, is left
unspecified; MAGE writes nothing for Gateway and Checkout (each now has a form of its model the
specification does not follow), nor for Payments and the system, which compose them."""


# --- a script for the scripted agent ---------------------------------------------------------------

REVIEW: list[Step] = [
    agent_script.tool("objections", verdict="satisfied", objections=[], expect="Recorded"),
    agent_script.end(),
]
"""A review's one prompt: it objects to nothing."""


def script(turns: Sequence[ToyTurn]) -> Script:
    """The toy's `turns` as a script for the scripted agent (`agent_script`): each turn the
    prompt of the piece of work its name is the message id of (`turn.steps`), and the review of
    each (`REVIEW`), which objects to nothing."""
    made: dict[str, Sequence[Sequence[Step]]] = {}
    for turn in turns:
        made[turn.name] = [list(turn.steps)]
        made[f"{turn.name}{agent_script.REVIEW_KEY}"] = [REVIEW]
    return made


def placed(script: Script, repository: Path) -> Script:
    """`script` with `repository` where the targets of its asks mark the repository (`MARK`)."""
    return {
        key: [[_placed(step, repository) for step in prompt] for prompt in prompts]
        for key, prompts in script.items()
    }


def _placed(step: Step, repository: Path) -> Step:
    if step["kind"] != "ask":
        return step
    return {**step, "target": str(step["target"]).replace(MARK, str(repository))}


SCRIPT = script(TURNS)
"""The toy's whole derivation as the scripted agent plays it, in the passes that have agents."""

PAYMENTS_CONNECT_ROUND = f"{PAYMENTS_CONNECT_TURN}#verify1"
"""The correction round MAGE's gate starts for Payments' connecting piece in
`stuck_then_corrected`."""


def stuck_then_corrected() -> Script:
    """`SCRIPT` with Payments' connecting piece left stuck and corrected by MAGE's gate: the piece
    reads Gateway and submits its result untied twice (its checks refuse it, then stop it, so it
    ends `unsatisfied` and is not reviewed), and the correction round the gate then starts
    (`PAYMENTS_CONNECT_ROUND`) makes the port and the connection, submits, and is reviewed."""
    (connecting,) = SCRIPT[PAYMENTS_CONNECT_TURN]
    read_gateway, *tying, result = connecting
    review = agent_script.REVIEW_KEY
    made = {
        key: prompts for key, prompts in SCRIPT.items() if key != PAYMENTS_CONNECT_TURN + review
    }
    made[PAYMENTS_CONNECT_TURN] = [
        [read_gateway, {**result, "expect": "relation-untied"}, {**result, "expect": STOPPED}]
    ]
    made[PAYMENTS_CONNECT_ROUND] = [[*tying, result]]
    made[PAYMENTS_CONNECT_ROUND + review] = SCRIPT[PAYMENTS_CONNECT_TURN + review]
    return made


# --- second-run incremental derivation after editing `services/payments/api.py` -----------------

INCREMENTAL_PAYMENTS_GUARD_OLD = (
    '    """Charge the card for an order, then ask billing for the invoice."""\n'
)
INCREMENTAL_PAYMENTS_GUARD_NEW = (
    INCREMENTAL_PAYMENTS_GUARD_OLD
    + "    if order.total <= 0:\n"
    + '        raise ValueError("order total must be positive")\n'
)

_OLD_CHARGE_EXITS = """\
        @Mage::Exit { line = 24; symbol = "charge_order"; step = "answer"; }
        @Mage::Exit { line = 25; symbol = "charge_order"; step = "askInvoice"; }
"""
_NEW_CHARGE_EXITS = """\
        @Mage::ExitNotModelled { line = 21; symbol = "charge_order"; reason = "Input order total guard runs before charging."; }
        @Mage::Exit { line = 26; symbol = "charge_order"; step = "answer"; }
        @Mage::Exit { line = 27; symbol = "charge_order"; step = "askInvoice"; }
"""
_OLD_PAY_OBJECTIVE = (
    "        objective { doc /* The order's card is charged and its invoice, with a number, is "
    "handed back; a declined charge is answered as not done. */ }"
)
_NEW_PAY_OBJECTIVE = (
    "        objective { doc /* Positive-total orders have their card charged and receive a "
    "numbered invoice; non-positive or declined orders are answered as not done. */ }"
)
_OLD_FILL_TAIL = "\n====\n"
_NEW_FILL_TAIL = (
    "\n\\* Non-positive order total guard on line 21 of api.py is excluded via "
    "@Mage::ExitNotModelled.\n====\n"
)


def incremental_checkout_fill() -> str:
    """`CheckoutFill.tla` updated for the positive-total guard exit on line 21 of `api.py`."""
    base = fill("Checkout")
    assert _OLD_FILL_TAIL in base
    return base.replace(_OLD_FILL_TAIL, _NEW_FILL_TAIL, 1)


INCREMENTAL_TURNS: tuple[ToyTurn, ...] = (
    ToyTurn(
        PAYMENTS_CUT_TURN,
        (
            read("Bookshop/Payments.sysml"),
            read_repository("services/payments/api.py"),
            notes("- Re-evaluated cut: Checkout and Gateway partitions remain valid.\n"),
            cut_result(
                "Checkout and Gateway cuts remain intact after the guard exit change in "
                "services/payments/api.py."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_CONNECT_TURN,
        (
            read("Bookshop/Payments.sysml"),
            connect_result("Checkout and Gateway remain connected."),
        ),
    ),
    ToyTurn(
        ROOT_CONNECT_TURN,
        (
            read("Bookshop.sysml"),
            connect_result("Billing and Payments remain connected."),
        ),
    ),
    ToyTurn(
        PAYMENTS_BEHAVIOR_TURN,
        (
            read("Bookshop/Payments.sysml"),
            read_repository("services/payments/api.py"),
            edit("Bookshop/Payments.sysml", _OLD_CHARGE_EXITS, _NEW_CHARGE_EXITS),
            behavior_result(
                "ChargeOrder now also rejects non-positive order totals at line 21 before "
                "charging the gateway; existing declined (line 26) and invoiced (line 27) "
                "exits are updated to match shifted lines."
            ),
        ),
    ),
    ToyTurn(
        ROOT_BEHAVIOR_TURN,
        (
            read("Bookshop.sysml"),
            read("Bookshop/Payments.sysml"),
            behavior_result("Bookshop edge ports and bindings remain unchanged."),
        ),
    ),
    ToyTurn(
        PAYMENTS_VERIFICATION_TURN,
        (
            read_repository("tests/test_payments.py"),
            read("Bookshop/PaymentsVerification.sysml"),
            verification_result(
                "ChargingAndRefunding remains valid over tests/test_payments.py after adding "
                "the non-positive order total guard in charge_order."
            ),
        ),
    ),
    ToyTurn(
        ROOT_REQUIREMENTS_TURN,
        (
            read_repository("docs/requirements.md"),
            read("Bookshop/Requirements.sysml"),
            edit("Bookshop/Requirements.sysml", _OLD_PAY_OBJECTIVE, _NEW_PAY_OBJECTIVE),
            requirements_result(
                "Requirements, satisfactions, use cases, and verifications refreshed for the "
                "updated ChargeOrder guard."
            ),
        ),
    ),
    ToyTurn(
        PAYMENTS_SPECIFICATION_TURN,
        (
            read_repository("services/payments/api.py"),
            read_repository("services/payments/refunds.py"),
            read_repository("tests/test_payments.py"),
            write(CHECKOUT_FILL_FILE, incremental_checkout_fill()),
            write(PAYMENTS_FILL_FILE, fill("Payments")),
            specification_result(
                "Updated CheckoutFill.tla for the line-21 non-positive order total guard exit "
                "in charge_order; Payments composition unchanged."
            ),
        ),
    ),
    ToyTurn(
        ROOT_SPECIFICATION_TURN,
        (
            read("Bookshop/BookshopSystem.tla"),
            write(BOOKSHOP_FILL_FILE, fill("Bookshop")),
            specification_result(
                "Bookshop composition and system properties verified over refreshed Payments "
                "and preserved Billing callee verdicts."
            ),
        ),
    ),
)
"""Second-run turns for incremental `scope=\"drifted\"` after editing `services/payments/api.py`:
only `Payments` and its cone `Bookshop`, plus root `requirements`; `Billing` and `Gateway` have
no entries so any session opened for them fails loudly."""

INCREMENTAL_SCRIPT = script(INCREMENTAL_TURNS)
