"""What a pass may write, on the toy (the taming of the turns, group 1).

The toy's model as each pass leaves it (the script's writes and edits applied in order) is held to
the exact checks with the real OpenSysML tool reading its facts and the duties that pass holds
(`held`). At the end of each pass it has none of the codes of this rule: `kind-not-allowed`,
`package-named-as-library` and a library refused before its pass. Each copy altered by hand in
the test gives exactly the code its alteration breaks, at its place, and the alteration undone
the code is gone.
"""

from collections.abc import Mapping

import pytest
from mage_infra.testing.toy_derivation import (
    BEHAVIOR_TURNS,
    REQUIREMENTS_TURNS,
    STRUCTURE_TURNS,
    VERIFICATION_TURNS,
)
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

CODES = frozenset({"kind-not-allowed", "package-named-as-library", "library-not-allowed"})

STRUCTURE = frozenset({"parts", "structure"})
BEHAVIOR = STRUCTURE | {"behavior"}
VERIFICATION = BEHAVIOR | {"verification"}
REQUIREMENTS = VERIFICATION | {"requirements"}

BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BOOKSHOP_FILE = "Bookshop.sysml"
PAYMENTS_VERIFICATION_FILE = "Bookshop/PaymentsVerification.sysml"


def structure_model() -> Model:
    return the_toys_model(STRUCTURE_TURNS)


def behavior_model() -> Model:
    return the_toys_model(STRUCTURE_TURNS + BEHAVIOR_TURNS)


def verification_model() -> Model:
    return the_toys_model(STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS)


def requirements_model() -> Model:
    return the_toys_model(
        STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS + REQUIREMENTS_TURNS
    )


def with_the_end_of(files: Mapping[str, str], file: str, old_end: str, text: str) -> Model:
    """A copy of `files` where `text` stands before the last `old_end` of `file`."""
    body = files[file]
    at = body.rindex(old_end)
    return {**files, file: body[:at] + text + body[at:]}


async def found(toy: Toy, files: Mapping[str, str], held: frozenset[str]) -> list[tuple[str, str]]:
    return [
        (code, where)
        for code, where in await toy.problems(files, toy.graph, held=held)
        if code in CODES
    ]


@pytest.mark.parametrize(
    ("make", "held"),
    [
        (structure_model, STRUCTURE),
        (behavior_model, BEHAVIOR),
        (verification_model, VERIFICATION),
        (requirements_model, REQUIREMENTS),
    ],
)
async def test_the_toy_at_the_end_of_each_pass_has_none_of_the_codes(
    toy: Toy, make: type[Model], held: frozenset[str]
) -> None:
    assert await found(toy, make(), held) == []


async def test_an_action_def_in_the_structure_pass_is_refused(toy: Toy) -> None:
    extra = "    action def Extra {\n        doc /* Does something. */\n    }\n"
    altered = with_the_end_of(structure_model(), BILLING_FILE, "}\n", extra)

    assert await found(toy, altered, STRUCTURE) == [("kind-not-allowed", "Billing::Extra")]
    assert await found(toy, altered, BEHAVIOR) == []


async def test_a_flow_in_the_behavior_pass_is_refused(toy: Toy) -> None:
    anchor = "        connection invoicing connect payments.invoices to billing.invoices;\n"
    flow = (
        "        flow invoiceFlow of Billing::Invoice from billing.invoices.invoice "
        "to payments.invoices.invoice;\n"
    )
    altered = edited(behavior_model(), BOOKSHOP_FILE, anchor, anchor + flow)

    (refused,) = await found(toy, altered, BEHAVIOR)
    assert refused[0] == "kind-not-allowed"
    assert await found(toy, behavior_model(), BEHAVIOR) == []


async def test_a_package_named_as_a_library_is_refused(toy: Toy) -> None:
    altered = {
        **structure_model(),
        PAYMENTS_FILE: structure_model()[PAYMENTS_FILE] + "\npackage Actions { }\n",
    }

    assert await found(toy, altered, STRUCTURE) == [("package-named-as-library", "Actions")]


async def test_a_requirement_def_in_the_verification_pass_is_refused(toy: Toy) -> None:
    extra = "    requirement def Extra {\n        doc /* Says something. */\n    }\n"
    altered = with_the_end_of(verification_model(), PAYMENTS_VERIFICATION_FILE, "}\n", extra)

    assert await found(toy, altered, VERIFICATION) == [
        ("kind-not-allowed", "PaymentsVerification::Extra")
    ]
    assert await found(toy, altered, REQUIREMENTS) == []
