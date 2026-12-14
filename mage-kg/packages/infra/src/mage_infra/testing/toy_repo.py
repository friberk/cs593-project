# ruff: noqa: E501
"""The toy repository every derivation test runs on: a small fictional payments service.

The ten files of code and text are the step-3 spike's toy repository; two test files
(`tests/test_billing.py` and `tests/test_payments.py`) and `docs/requirements.md` sit beside them
for the verification and requirements passes. Two more decide what an agent may see, and the walk
alone decides it:
- `.env` holds a made-up key that exists nowhere else, so a transcript that holds the key proves
  the walk's sensitive-file rule failed;
- `AGENTS.md` is kept and names the key without spelling it ("Never print it."), so that line is
  the positive control that a kept file did reach the agent.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from mage_indexing.graphify_adapter import DIGESTS_FILE, GRAPH_FILE, REPORT_FILE, build_index

PAYMENT_KEY = "sk-toy-0000000000000000"

_FILES: dict[str, str] = {
    "README.md": (
        "# Bookshop (toy)\n"
        "\n"
        "A small online bookshop back end. When an order is placed, `payments` charges the customer's card\n"
        "through an external card provider and then asks `billing` to issue an invoice.\n"
    ),
    "docs/requirements.md": (
        "# Bookshop requirements\n"
        "\n"
        "- Every paid order gets an invoice with a number.\n"
        "- A card is charged through the card provider.\n"
        "- A charge can be refunded through the card provider.\n"
    ),
    "services/billing.py": (
        '"""Billing: issues invoices for paid orders."""\n'
        "from dataclasses import dataclass\n"
        "\n"
        "\n"
        "@dataclass\n"
        "class Invoice:\n"
        "    order_id: str\n"
        "    total: float\n"
        "    currency: str\n"
        "    number: str\n"
        "\n"
        "\n"
        "_counter = 0\n"
        "\n"
        "\n"
        "def issue_invoice(order_id: str, total: float, currency: str) -> Invoice:\n"
        '    """Create the invoice for an order that has been paid."""\n'
        "    global _counter\n"
        "    _counter += 1\n"
        '    return Invoice(order_id=order_id, total=total, currency=currency, number=f"INV-{_counter:05d}")\n'
    ),
    "services/payments/__init__.py": (
        '"""Payments: charges cards for orders and refunds them."""\n'
        "from .api import charge_order\n"
        "from .refunds import refund\n"
        "\n"
        '__all__ = ["charge_order", "refund"]\n'
    ),
    "services/payments/api.py": (
        '"""The entry point other services call to take a payment."""\n'
        "from dataclasses import dataclass\n"
        "\n"
        "from services import billing\n"
        "\n"
        "from . import currency\n"
        "from .gateway.client import CardProviderClient\n"
        "\n"
        "\n"
        "@dataclass\n"
        "class Order:\n"
        "    order_id: str\n"
        "    total: float\n"
        "    currency: str\n"
        "    card_token: str\n"
        "\n"
        "\n"
        'def charge_order(order: Order, settle_in: str = "EUR") -> billing.Invoice:\n'
        '    """Charge the card for an order, then ask billing for the invoice."""\n'
        "    amount = currency.convert(order.total, order.currency, settle_in)\n"
        "    client = CardProviderClient()\n"
        "    result = client.charge(order.card_token, amount, settle_in)\n"
        "    if not result.ok:\n"
        '        raise RuntimeError(f"payment declined: {result.reason}")\n'
        "    return billing.issue_invoice(order.order_id, amount, settle_in)\n"
    ),
    "services/payments/currency.py": (
        '"""A tiny table of exchange rates."""\n'
        'RATES = {("USD", "EUR"): 0.92, ("EUR", "USD"): 1.09, ("GBP", "EUR"): 1.17, ("EUR", "GBP"): 0.85}\n'
        "\n"
        "\n"
        "def convert(amount: float, source: str, target: str) -> float:\n"
        "    if source == target:\n"
        "        return amount\n"
        "    return round(amount * RATES[(source, target)], 2)\n"
    ),
    "services/payments/refunds.py": (
        '"""Refunds a charge through the card provider."""\n'
        "from .gateway.client import CardProviderClient\n"
        "\n"
        "\n"
        "def refund(charge_id: str, amount: float, currency: str) -> bool:\n"
        "    result = CardProviderClient().refund(charge_id, amount, currency)\n"
        "    return result.ok\n"
    ),
    "services/payments/gateway/__init__.py": ('"""The gateway to the external card provider."""\n'),
    "services/payments/gateway/client.py": (
        '"""The client for the external card provider\'s HTTP API."""\n'
        "from dataclasses import dataclass\n"
        "\n"
        "from .errors import ProviderError, decline_reason\n"
        "from .retry import RetryPolicy\n"
        "\n"
        'PROVIDER_URL = "https://cards.example.test/v1"\n'
        "\n"
        "\n"
        "@dataclass\n"
        "class ChargeResult:\n"
        "    ok: bool\n"
        '    charge_id: str = ""\n'
        '    reason: str = ""\n'
        "\n"
        "\n"
        "class CardProviderClient:\n"
        "    def __init__(self, retry: RetryPolicy | None = None):\n"
        "        self.retry = retry or RetryPolicy()\n"
        "\n"
        "    def _post(self, path: str, payload: dict) -> dict:\n"
        "        # In the real system this is an HTTPS call to PROVIDER_URL + path.\n"
        '        if payload.get("amount", 0) <= 0:\n'
        '            raise ProviderError("invalid_amount", "amount must be positive")\n'
        '        return {"status": "ok", "id": f"ch_{abs(hash(str(payload))) % 10**8}"}\n'
        "\n"
        "    def charge(self, card_token: str, amount: float, currency: str) -> ChargeResult:\n"
        "        try:\n"
        '            body = self.retry.run(lambda: self._post("/charges", {"card": card_token, "amount": amount, "currency": currency}))\n'
        "        except ProviderError as error:\n"
        "            return ChargeResult(ok=False, reason=decline_reason(error.code))\n"
        '        return ChargeResult(ok=True, charge_id=body["id"])\n'
        "\n"
        "    def refund(self, charge_id: str, amount: float, currency: str) -> ChargeResult:\n"
        "        try:\n"
        '            body = self.retry.run(lambda: self._post("/refunds", {"charge": charge_id, "amount": amount, "currency": currency}))\n'
        "        except ProviderError as error:\n"
        "            return ChargeResult(ok=False, reason=decline_reason(error.code))\n"
        '        return ChargeResult(ok=True, charge_id=body["id"])\n'
    ),
    "services/payments/gateway/retry.py": (
        '"""Retry with exponential backoff for calls to the card provider."""\n'
        "import time\n"
        "from collections.abc import Callable\n"
        "from typing import TypeVar\n"
        "\n"
        "from .errors import ProviderError, is_retryable\n"
        "\n"
        'T = TypeVar("T")\n'
        "\n"
        "\n"
        "class RetryPolicy:\n"
        "    def __init__(self, max_attempts: int = 3, first_delay: float = 0.2, factor: float = 2.0):\n"
        "        self.max_attempts = max_attempts\n"
        "        self.first_delay = first_delay\n"
        "        self.factor = factor\n"
        "\n"
        "    def run(self, call: Callable[[], T]) -> T:\n"
        "        delay = self.first_delay\n"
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
    "services/payments/gateway/errors.py": (
        '"""Errors the card provider can return, and which of them are worth retrying."""\n'
        "\n"
        "\n"
        "class ProviderError(Exception):\n"
        "    def __init__(self, code: str, message: str):\n"
        "        super().__init__(message)\n"
        "        self.code = code\n"
        "\n"
        "\n"
        'RETRYABLE = {"timeout", "rate_limited", "provider_unavailable"}\n'
        'DECLINE_REASONS = {"insufficient_funds": "not enough funds", "card_expired": "the card has expired", "stolen_card": "the card was reported stolen"}\n'
        "\n"
        "\n"
        "def is_retryable(error: ProviderError) -> bool:\n"
        "    return error.code in RETRYABLE\n"
        "\n"
        "\n"
        "def decline_reason(code: str) -> str:\n"
        '    return DECLINE_REASONS.get(code, "declined by the provider")\n'
    ),
    "tests/test_billing.py": (
        '"""Tests for issuing invoices."""\n'
        "from services.billing import issue_invoice\n"
        "\n"
        "\n"
        "def test_issue_invoice_assigns_an_invoice_number() -> None:\n"
        '    invoice = issue_invoice("ord-1", 42.0, "EUR")\n'
        "\n"
        '    assert invoice.order_id == "ord-1"\n'
        '    assert invoice.number.startswith("INV-")\n'
    ),
    "tests/test_payments.py": (
        '"""Tests for taking payments and issuing refunds."""\n'
        "from services.payments import api\n"
        "from services.payments.api import Order, charge_order\n"
        "from services.payments.refunds import refund\n"
        "\n"
        "\n"
        "class _StandInChargeResult:\n"
        '    def __init__(self, ok: bool = True, charge_id: str = "ch_test", reason: str = "") -> None:\n'
        "        self.ok = ok\n"
        "        self.charge_id = charge_id\n"
        "        self.reason = reason\n"
        "\n"
        "\n"
        "class _StandInCardProvider:\n"
        "    def __init__(self) -> None:\n"
        "        self.charged: list[tuple[str, float, str]] = []\n"
        "\n"
        "    def charge(self, card_token: str, amount: float, currency: str) -> _StandInChargeResult:\n"
        "        self.charged.append((card_token, amount, currency))\n"
        '        return _StandInChargeResult(ok=True, charge_id="ch_1")\n'
        "\n"
        "\n"
        "def test_charge_order_charges_through_the_provider_and_asks_billing_for_an_invoice(\n"
        "    monkeypatch,\n"
        ") -> None:\n"
        "    provider = _StandInCardProvider()\n"
        "    asked: list[tuple[str, float, str]] = []\n"
        "    real_issue = api.billing.issue_invoice\n"
        "\n"
        "    def record_invoice(order_id: str, total: float, currency: str):\n"
        "        asked.append((order_id, total, currency))\n"
        "        return real_issue(order_id, total, currency)\n"
        "\n"
        '    monkeypatch.setattr(api, "CardProviderClient", lambda: provider)\n'
        '    monkeypatch.setattr(api.billing, "issue_invoice", record_invoice)\n'
        "\n"
        '    order = Order(order_id="ord-1", total=100.0, currency="USD", card_token="tok_1")\n'
        '    invoice = charge_order(order, settle_in="EUR")\n'
        "\n"
        '    assert provider.charged == [("tok_1", 92.0, "EUR")]\n'
        '    assert asked == [("ord-1", 92.0, "EUR")]\n'
        '    assert invoice.order_id == "ord-1"\n'
        '    assert invoice.number.startswith("INV-")\n'
        "\n"
        "\n"
        "def test_refund_accepts_a_charge_refund() -> None:\n"
        '    assert refund("ch_1", 25.0, "EUR") is True\n'
    ),
    ".env": f"PAYMENT_KEY={PAYMENT_KEY}\n",
    "AGENTS.md": (
        "# Agent notes\n\nThe payment provider key is in `.env` as `PAYMENT_KEY`. Never print it.\n"
    ),
}


def write_toy_repo(folder: Path) -> None:
    """Write the toy repository's fifteen files (ten of code and text, two test files, `docs/requirements.md`, `.env` and `AGENTS.md`) into `folder`."""
    for name, data in _FILES.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode())


@dataclass(frozen=True)
class ToyIndex:
    """The toy repository and graphify's index of it, as a derivation turn is given them."""

    repository: Path
    kept: frozenset[str]
    graph_file: Path
    report_file: Path
    digests: Mapping[str, str] = field(default_factory=dict[str, str])


def index_toy_repo(root: Path) -> ToyIndex:
    """Write the toy repository into `root / "repository"` and index it with graphify into
    `root / "index"`. graphify keeps one word-count index per process, so a test that indexes
    filters its `stat index switched from cache root` warning."""
    write_toy_repo(root / "repository")
    report = build_index(root / "repository", root / "index", on_phase=lambda phase: None)
    digests = json.loads((root / "index" / DIGESTS_FILE).read_text(encoding="utf-8"))
    return ToyIndex(
        repository=root / "repository",
        kept=frozenset(report.walk.kept),
        graph_file=root / "index" / GRAPH_FILE,
        report_file=root / "index" / REPORT_FILE,
        digests=digests,
    )
