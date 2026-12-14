"""A request's answer held by code, on the toy (taming the turns, 3.18).

The toy's two request endings, as the real OpenSysML tool reads them (only it reads an action's
steps): Billing's turn, given the request for `in item settled : SettledAmount` on its
`InvoicePort`, is sent back until the port definition has it; the asker's turn, given the answer,
is sent back until its action sends a `Billing::SettledAmount` (Payments through `invoices`,
Gateway through its own `charges`). Each test alters a copy of the finished model.
"""

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_derivation import (
    CHARGE_ORDER_ASKS,
    CHARGE_ORDER_SETTLES,
    CHARGE_PORT_OK,
    CHARGE_PORT_SETTLED,
    HANDLE_CHARGE_ANSWERS,
    HANDLE_CHARGE_SETTLES,
    INVOICE_PORT_HEAD,
    INVOICE_PORT_SETTLED,
)
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_finished_model
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.requests import Asked, Direction, answer_refusal

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", False)


def request(asker: PartRef, asked_by: str, *, answered: bool, direction: Direction = "in") -> Asked:
    return Asked(
        asker=asker.path,
        owner=BILLING.path,
        element="Billing::InvoicePort",
        direction=direction,
        item="settled",
        item_type="Billing::SettledAmount",
        asked_by=asked_by,
        answered=answered,
    )


async def refusal(toy: Toy, model: Model, part: PartRef, given: Asked) -> tuple[str, ...]:
    """What the gate's refusal says of a round of `part` that was given `given` as its own."""
    documents = tuple(SysmlDocument(path, model[path]) for path in sorted(model))
    return answer_refusal(
        ScaffoldInput(
            part=part,
            facts=await toy.tool.facts(documents),
            documents=documents,
            tests=frozenset(),
            own_tests=None,
            pairs=None,
            result={"summary": "Done.", "again": [], "requests": [], "declined": []},
            own_requests=(given.to_json(),),
        )
    )


def settled(model: Model) -> Model:
    """Billing's answer: `SettledAmount` and `in item settled` on its `InvoicePort`."""
    return edited(model, BILLING.file, INVOICE_PORT_HEAD, INVOICE_PORT_SETTLED)


async def test_billings_turn_is_sent_back_until_its_port_definition_has_the_item(
    toy: Toy,
) -> None:
    asked = request(PAYMENTS, "Payments::ChargeOrder", answered=False)
    (sentence,) = await refusal(toy, the_toys_finished_model(), BILLING, asked)
    assert "still lacks `in item settled : Billing::SettledAmount;`" in sentence
    assert await refusal(toy, settled(the_toys_finished_model()), BILLING, asked) == ()


@pytest.mark.parametrize("direction", ["in", "out"])
async def test_billings_inout_item_answers_a_request_of_either_direction(
    toy: Toy, direction: Direction
) -> None:
    asked = request(PAYMENTS, "Payments::ChargeOrder", answered=False, direction=direction)
    inout = INVOICE_PORT_SETTLED.replace("in item settled", "inout item settled")
    model = edited(the_toys_finished_model(), BILLING.file, INVOICE_PORT_HEAD, inout)
    assert await refusal(toy, model, BILLING, asked) == ()


async def test_payments_turn_is_sent_back_until_charge_order_sends_the_settled_amount(
    toy: Toy,
) -> None:
    asked = request(PAYMENTS, "Payments::ChargeOrder", answered=True)
    answered = settled(the_toys_finished_model())
    (sentence,) = await refusal(toy, answered, PAYMENTS, asked)
    assert "`Payments::ChargeOrder` does not yet accept or send `Billing::SettledAmount`" in (
        sentence
    )
    used = edited(answered, PAYMENTS.file, CHARGE_ORDER_ASKS, CHARGE_ORDER_SETTLES)
    assert await refusal(toy, used, PAYMENTS, asked) == ()


async def test_gateways_turn_passes_once_handle_charge_sends_it_through_its_own_port(
    toy: Toy,
) -> None:
    asked = request(GATEWAY, "Gateway::HandleCharge", answered=True)
    answered = settled(the_toys_finished_model())
    assert len(await refusal(toy, answered, GATEWAY, asked)) == 1
    used = edited(
        edited(answered, GATEWAY.file, CHARGE_PORT_OK, CHARGE_PORT_SETTLED),
        GATEWAY.file,
        HANDLE_CHARGE_ANSWERS,
        HANDLE_CHARGE_SETTLES,
    )
    assert await refusal(toy, used, GATEWAY, asked) == ()
