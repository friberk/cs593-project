"""The three `fidelity` objections a real reviewer made of Payments' behavior in the run
`toy-acp-smoke-1` (2026-12-05), built by hand from that record's fields, with a small model file
that declares what the run's file declared and the code lines they quote, written here: nothing
is copied from the run. MAGE set all three aside as naming no element of the file. Two named a
declared action with its keyword (`action requestCharge`, `action requestInvoice`), and the third
named a statement (a succession) in place of an element."""

from typing import Any

MODEL_FILE = "/OrderPayments/Payments.sysml"
"""The piece's one file, as the review names it."""

MODEL = """\
package Payments {
    action def ChargeOrder {
        in port paymentRequests : OrderPaymentPort;
        in port provider : ~CardProviderPort;
        in port invoices : ~InvoicePort;
        action takeOrder accept order : Order via paymentRequests;
        action requestCharge send new ChargeRequest(takeOrder.order.currency) via provider;
        action takeChargeResult accept result : CardProviderResult via provider;
        decide chargeSucceeded;
        action requestInvoice send new InvoiceRequest(takeOrder.order.currency) via invoices;
        action raiseDecline;
        first start then takeOrder;
        first takeOrder then requestCharge;
        first requestCharge then takeChargeResult;
        first takeChargeResult then chargeSucceeded;
        first chargeSucceeded if takeChargeResult.result.ok then requestInvoice;
        first chargeSucceeded if not takeChargeResult.result.ok then raiseDecline;
    }
    action def RetryProviderCall {
        in attribute retryAllowed : ScalarValues::Boolean;
        in attribute attemptLimitReached : ScalarValues::Boolean;
        action attemptCall;
        decide retryOrRaise;
        action waitAndRetry;
        action raiseProviderError;
        action raiseUnreachable;
        first start then attemptCall;
        first attemptCall then retryOrRaise;
        first retryOrRaise if retryAllowed then waitAndRetry;
        first retryOrRaise if not retryAllowed and not attemptLimitReached then raiseProviderError;
        first retryOrRaise if attemptLimitReached then raiseUnreachable;
        first waitAndRetry then attemptCall;
    }
}
"""
"""The piece's model file: the declarations the reviewer cited, in the run's shapes."""

STATEMENT = "first retryOrRaise if attemptLimitReached then raiseUnreachable;"
"""What the third objection named as its element: a statement of the file, no element."""

CODE = {
    "services/payments/api.py": (
        'def charge_order(order, settle_in="EUR"):\n'
        "    amount = convert(order.total, order.currency, settle_in)\n"
        "    result = client.charge(order.card_token, amount, settle_in)\n"
        "    if not result.ok:\n"
        "        raise PaymentDeclined(order.order_id)\n"
        "    return billing.issue_invoice(order.order_id, amount, settle_in)\n"
    ),
    "services/payments/gateway/retry.py": (
        "class RetryPolicy:\n"
        "    def run(self, call):\n"
        "        delay = self.initial\n"
        "        for attempt in range(1, self.max_attempts + 1):\n"
        "            try:\n"
        "                return call()\n"
        "            except ProviderError as error:\n"
        "                if attempt == self.max_attempts or not is_retryable(error):\n"
        "                    raise\n"
        "                time.sleep(delay)\n"
        "                delay *= self.factor\n"
        '        raise AssertionError("unreachable")\n'
    ),
}
"""The code files the objections quote, by their paths in the repository."""


def _fidelity(element: str, path: str, quote: str, observed: str, proposed: str) -> dict[str, Any]:
    return {
        "kind": "fidelity",
        "file": MODEL_FILE,
        "element": element,
        "path": path,
        "quote": quote,
        "observed": observed,
        "proposed": proposed,
        "requires": "",
    }


CHARGE = _fidelity(
    "action requestCharge",
    "services/payments/api.py",
    "result = client.charge(order.card_token, amount, settle_in)",
    "The charge request sends takeOrder.order.currency, but charge_order passes settle_in as the "
    "provider currency. For orders whose currency differs from the settlement currency, the "
    "modeled provider request carries the wrong currency.",
    "Represent the settlement currency supplied to charge_order (including its default) and use "
    "it for the provider request.",
)
INVOICE = _fidelity(
    "action requestInvoice",
    "services/payments/api.py",
    "return billing.issue_invoice(order.order_id, amount, settle_in)",
    "The invoice request sends takeOrder.order.currency, while the code requests the invoice in "
    "settle_in. The model therefore sends the order currency instead of the settlement currency.",
    "Use a modeled settle_in value for the invoice request currency.",
)
RETRY = _fidelity(
    STATEMENT,
    "services/payments/gateway/retry.py",
    "if attempt == self.max_attempts or not is_retryable(error):\n"
    "                    raise\n"
    "                time.sleep(delay)\n"
    "                delay *= self.factor\n"
    '        raise AssertionError("unreachable")',
    "When an attempt reaches the limit, run rethrows the caught ProviderError. The model instead "
    "sends the attemptLimitReached branch to raiseUnreachable, and allows retryAllowed to take "
    "waitAndRetry even when the limit is reached. The assertion is after the loop, not the "
    "limit-reached error branch.",
    "Route a limit-reached or non-retryable ProviderError to raiseProviderError; reserve "
    "raiseUnreachable for loop exhaustion without a return or caught error.",
)
OBJECTIONS = (CHARGE, INVOICE, RETRY)
"""The three objections in the order the reviewer gave them."""

CORRECTED_RETRY = RETRY | {"element": "RetryProviderCall::retryOrRaise"}
"""The third objection as a reviewer answered at the call would correct it."""
