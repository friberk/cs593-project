"""Changing the code graph changes what MAGE accepts of a verification case (the requirements and
views design, section 7).

The toy's finished model (every write and edit of the stand-in agents' script, through the
requirements pass, applied in order) is held to the exact checks of the whole model, with the
duties of steps 5 that hold once the requirements pass has run, the real OpenSysML tool reading its
facts and the real run files folding the frozen graph's relations from each test file. Each test
alters a copy of that model, or a copy of the frozen `graph.json`, in the test.

In the toy, Billing's case `InvoiceNumbering` realizes `tests/test_billing.py`, whose test calls
`issue_invoice` in `services/billing.py`, the code of the case's subject. That relation is what
backs the case: with it taken out of the graph the case is unbacked, though its text is the same.
"""

from collections.abc import Mapping

import pytest
from mage_infra.testing.toy_model import (
    BILLING_CODE,
    Model,
    Toy,
    edited,
    the_toys_finished_model,
)

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
"""The duties that hold once the requirements pass has run."""

BILLINGS_CASE = "BillingVerification::InvoiceNumbering"
BILLINGS_TEST = "tests/test_billing.py"
VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"
NO_CASE = "package BillingVerification {\n}\n"
NOT_VERIFYING = """\
package BillingVerification {
    @Mage::NotVerifying { path = "tests/test_billing.py"; reason = "%s"; }
}
"""
REASON = "It only shows how an invoice is issued, and asserts nothing the bookshop relies on."

REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
PAID_ORDER_QUOTE = (
    '@Mage::Source { path = "docs/requirements.md"; '
    'quote = "Every paid order gets an invoice with a number."; }'
)
PAID_ORDER_FROM_THE_TEST = (
    '@Mage::Source { path = "tests/test_billing.py"; '
    'quote = "assert invoice.number.startswith(\\"INV-\\")"; }'
)
PAID_ORDER_FROM_THE_TESTS_NAME = (
    '@Mage::Source { path = "tests/test_billing.py"; '
    'quote = "issue_invoice_assigns_an_invoice_number"; }'
)
BILLINGS_NUMBER_CITED = (
    '@Mage::Source { path = "tests/test_billing.py"; '
    'quote = "assert invoice.number.startswith(\\"INV-\\")"; }'
)
BILLINGS_NAME_CITED = (
    '@Mage::Source { path = "tests/test_billing.py"; '
    'quote = "test_issue_invoice_assigns_an_invoice_number"; }'
)
BILLINGS_VERIFY = "verify BookshopRequirements::paidOrderIsInvoiced;"

UNBACKED = [("verification-unbacked", BILLINGS_CASE)]
UNTIED = [("test-untied", BILLINGS_TEST)]
ANSWERED_TWICE = [("test-answered-twice", BILLINGS_TEST)]
VERIFY_MISSING = [("verify-missing", "BookshopRequirements::PaidOrderIsInvoiced")]


def without_billings_case(files: Mapping[str, str], statement: str = NO_CASE) -> Model:
    """Billing's verification file without its case, holding `statement` in its place (by default
    nothing): the requirements still verified by Payments' case, so the model stays valid."""
    return {**files, VERIFICATION_FILE: statement}


async def test_billings_case_passes_with_the_real_graph(toy: Toy) -> None:
    model = the_toys_finished_model()

    assert f'path = "{BILLINGS_TEST}"' in model[VERIFICATION_FILE]
    assert await toy.problems(model, toy.graph, held=HELD) == []


async def test_without_the_relations_from_its_test_into_billing_the_case_is_unbacked(
    toy: Toy,
) -> None:
    graph = toy.without_relations(BILLINGS_TEST, BILLING_CODE)

    assert await toy.problems(the_toys_finished_model(), graph, held=HELD) == UNBACKED


async def test_without_the_case_its_test_file_is_untied(toy: Toy) -> None:
    model = without_billings_case(the_toys_finished_model())

    assert await toy.problems(model, toy.graph, held=HELD) == UNTIED


async def test_a_stated_reason_clears_the_untied_test_file_and_an_empty_one_does_not(
    toy: Toy,
) -> None:
    def stated(reason: str) -> Model:
        return without_billings_case(the_toys_finished_model(), NOT_VERIFYING % reason)

    assert await toy.problems(stated(REASON), toy.graph, held=HELD) == []
    assert await toy.problems(stated(""), toy.graph, held=HELD) == UNTIED
    assert await toy.problems(stated("   "), toy.graph, held=HELD) == UNTIED


async def test_a_test_file_realized_by_a_case_and_named_in_a_statement_is_answered_twice(
    toy: Toy,
) -> None:
    model = the_toys_finished_model()
    stated = {
        **model,
        VERIFICATION_FILE: model[VERIFICATION_FILE].rstrip().removesuffix("}")
        + f'    @Mage::NotVerifying {{ path = "{BILLINGS_TEST}"; reason = "{REASON}"; }}\n}}\n',
    }

    assert await toy.problems(stated, toy.graph, held=HELD) == ANSWERED_TWICE
    assert await toy.problems(model, toy.graph, held=HELD) == []


async def test_a_requirement_quoted_from_billings_test_needs_billings_case_to_verify_it(
    toy: Toy,
) -> None:
    requoted = edited(
        the_toys_finished_model(), REQUIREMENTS_FILE, PAID_ORDER_QUOTE, PAID_ORDER_FROM_THE_TEST
    )
    unverified = edited(requoted, VERIFICATION_FILE, BILLINGS_VERIFY, "")

    assert await toy.problems(requoted, toy.graph, held=HELD) == []
    # Payments' case still verifies it, and cites no line of Billing's test (`mtk-dq6.51`)
    assert await toy.problems(unverified, toy.graph, held=HELD) == [
        ("observation-uncited", "BookshopRequirements::PaidOrderIsInvoiced"),
        *VERIFY_MISSING,
    ]


async def test_a_requirement_quoted_from_its_tests_name_and_not_an_observation_is_refused(
    toy: Toy,
) -> None:
    """A test's name is a quote that exists, and it says what the test is about, never what it
    checks (`mtk-dq6.51`)."""
    named = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        PAID_ORDER_QUOTE,
        PAID_ORDER_FROM_THE_TESTS_NAME,
    )

    assert await toy.problems(named, toy.graph, held=HELD) == [
        ("quote-unobserved", "BookshopRequirements::PaidOrderIsInvoiced")
    ]


async def test_a_case_whose_citation_is_its_tests_name_and_not_an_observation_is_refused(
    toy: Toy,
) -> None:
    named = edited(
        the_toys_finished_model(), VERIFICATION_FILE, BILLINGS_NUMBER_CITED, BILLINGS_NAME_CITED
    )

    assert await toy.problems(named, toy.graph, held=HELD) == [("quote-unobserved", BILLINGS_CASE)]
