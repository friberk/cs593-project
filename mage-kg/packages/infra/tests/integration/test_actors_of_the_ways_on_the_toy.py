"""The outside parts a use case's ways go through are its actors (`actor-missing`, the rule of
`mage_modeling.ways`), held on the toy's finished model.

Each test alters a copy of the toy's model, read by the real OpenSysML tool (performs are read by
the real tool only) and held to the real exact checks with the duties of the requirements pass.
The toy as its script leaves it connects no outside part, so nothing is required of it. With the
card provider given a port and connected in the context to a port of the system that is bound to
the gateway's provider-side port, the ways in of both use cases (Checkout's `ChargeOrder` and
`Refund`, through the gateway piece's `HandleCharge`) go through the card provider: each use case
without it as an actor is refused, and with it passes.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

AFTER_REQUIREMENTS = held_in("requirements")
SYSTEM_FILE = "Bookshop.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"

PAY_FOR_AN_ORDER = "BookshopRequirements::PayForAnOrder"
REFUND_A_CHARGE = "BookshopRequirements::RefundACharge"
THE_CARD_PROVIDER = "        actor cardProvider : BookshopContext::CardProvider;\n"
# what follows the actor in each use case, so that the edit finds it once
AFTER_THE_ACTOR = {
    PAY_FOR_AN_ORDER: "        objective { doc /* The order's card is charged",
    REFUND_A_CHARGE: "        objective { doc /* The charge is refunded",
}


async def missing(toy: Toy, model: Model) -> list[tuple[str, str]]:
    found = await toy.problems(model, toy.graph, held=AFTER_REQUIREMENTS)
    return [(code, where) for code, where in found if code == "actor-missing"]


def with_the_card_provider_connected(model: Model) -> Model:
    """The toy's model with a port def `Gateway::CardPort`, the gateway's `provider` port bound in
    its perform of `HandleCharge`, a port `cards` on the system bound to it, and a named context
    connection from that port to a port of the card provider."""
    model = edited(
        model,
        GATEWAY_FILE,
        "    action def HandleCharge {",
        "    port def CardPort {\n"
        "        doc /* Where the card provider is asked for a charge or a refund. */\n"
        "        out item charge : Charge;\n"
        "        in attribute ok : ScalarValues::Boolean;\n"
        "    }\n\n"
        "    action def HandleCharge {",
    )
    model = edited(
        model,
        GATEWAY_FILE,
        "        in port charges : ChargePort;\n        attribute ok",
        "        in port charges : ChargePort;\n        in port provider : CardPort;\n"
        "        attribute ok",
    )
    model = edited(
        model,
        GATEWAY_FILE,
        "            in port charges = Gateway::charges;\n",
        "            in port charges = Gateway::charges;\n"
        "            in port provider = Gateway::provider;\n",
    )
    model = edited(
        model,
        GATEWAY_FILE,
        "        port charges : ChargePort;\n        @Mage",
        "        port charges : ChargePort;\n        port provider : CardPort;\n        @Mage",
    )
    model = edited(
        model,
        SYSTEM_FILE,
        "        bind payments.paymentRequests = paymentRequests;\n",
        "        bind payments.paymentRequests = paymentRequests;\n"
        "        port cards : Gateway::CardPort;\n"
        "        bind payments.gateway.provider = cards;\n",
    )
    model = edited(
        model,
        SYSTEM_FILE,
        "cards through. */\n",
        "cards through. */\n        port cards : ~Gateway::CardPort;\n",
    )
    return edited(
        model,
        SYSTEM_FILE,
        "        part cardProvider : CardProvider;\n",
        "        part cardProvider : CardProvider;\n"
        "        connection carding connect bookshop.cards to cardProvider.cards;\n",
    )


def without_the_card_provider(model: Model, use_case: str) -> Model:
    """`model` with the actor `cardProvider` taken out of `use_case`."""
    after = AFTER_THE_ACTOR[use_case]
    return edited(model, REQUIREMENTS_FILE, THE_CARD_PROVIDER + after, after)


async def test_the_toy_connects_no_outside_part_so_none_is_required(toy: Toy) -> None:
    finished = the_toys_finished_model()

    assert await missing(toy, finished) == []
    assert await missing(toy, without_the_card_provider(finished, PAY_FOR_AN_ORDER)) == []


async def test_with_the_card_provider_connected_the_toys_use_cases_pass_as_they_stand(
    toy: Toy,
) -> None:
    assert await missing(toy, with_the_card_provider_connected(the_toys_finished_model())) == []


async def test_paying_for_an_order_without_the_card_provider_is_refused(toy: Toy) -> None:
    connected = with_the_card_provider_connected(the_toys_finished_model())

    refused = without_the_card_provider(connected, PAY_FOR_AN_ORDER)

    assert await missing(toy, refused) == [("actor-missing", PAY_FOR_AN_ORDER)]


async def test_refunding_a_charge_without_the_card_provider_is_refused(toy: Toy) -> None:
    connected = with_the_card_provider_connected(the_toys_finished_model())

    refused = without_the_card_provider(connected, REFUND_A_CHARGE)

    assert await missing(toy, refused) == [("actor-missing", REFUND_A_CHARGE)]
