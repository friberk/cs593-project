"""The toy's turns as a script for the scripted agent (`toy_derivation.script`): each turn's
steps are its first prompt, each turn's review objects to nothing, a specification's second look
changes nothing, and a replay places the repository where an ask marks it (`placed`)."""

import json
from pathlib import Path

from mage_infra.agents.work import STOPPED
from mage_infra.testing import agent_script
from mage_infra.testing.toy_derivation import (
    PAYMENTS_CONNECT_ROUND,
    PAYMENTS_CONNECT_TURN,
    SCRIPT,
    TRY_THE_KEY,
    TURNS,
    ToyTurn,
    placed,
    read_repository,
    script,
    stuck_then_corrected,
)
from mage_infra.testing.toy_model import edited, the_toys_fills, the_toys_finished_model
from mage_modeling.library import MAGE_FILE, MAGE_SYSML

NAME = "structure/Bookshop/Billing/structure.before.0"


def test_the_scripts_edits_and_writes_leave_the_toys_finished_model_and_its_fills() -> None:
    files = {MAGE_FILE: MAGE_SYSML}
    for prompts in script(TURNS).values():
        for prompt in prompts:
            for step in prompt:
                if step["kind"] == "write":
                    files[step["path"]] = step["content"]
                elif step["kind"] == "edit":
                    files = edited(files, step["path"], step["old"], step["new"])

    assert {p: t for p, t in files.items() if p.endswith(".sysml")} == the_toys_finished_model()
    assert {p: t for p, t in files.items() if p.endswith(".tla")} == the_toys_fills()


def test_the_toys_script_has_each_turns_prompts_and_review_and_reaches_the_agent_as_json() -> None:
    assert list(SCRIPT) == [
        key for turn in TURNS for key in (turn.name, f"{turn.name}{agent_script.REVIEW_KEY}")
    ]
    assert [len(SCRIPT[turn.name]) for turn in TURNS] == [1 for _ in TURNS]
    assert json.loads(json.dumps(SCRIPT)) == SCRIPT


def test_the_stuck_variant_differs_from_the_toys_script_only_in_payments_connecting_piece() -> None:
    variant = stuck_then_corrected()
    (connecting,) = SCRIPT[PAYMENTS_CONNECT_TURN]
    read_gateway, *tying, result = connecting
    review = f"{PAYMENTS_CONNECT_TURN}{agent_script.REVIEW_KEY}"
    round_review = f"{PAYMENTS_CONNECT_ROUND}{agent_script.REVIEW_KEY}"
    changed = {PAYMENTS_CONNECT_TURN, review, PAYMENTS_CONNECT_ROUND, round_review}

    assert f"{PAYMENTS_CONNECT_TURN}#verify1" == PAYMENTS_CONNECT_ROUND
    assert {k: v for k, v in variant.items() if k not in changed} == {
        k: v for k, v in SCRIPT.items() if k not in changed
    }
    # the piece submits its result untied twice: refused, then stopped, so it ends stuck
    assert variant[PAYMENTS_CONNECT_TURN] == [
        [
            read_gateway,
            {**result, "expect": "relation-untied"},
            {**result, "expect": STOPPED},
        ]
    ]
    assert review not in variant  # a piece that ends stuck is not reviewed
    # the correction round MAGE's gate starts ties the pair, and is reviewed as any piece
    assert variant[PAYMENTS_CONNECT_ROUND] == [[*tying, result]]
    assert variant[round_review] == SCRIPT[review]
    assert json.loads(json.dumps(variant)) == variant


def test_every_turns_review_objects_to_nothing_and_ends() -> None:
    review = script([ToyTurn(NAME, ())])[f"{NAME}{agent_script.REVIEW_KEY}"]

    assert review == [
        [
            agent_script.tool("objections", verdict="satisfied", objections=[], expect="Recorded"),
            agent_script.end(),
        ]
    ]


def test_a_specification_turn_has_one_prompt_with_no_second_look() -> None:
    name = "specification/Bookshop/Billing/specification.after.0"

    prompts = script([ToyTurn(name, (agent_script.read("Bookshop/Billing/Billing.tla"),))])[name]

    assert prompts == [[agent_script.read("Bookshop/Billing/Billing.tla")]]


def test_placing_the_script_puts_the_repository_where_its_asks_mark_it() -> None:
    marked = script([ToyTurn(NAME, (TRY_THE_KEY, read_repository("README.md")))])

    found = placed(marked, Path("/toy/repository"))

    assert found[NAME] == [
        [
            agent_script.ask("read", "/toy/repository/.env", expect="refused"),
            agent_script.tool("read", requests=[{"path": "README.md"}]),
        ]
    ]
    assert found[f"{NAME}{agent_script.REVIEW_KEY}"] == marked[f"{NAME}{agent_script.REVIEW_KEY}"]
