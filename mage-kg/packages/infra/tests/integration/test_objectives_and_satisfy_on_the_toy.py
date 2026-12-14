"""Objectives, untyped members, a `verify` written too early and a `satisfy` by a definition,
held on the toy's model (the case rules of `mage_modeling.cases`).

Each test alters a copy of the toy's model, read by the real OpenSysML tool and held to the real
exact checks: the model as a pass leaves it has none of the codes, and each alteration breaks
exactly one place.
"""

import pytest
from mage_infra.testing.toy_derivation import (
    BEHAVIOR_TURNS,
    STRUCTURE_TURNS,
    VERIFICATION_TURNS,
)
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    held_in,
    the_toys_finished_model,
    the_toys_model,
)

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

AFTER_VERIFICATION = held_in("verification")
AFTER_REQUIREMENTS = held_in("requirements")
CODES = {
    "use-case-unformed",
    "actor-not-outside",
    "verification-early",
    "satisfy-by-definition",
}
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
BILLING_VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"

BILLING_CASE = "BillingVerification::InvoiceNumbering"
PAY_FOR_AN_ORDER = "BookshopRequirements::PayForAnOrder"
REFUND_A_CHARGE = "BookshopRequirements::RefundACharge"
BILLING_SUBJECT = "        subject billing : Billing::Billing;\n"
THE_OBJECTIVE = (
    "        objective { doc /* The order's card is charged and its invoice, with a number, is "
    "handed back; a declined charge is answered as not done. */ }\n"
)
THE_REFUND = "        action refund : Payments::Refund;\n"


def after_the_verification_pass() -> Model:
    return the_toys_model(STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS)


async def problems(toy: Toy, model: Model, held: frozenset[str]) -> list[tuple[str, str]]:
    found = await toy.problems(model, toy.graph, held=held)
    return [(code, where) for code, where in found if code in CODES]


async def test_the_toy_at_the_end_of_each_pass_has_none_of_the_codes(toy: Toy) -> None:
    assert await problems(toy, after_the_verification_pass(), AFTER_VERIFICATION) == []
    assert await problems(toy, the_toys_finished_model(), AFTER_REQUIREMENTS) == []


async def test_an_objective_written_in_the_verification_pass_is_early(toy: Toy) -> None:
    model = edited(
        after_the_verification_pass(),
        BILLING_VERIFICATION_FILE,
        BILLING_SUBJECT,
        BILLING_SUBJECT + "        objective { }\n",
    )

    assert await problems(toy, model, AFTER_VERIFICATION) == [("verification-early", BILLING_CASE)]


async def test_a_verify_is_early_until_the_requirements_pass_has_run(toy: Toy) -> None:
    # the requirement a `verify` names exists only in the requirements pass's model, so the
    # finished model is held as if that pass had not run
    finished = the_toys_finished_model()

    assert await problems(toy, finished, AFTER_VERIFICATION) == [
        ("verification-early", BILLING_CASE),
        ("verification-early", "PaymentsVerification::ChargingAndRefunding"),
    ]
    assert await problems(toy, finished, AFTER_REQUIREMENTS) == []


async def test_a_use_case_without_its_objective_is_unformed(toy: Toy) -> None:
    model = edited(the_toys_finished_model(), REQUIREMENTS_FILE, THE_OBJECTIVE, "")

    assert await problems(toy, model, AFTER_REQUIREMENTS) == [
        ("use-case-unformed", PAY_FOR_AN_ORDER)
    ]


async def test_a_satisfy_written_in_a_part_definition_is_refused_at_the_requirement(
    toy: Toy,
) -> None:
    # OpenSysML refuses `satisfy r by <a part def>`: a satisfy of a definition is one written in
    # it, with no `by`
    model = edited(
        the_toys_finished_model(),
        "Bookshop.sysml",
        "        part payments : Payments::Payments;\n",
        "        part payments : Payments::Payments;\n"
        "        satisfy BookshopRequirements::chargeCanBeRefunded;\n",
    )

    assert await problems(toy, model, AFTER_REQUIREMENTS) == [
        ("satisfy-by-definition", "BookshopRequirements::ChargeCanBeRefunded")
    ]


async def test_an_untyped_actor_is_not_outside_while_an_untyped_step_is_unformed(
    toy: Toy,
) -> None:
    with_an_actor = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        THE_REFUND,
        THE_REFUND + "        actor observer;\n",
    )
    with_a_step = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        THE_REFUND,
        THE_REFUND + "        action settle;\n",
    )

    assert await problems(toy, with_an_actor, AFTER_REQUIREMENTS) == [
        ("actor-not-outside", REFUND_A_CHARGE)
    ]
    assert await problems(toy, with_a_step, AFTER_REQUIREMENTS) == [
        ("use-case-unformed", REFUND_A_CHARGE)
    ]
