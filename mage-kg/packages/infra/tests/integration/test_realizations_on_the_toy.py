"""Where a realization may lie, held on the toy's finished model (the realization rules of
`mage_modeling.links`): on a definition, never a usage; test files go to a verification case
alone; and what is outside the system has no code in it.

Each test alters a copy of the toy's finished model, read by the real OpenSysML tool and held to
the real exact checks; the model unaltered has none of the codes.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
TEST_REALIZATION = '        @Mage::Realization { path = "tests/test_billing.py"; }\n'
BILLING_FILE = "Bookshop/Billing.sysml"
BILLING_DEF = "        port invoices : InvoicePort;\n        @Mage::Realization"
ACTION_DEF = "        in port invoices : InvoicePort;\n"
PROVIDER_DOC = (
    "        doc /* The external card provider the bookshop charges and refunds cards through. */\n"
)
CODES = {"realization-on-usage", "test-realized", "realization-outside"}


async def problems(toy: Toy, model: Model) -> list[tuple[str, str]]:
    found = await toy.problems(model, toy.graph, held=HELD)
    return [(code, where) for code, where in found if code in CODES]


async def test_the_toy_has_none_of_the_realization_codes(toy: Toy) -> None:
    assert await problems(toy, the_toys_finished_model()) == []


async def test_a_test_file_realized_by_a_part_definition_is_refused(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        BILLING_FILE,
        BILLING_DEF,
        "        port invoices : InvoicePort;\n" + TEST_REALIZATION + "        @Mage::Realization",
    )

    assert await problems(toy, model) == [("test-realized", "Billing::Billing")]


async def test_a_test_file_realized_by_an_action_definition_is_refused(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(), BILLING_FILE, ACTION_DEF, TEST_REALIZATION + ACTION_DEF
    )

    assert await problems(toy, model) == [("test-realized", "Billing::IssueInvoice")]


async def test_a_realization_on_a_context_service_is_refused(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        "Bookshop.sysml",
        PROVIDER_DOC,
        PROVIDER_DOC + '        @Mage::Realization { path = "services/billing.py"; }\n',
    )

    assert await problems(toy, model) == [("realization-outside", "BookshopContext::CardProvider")]


async def test_a_realization_on_a_part_usage_is_refused(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        "Bookshop/Payments.sysml",
        "        part checkout : Checkout;",
        "        part checkout : Checkout {\n"
        '            @Mage::Realization { path = "services/payments/api.py"; }\n'
        "        }",
    )

    assert await problems(toy, model) == [("realization-on-usage", "Payments::Payments::checkout")]
