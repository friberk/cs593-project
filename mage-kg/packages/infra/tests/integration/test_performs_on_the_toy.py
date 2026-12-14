"""Who performs an action, on the toy (taming the turns, g1.18): every port an action takes is bound
to a port of its performer, every action definition is performed, and no behavior lies outside the
system. A part with pieces may perform what arrives at it (rulings R40).

The toy's finished model is held to the exact checks of the whole model by the real OpenSysML
tool, which alone reads performs. Each test alters a copy in the test.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

AFTER_REQUIREMENTS = held_in("requirements")
CODES = {
    "perform-misbound",
    "action-unperformed",
    "behavior-outside",
}
SYSTEM_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
CHECKOUT = "Payments::Checkout"
REFUND_PERFORM = """\
        perform action refund : Refund {
            in port paymentRequests = Checkout::paymentRequests;
            in port gateway = Checkout::gateway;
        }
"""
CHARGE_INVOICES = "            in port invoices = Checkout::invoices;\n"
BILLING_PERFORM = """\
        perform action issueInvoice : IssueInvoice {
            in port invoices = Billing::invoices;
        }
"""


async def problems(toy: Toy, model: Model) -> list[tuple[str, str]]:
    found = await toy.problems(model, toy.graph, held=AFTER_REQUIREMENTS)
    return [(code, where) for code, where in found if code in CODES]


async def test_the_toys_finished_model_has_none_of_the_codes(toy: Toy) -> None:
    assert await problems(toy, the_toys_finished_model()) == []


async def test_checkout_with_its_refund_perform_removed_leaves_refund_unperformed(
    toy: Toy,
) -> None:
    model = edited(the_toys_finished_model(), PAYMENTS_FILE, REFUND_PERFORM, "")

    assert await problems(toy, model) == [("action-unperformed", "Payments::Refund")]


async def test_charge_order_with_its_invoices_port_unbound_is_misbound(toy: Toy) -> None:
    model = edited(the_toys_finished_model(), PAYMENTS_FILE, CHARGE_INVOICES, "")

    assert await problems(toy, model) == [("perform-misbound", f"{CHECKOUT}::chargeOrder")]


async def test_billings_perform_moved_to_the_system_is_held_only_to_its_binding(
    toy: Toy,
) -> None:
    without = edited(the_toys_finished_model(), BILLING_FILE, BILLING_PERFORM, "")
    model = edited(
        without,
        SYSTEM_FILE,
        "        part payments : Payments::Payments;\n",
        "        part payments : Payments::Payments;\n"
        "        perform action issueInvoice : Billing::IssueInvoice {\n"
        "            in port invoices = Bookshop::paymentRequests;\n"
        "        }\n",
    )

    # a part with pieces may perform (rulings R40); but the system has no port typed
    # `Billing::InvoicePort`, and the one it is bound to is typed otherwise than the action
    # takes it (rulings R39)
    assert await problems(toy, model) == [("perform-misbound", "Bookshop::Bookshop::issueInvoice")]


async def test_an_action_definition_in_the_context_is_behavior_outside(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        SYSTEM_FILE,
        "package BookshopContext {\n",
        "package BookshopContext {\n    action def Wait;\n",
    )

    assert await problems(toy, model) == [("behavior-outside", "BookshopContext::Wait")]


async def test_the_alteration_undone_the_code_is_gone(toy: Toy) -> None:
    altered = edited(the_toys_finished_model(), PAYMENTS_FILE, CHARGE_INVOICES, "")
    restored = edited(
        altered,
        PAYMENTS_FILE,
        "        perform action chargeOrder : ChargeOrder {\n",
        "        perform action chargeOrder : ChargeOrder {\n" + CHARGE_INVOICES,
    )

    assert await problems(toy, restored) == []
