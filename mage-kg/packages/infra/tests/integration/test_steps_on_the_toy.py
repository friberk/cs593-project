"""The form of an action's steps on the toy (taming the turns, g1.17): an accept takes an item its
port has, an action leads back to its first step, a decision's ways are guarded, and on each port
a called action accepts first and a caller sends first.

The toy's finished model is held to the exact checks of the whole model by the real OpenSysML
tool, which alone reads the steps and successions. Each test alters a copy in the test.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

AFTER_REQUIREMENTS = held_in("requirements")
CODES = {
    "step-unnamed",
    "step-not-through-port",
    "accept-not-an-item",
    "step-order",
    "action-no-return",
    "decision-unguarded",
}
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
CHARGE = "Payments::ChargeOrder"
TAKE_ORDER = "action takeOrder accept order : OrderToPay via paymentRequests;"
BACK_TO_THE_ORDER = "        first answer then takeOrder;\n"
DECLINED = "first charged if not takeOutcome.ok then answer;"
ISSUE_ORDER = (
    "        first start then takeRequest;\n"
    "        first takeRequest then issue;\n"
    "        first issue then takeRequest;\n"
)


async def problems(toy: Toy, model: Model) -> list[tuple[str, str]]:
    found = await toy.problems(model, toy.graph, held=AFTER_REQUIREMENTS)
    return [(code, where) for code, where in found if code in CODES]


async def test_the_toys_finished_model_has_none_of_the_codes(toy: Toy) -> None:
    assert await problems(toy, the_toys_finished_model()) == []


async def test_take_order_accepting_an_order_via_the_gateway_is_not_an_item(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        PAYMENTS_FILE,
        TAKE_ORDER,
        "action takeOrder accept order : OrderToPay via gateway;",
    )

    # the gateway's definition hands out no order, and on the gateway the action now accepts
    # before it sends, though it calls through it
    assert await problems(toy, model) == [
        ("accept-not-an-item", f"{CHARGE}::takeOrder"),
        ("step-order", f"{CHARGE}::takeOrder"),
    ]


async def test_charge_order_with_no_way_back_to_its_accept_does_not_return(toy: Toy) -> None:
    model = edited(the_toys_finished_model(), PAYMENTS_FILE, BACK_TO_THE_ORDER, "")

    assert await problems(toy, model) == [("action-no-return", CHARGE)]


async def test_the_declined_way_of_charged_made_unguarded_is_refused(toy: Toy) -> None:
    model = edited(the_toys_finished_model(), PAYMENTS_FILE, DECLINED, "first charged then answer;")

    assert await problems(toy, model) == [("decision-unguarded", f"{CHARGE}::charged")]


async def test_issue_invoice_sending_before_it_accepts_is_out_of_order(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        BILLING_FILE,
        ISSUE_ORDER,
        "        first start then issue;\n"
        "        first issue then takeRequest;\n"
        "        first takeRequest then issue;\n",
    )

    assert await problems(toy, model) == [("step-order", "Billing::IssueInvoice::issue")]


async def test_the_alteration_undone_the_code_is_gone(toy: Toy) -> None:
    altered = edited(
        the_toys_finished_model(), PAYMENTS_FILE, DECLINED, "first charged then answer;"
    )
    restored = edited(altered, PAYMENTS_FILE, "first charged then answer;", DECLINED)

    assert await problems(toy, restored) == []
