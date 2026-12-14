"""What earlier passes published is kept, on the toy: a behavior turn and the requirements turn
change nothing the run last published, and add to its files only what their `keeps` allows.

The toy's model as its script leaves each pass is held to the real exact checks, with its facts
and those of the version before read by the real OpenSysML tool. Each test alters a copy of the
model in the test; the toy repository and its scripted derivation are untouched.
"""

import pytest
from mage_infra.testing.toy_derivation import (
    ACROSS_REQUEST_TURNS,
    BEHAVIOR_TURNS,
    BESIDE_REQUEST_TURNS,
    BILLING_INVOICE_OUT,
    CONTEXT_PACKAGE,
    CONTEXT_WITH_THE_REQUESTER,
    STRUCTURE_TURNS,
    VERIFICATION_TURNS,
    ToyTurn,
)
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_finished_model, the_toys_model
from mage_modeling.stages import BEHAVIOR, REQUIREMENTS

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

assert BEHAVIOR.after is not None
assert REQUIREMENTS.after is not None
BEHAVIOR_KEEPS = BEHAVIOR.after.keeps
REQUIREMENTS_KEEPS = REQUIREMENTS.after.keeps
KEPT_CODES = ("published-changed", "addition-not-allowed")
BEHAVIOR_HELD = frozenset({"parts", "structure", "behavior"})
"""The duties that hold in the behavior pass, as the runner gives them."""
REQUIREMENTS_HELD = BEHAVIOR_HELD | {"verification", "requirements"}
"""The duties that hold in the requirements pass."""

SYSTEM_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
BILLING_DOC = "        doc /* Issues an invoice for every order that has been paid. */\n"
BILLING_REWORDED = "        doc /* Issues and refunds the invoices of paid orders. */\n"
SYSTEM_DEFINITION = "    part def Bookshop {\n"
AN_ACTION = (
    "    action def PayForOrder {\n        doc /* Pays for an order. */\n    }\n\n"
    + SYSTEM_DEFINITION
)
REQUESTER_DOC_END = "not who they are. */\n"  # the end of the requester's one line of doc
CONTEXT_PARTS = "        part cardProvider : CardProvider;\n"

STRUCTURE = the_toys_model(STRUCTURE_TURNS)
BEHAVIOR_MODEL = the_toys_model(STRUCTURE_TURNS + BEHAVIOR_TURNS)
VERIFIED = the_toys_model(STRUCTURE_TURNS + BEHAVIOR_TURNS + VERIFICATION_TURNS)


@pytest.fixture(scope="module")
def finished() -> Model:
    return the_toys_finished_model()


async def behavior_kept(toy: Toy, model: Model) -> list[tuple[str, str]]:
    """The problems of `model` as the behavior pass's turns are held to the structure pass's
    version."""
    return await toy.problems(
        model, toy.graph, held=BEHAVIOR_HELD, published=STRUCTURE, keeps=BEHAVIOR_KEEPS
    )


async def requirements_kept(toy: Toy, model: Model) -> list[tuple[str, str]]:
    """The problems of `model` as the requirements turn is held to the verification pass's
    version."""
    return await toy.problems(
        model, toy.graph, held=REQUIREMENTS_HELD, published=VERIFIED, keeps=REQUIREMENTS_KEEPS
    )


def kept_only(problems: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [problem for problem in problems if problem[0] in KEPT_CODES]


async def test_the_toys_behavior_pass_keeps_what_its_structure_pass_published(toy: Toy) -> None:
    assert await behavior_kept(toy, BEHAVIOR_MODEL) == []


@pytest.mark.parametrize(
    "ending", [BESIDE_REQUEST_TURNS, ACROSS_REQUEST_TURNS], ids=["beside", "across"]
)
async def test_both_request_endings_keep_what_the_structure_pass_published(
    toy: Toy, ending: tuple[ToyTurn, ...]
) -> None:
    model = the_toys_model(STRUCTURE_TURNS + ending)

    assert kept_only(await behavior_kept(toy, model)) == []


async def test_the_toys_requirements_turn_keeps_what_its_verification_pass_published(
    toy: Toy, finished: Model
) -> None:
    # its `verify` lines, which code writes from a typed answer (plan-g3's 3.12), are no element
    assert await requirements_kept(toy, finished) == []


async def test_billings_doc_reworded_in_the_behavior_pass_is_refused(toy: Toy) -> None:
    model = edited(BEHAVIOR_MODEL, BILLING_FILE, BILLING_DOC, BILLING_REWORDED)

    assert await behavior_kept(toy, model) == [("published-changed", "Billing::Billing")]
    assert await behavior_kept(toy, BEHAVIOR_MODEL) == []  # the alteration undone


async def test_the_invoice_taken_out_of_the_invoice_port_is_refused(toy: Toy) -> None:
    model = edited(BEHAVIOR_MODEL, BILLING_FILE, BILLING_INVOICE_OUT, "")

    assert kept_only(await behavior_kept(toy, model)) == [
        ("published-changed", "Billing::InvoicePort::invoice")
    ]


async def test_an_action_def_written_into_the_systems_file_by_the_requirements_turn_is_refused(
    toy: Toy, finished: Model
) -> None:
    model = edited(finished, SYSTEM_FILE, SYSTEM_DEFINITION, AN_ACTION)

    assert kept_only(await requirements_kept(toy, model)) == [
        ("addition-not-allowed", "Bookshop::PayForOrder")
    ]


async def test_an_attribute_in_the_requirements_turns_actor_def_is_refused(
    toy: Toy, finished: Model
) -> None:
    assert REQUESTER_DOC_END in CONTEXT_WITH_THE_REQUESTER.removeprefix(CONTEXT_PACKAGE)
    with_attribute = REQUESTER_DOC_END + "        attribute name : ScalarValues::String;\n"
    model = edited(finished, SYSTEM_FILE, REQUESTER_DOC_END, with_attribute)

    assert await requirements_kept(toy, model) == [
        ("addition-not-allowed", "BookshopContext::PaymentRequester::name")
    ]


async def test_the_actors_part_in_the_context_as_a_scaffold_would_write_it_passes(
    toy: Toy, finished: Model
) -> None:
    with_part = CONTEXT_PARTS + "        part requester : PaymentRequester;\n"
    model = edited(finished, SYSTEM_FILE, CONTEXT_PARTS, with_part)

    assert kept_only(await requirements_kept(toy, model)) == []
