"""The rules over pieces on the toy's model (`mage_modeling.pieces`, task g1.10b).

The toy's model is held to the real OpenSysML tool's facts and the real exact checks, as each turn
of its script leaves it, with the writable patterns of that turn's real stage. Each alteration is
made by hand, in the test, on a copy: a piece file the system turn filled, and a piece the part
it belongs to does not use.
"""

from collections.abc import Mapping

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_derivation import (
    PAYMENTS_CUT_TURN,
    SYSTEM,
    TURNS,
    ToyTurn,
)
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.recipe import PartRef
from mage_modeling.stages import STAGES

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PIECE_CODES = ("piece-file-filled", "piece-unused")
BILLING_FILE = "Bookshop/Billing.sysml"
BILLING_DEFINITION = "        doc /* Issues an invoice for every order that has been paid. */\n"
STRAY_PORT = "        port stray;\n"
CHECKOUT_USAGE = "        part checkout : Checkout;\n"
BILLING_USAGE = "        part billing : Billing::Billing;\n"


def part_of(turn: ToyTurn) -> PartRef:
    """The part a turn of the script is at, as the runner names it."""
    if turn.root:
        return PartRef(turn.path, f"{turn.path}.sysml" if turn.path else "", is_root=True)
    return PartRef(turn.path, f"{turn.path}.sysml", is_root=False)


def writable_of(turn: ToyTurn) -> tuple[str, ...]:
    stage = STAGES[turn.stage]
    one = stage.before if turn.kind == "before" else stage.after
    assert one is not None
    return one.writable(part_of(turn))


def definition_of(turn: ToyTurn) -> str | None:
    """The part definition the turn's checks are scoped to; None at the root."""
    if turn.root:
        return None
    name = turn.path.rsplit("/", 1)[-1]
    return f"{name}::{name}"


async def piece_problems_of(
    toy: Toy, files: Mapping[str, str], *, part: str | None, writable: tuple[str, ...] | None
) -> list[tuple[str, str]]:
    """The problems of pieces the exact checks find in the model `files`, as `(code, where)`."""
    documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
    assert await toy.tool.check(documents) == (), "the model is valid"
    facts = await toy.tool.facts(documents)
    found = exact_checks(
        CheckInput(
            problems=(),
            facts=facts,
            kept=frozenset(),
            code=frozenset(),
            ids_before={},
            part=part,
            own_agent_pieces=frozenset(),
            model_files=frozenset(files),
            writable=writable,
        )
    )
    return [(p.code, p.where) for p in found if p.code in PIECE_CODES]


def after_the_system_turn() -> Model:
    system_turn = next(i for i, turn in enumerate(TURNS) if turn.name == SYSTEM)
    return the_toys_model(TURNS[: system_turn + 1])


async def test_the_toys_model_at_each_turns_end_has_no_problem_of_pieces(toy: Toy) -> None:
    for end, turn in enumerate(TURNS, start=1):
        files = the_toys_model(TURNS[:end])

        found = await piece_problems_of(
            toy, files, part=definition_of(turn), writable=writable_of(turn)
        )

        assert found == [], f"after {turn.name}"


async def test_a_port_the_system_turn_wrote_into_a_main_part_file_is_a_piece_file_filled(
    toy: Toy,
) -> None:
    turn = TURNS[0]
    assert turn.name == SYSTEM
    files = edited(
        after_the_system_turn(), BILLING_FILE, BILLING_DEFINITION, BILLING_DEFINITION + STRAY_PORT
    )

    found = await piece_problems_of(toy, files, part=None, writable=writable_of(turn))

    assert found == [("piece-file-filled", "Billing::Billing::stray")]


async def test_the_same_port_is_not_judged_once_the_turn_may_not_write_the_file(toy: Toy) -> None:
    files = edited(
        after_the_system_turn(), BILLING_FILE, BILLING_DEFINITION, BILLING_DEFINITION + STRAY_PORT
    )

    assert await piece_problems_of(toy, files, part=None, writable=("/Bookshop.sysml",)) == []
    assert await piece_problems_of(toy, files, part=None, writable=None) == []


async def test_a_piece_in_place_the_part_does_not_use_is_a_piece_unused_at_the_part(
    toy: Toy,
) -> None:
    cut = next(i for i, turn in enumerate(TURNS) if turn.name == PAYMENTS_CUT_TURN)
    turn = TURNS[cut]
    files = the_toys_model(TURNS[: cut + 1])
    without = edited(files, "Bookshop/Payments.sysml", CHECKOUT_USAGE, "")
    part, writable = definition_of(turn), writable_of(turn)

    assert await piece_problems_of(toy, files, part=part, writable=writable) == []
    assert await piece_problems_of(toy, without, part=part, writable=writable) == [
        ("piece-unused", "Payments::Payments")
    ]


async def test_a_main_part_the_system_does_not_use_is_a_piece_unused_at_the_system(
    toy: Toy,
) -> None:
    files = after_the_system_turn()
    without = edited(files, "Bookshop.sysml", BILLING_USAGE, "")

    assert await piece_problems_of(toy, files, part=None, writable=None) == []
    assert await piece_problems_of(toy, without, part=None, writable=None) == [
        ("piece-unused", "Bookshop::Bookshop")
    ]
