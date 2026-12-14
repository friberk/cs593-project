"""Changing the code graph changes what MAGE accepts of why a part's pieces are separate (plan-g2's
T21, the proof of T11's rules, spec section 7).

The toy's model as the structure pass leaves it is held to the pairs of each part's pieces that
need a reason why they are separate pieces (`separation-unstated`, `statement-unneeded`), with the
real OpenSysML tool reading its facts and the real run files folding the frozen graph's relations
onto each piece's files. Each test alters a copy of that model, or a copy of the frozen
`graph.json`, in the test: the toy repository and its scripted derivation are untouched.

In the toy, the system's pieces Billing and Payments are related by Payments' call into Billing,
the one pair at the root, so it carries all the relations between them and needs a reason: the
system states it (`BOOKSHOP_SEPARATE`). Inside Payments, Checkout calls Gateway: Payments states
why they are separate (`PAYMENTS_SEPARATE`).
"""

from collections.abc import Mapping

import pytest
from mage_infra.testing.toy_derivation import BOOKSHOP_SEPARATE, PAYMENTS_SEPARATE
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure"})
"""The duties that hold once the structure pass has run."""

BOOKSHOP = "Bookshop::Bookshop"
PAYMENTS = "Payments::Payments"
BOOKSHOP_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"

CHECKOUT_CODE = "services/payments/*.py"
GATEWAY_CODE = "services/payments/gateway/"


def without_the_systems_statement(files: Mapping[str, str]) -> Model:
    return edited(files, BOOKSHOP_FILE, BOOKSHOP_SEPARATE, "")


async def test_every_pair_of_the_toys_model_that_needs_a_reason_has_one(toy: Toy) -> None:
    model = the_toys_model()
    assert BOOKSHOP_SEPARATE in model[BOOKSHOP_FILE]
    assert PAYMENTS_SEPARATE in model[PAYMENTS_FILE]

    needed = {part.part.part: part.needed for part in await toy.separations(model, toy.graph)}
    assert needed == {
        BOOKSHOP: (("Billing::Billing", PAYMENTS),),
        PAYMENTS: (("Gateway::Gateway", "Payments::Checkout"),),
    }
    assert await toy.problems(model, toy.graph, held=HELD, separations=True) == []


async def test_without_the_systems_statement_its_pair_is_unstated(toy: Toy) -> None:
    model = without_the_systems_statement(the_toys_model())

    assert await toy.problems(model, toy.graph, held=HELD, separations=True) == [
        ("separation-unstated", BOOKSHOP)
    ]


async def test_the_systems_statement_with_an_empty_reason_leaves_its_pair_unstated(
    toy: Toy,
) -> None:
    empty = '        @Mage::Separate { one = "Billing"; other = "Payments"; reason = ""; }\n'
    model = edited(the_toys_model(), BOOKSHOP_FILE, BOOKSHOP_SEPARATE, empty)

    assert await toy.problems(model, toy.graph, held=HELD, separations=True) == [
        ("separation-unstated", BOOKSHOP)
    ]


async def test_the_separations_are_not_held_unless_asked_for(toy: Toy) -> None:
    model = without_the_systems_statement(the_toys_model())

    assert await toy.problems(model, toy.graph, held=HELD) == []


async def test_without_the_payments_to_billing_relations_the_systems_statement_is_unneeded(
    toy: Toy,
) -> None:
    graph = toy.without_relations()

    needed = {
        part.part.part: part.needed for part in await toy.separations(the_toys_model(), graph)
    }
    assert needed[BOOKSHOP] == ()
    assert await toy.problems(the_toys_model(), graph, held=HELD, separations=True) == [
        ("connection-unbacked", "Bookshop::Bookshop::invoicing"),
        ("statement-unneeded", BOOKSHOP),
    ]


async def test_without_the_checkout_to_gateway_relations_payments_statement_is_unneeded(
    toy: Toy,
) -> None:
    graph = toy.without_relations(CHECKOUT_CODE, GATEWAY_CODE)

    needed = {
        part.part.part: part.needed for part in await toy.separations(the_toys_model(), graph)
    }
    assert needed[PAYMENTS] == ()
    assert await toy.problems(the_toys_model(), graph, held=HELD, separations=True) == [
        ("connection-unbacked", "Payments::Payments::charging"),
        ("statement-unneeded", PAYMENTS),
    ]
