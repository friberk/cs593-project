"""The forms of use cases and requirements, held on the toy's finished model (the form rules of
`mage_modeling.cases`): a use case is of the whole system, has an actor, and has only the model's
action definitions as its steps; a requirement definition holds its doc and its source, and
nothing else.

Each test alters a copy of the toy's finished model, read by the real OpenSysML tool and held to
the real exact checks; the model unaltered has none of the codes, and each alteration breaks
exactly one place.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
CODES = {"use-case-unformed", "requirement-has-members"}
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"

PAY_FOR_AN_ORDER = "BookshopRequirements::PayForAnOrder"
THE_SUBJECT = (
    "        subject bookshop : Bookshop::Bookshop;\n"
    "        actor requester : BookshopContext::PaymentRequester;\n"
    "        actor cardProvider : BookshopContext::CardProvider;\n"
    "        objective { doc /* The order's card is charged"
)
THE_ACTORS = (
    "        actor requester : BookshopContext::PaymentRequester;\n"
    "        actor cardProvider : BookshopContext::CardProvider;\n"
    "        objective { doc /* The order's card is charged"
)
THE_STEP = "        action chargeOrder : Payments::ChargeOrder;\n"
CHARGE_CAN_BE_REFUNDED = "BookshopRequirements::ChargeCanBeRefunded"
A_SOURCE = (
    '        @Mage::Source { path = "docs/requirements.md"; '
    'quote = "A charge can be refunded through the card provider."; }\n'
)


async def problems(toy: Toy, model: Model) -> list[tuple[str, str]]:
    found = await toy.problems(model, toy.graph, held=HELD)
    return [(code, where) for code, where in found if code in CODES]


async def test_the_toy_has_none_of_the_codes_of_the_forms(toy: Toy) -> None:
    assert await problems(toy, the_toys_finished_model()) == []


async def test_a_use_case_of_a_part_and_not_of_the_system_is_unformed(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        THE_SUBJECT,
        THE_SUBJECT.replace("Bookshop::Bookshop", "Payments::Payments", 1),
    )

    assert await problems(toy, model) == [("use-case-unformed", PAY_FOR_AN_ORDER)]


async def test_a_use_case_with_no_actor_is_unformed(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(), REQUIREMENTS_FILE, THE_ACTORS, THE_ACTORS.split("\n", 2)[2]
    )

    assert await problems(toy, model) == [("use-case-unformed", PAY_FOR_AN_ORDER)]


async def test_a_use_case_with_a_step_of_the_library_and_not_of_the_model_is_unformed(
    toy: Toy,
) -> None:
    model = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        THE_STEP,
        THE_STEP + "        action wait : Actions::Action;\n",
    )

    assert await problems(toy, model) == [("use-case-unformed", PAY_FOR_AN_ORDER)]


async def test_an_attribute_in_a_requirement_definition_is_refused_at_the_attribute(
    toy: Toy,
) -> None:
    model = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        A_SOURCE,
        A_SOURCE + "        attribute limit : ScalarValues::Real;\n",
    )

    assert await problems(toy, model) == [
        ("requirement-has-members", f"{CHARGE_CAN_BE_REFUNDED}::limit")
    ]


async def test_a_subject_in_a_requirement_definition_is_refused_at_the_subject(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        A_SOURCE,
        A_SOURCE + "        subject bookshop : Bookshop::Bookshop;\n",
    )

    assert await problems(toy, model) == [
        ("requirement-has-members", f"{CHARGE_CAN_BE_REFUNDED}::bookshop")
    ]
