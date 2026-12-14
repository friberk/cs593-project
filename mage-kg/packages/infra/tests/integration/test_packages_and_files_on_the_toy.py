"""The exact checks hold where the toy's packages and files lie (task g1.10a): the package each
file holds, a part's definition in its file, what a verification file and the requirements file
may hold, and a stub of a context package inside a part's.

The toy's finished model has none of the four codes. Each test alters a copy of it, read by the
real OpenSysML tool, and the real exact checks give the code the alteration breaks, at its place.
"""

import re

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = held_in("requirements")
LAYOUT_CODES = frozenset(
    {"package-misnamed", "definition-missing", "member-misplaced", "library-misplaced"}
)


async def layout_problems(toy: Toy, files: Model) -> list[tuple[str, str]]:
    """The four codes of the layout rules the whole model's exact checks give."""
    found = await toy.problems(files, toy.graph, held=HELD)
    return [(code, where) for code, where in found if code in LAYOUT_CODES]


def rename_billing_package(files: Model) -> Model:
    """`Billing` becomes `Billings`, in its file and in every definition name that reaches it (a
    feature of the part, `Billing::invoices`, is the part definition's and stays)."""
    renamed = {
        path: re.sub(r"\bBilling::(?=[A-Z])", "Billings::", text) if path != "Mage.sysml" else text
        for path, text in files.items()
    }
    return edited(renamed, "Bookshop/Billing.sysml", "package Billing {", "package Billings {")


async def test_the_toys_finished_model_has_none_of_the_four_codes(toy: Toy) -> None:
    assert await layout_problems(toy, the_toys_finished_model()) == []


async def test_a_renamed_package_is_misnamed_and_leaves_its_file_without_its_definition(
    toy: Toy,
) -> None:
    found = await layout_problems(toy, rename_billing_package(the_toys_finished_model()))

    assert found == [
        ("definition-missing", "Bookshop/Billing.sysml"),
        ("definition-missing", "Bookshop::Bookshop::billing"),
        ("package-misnamed", "Billings"),
    ]


async def test_a_part_s_file_moved_under_another_name_holds_the_wrong_package(toy: Toy) -> None:
    model = the_toys_finished_model()
    moved = {
        (
            "Bookshop/Payments/CardGateway.sysml"
            if path == "Bookshop/Payments/Gateway.sysml"
            else path
        ): text
        for path, text in model.items()
    }

    assert await layout_problems(toy, moved) == [
        ("definition-missing", "Bookshop/Payments/CardGateway.sysml"),
        ("package-misnamed", "Gateway"),
    ]


async def test_an_action_definition_in_a_verification_package_is_misplaced(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        "Bookshop/PaymentsVerification.sysml",
        "package PaymentsVerification {\n",
        "package PaymentsVerification {\n"
        "    action def Helper {\n        doc /* A step. */\n    }\n",
    )

    assert await layout_problems(toy, model) == [
        ("member-misplaced", "PaymentsVerification::Helper")
    ]


async def test_a_part_definition_in_the_requirements_package_is_misplaced(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        "Bookshop/Requirements.sysml",
        "package BookshopRequirements {\n",
        "package BookshopRequirements {\n    part def Stray {\n        doc /* Stray. */\n    }\n",
    )

    assert await layout_problems(toy, model) == [
        ("member-misplaced", "BookshopRequirements::Stray")
    ]


async def test_an_empty_package_named_like_a_context_part_definition_passes(toy: Toy) -> None:
    """Only packages count: `BookshopContext::CardProvider` is a part definition."""
    model = edited(
        the_toys_finished_model(),
        "Bookshop/Payments.sysml",
        "package Payments {\n",
        "package Payments {\n    package CardProvider {}\n",
    )

    assert await layout_problems(toy, model) == []


async def test_an_empty_package_named_like_a_context_package_is_refused(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        "Bookshop.sysml",
        "package BookshopContext {\n",
        "package BookshopContext {\n    package Requests {}\n",
    )
    assert await layout_problems(toy, model) == []

    stubbed = edited(
        model,
        "Bookshop/Payments.sysml",
        "package Payments {\n",
        "package Payments {\n    package Requests {}\n",
    )

    assert await layout_problems(toy, stubbed) == [("library-misplaced", "Payments::Requests")]
