"""A request to another part, followed to the published version (spec 6.3 and 7): the toy derived
in a real engine process whose coding agent is the scripted ACP agent (`derive_harness.py`), and
OpenSysML, DBOS, the SQLite model store and the session runner real, playing an ending of the
behavior pass in which an action needs an item that Billing's `InvoicePort` lacks. The asker's
result holds the request, which MAGE carries, round by round, to Billing and back to the one who
asked, and the published model has the item and its use.

The scripted agent's reviews object to nothing, so these tests show that the runner carries
the rounds and that the scripts are valid models, not that a real reviewer holds the rule.

Each test is a whole derivation of its own, with its own script.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mage_engine.testing.client import LiveEngine
from mage_engine.testing.daemon import EngineLauncher
from mage_engine.testing.published import files_at, versions
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.testing.derive_folder import first_prompts, piece_of, prompts
from mage_infra.testing.toy_derivation import (
    ACROSS_REQUEST_TURNS,
    ACROSS_SPECIFICATION_TURNS,
    BESIDE_REQUEST_TURNS,
    BESIDE_SPECIFICATION_TURNS,
    BILLING_ANSWER_TURN,
    BILLING_BEHAVIOR_TURN,
    GATEWAY_AGAIN_TURN,
    GATEWAY_BEHAVIOR_TURN,
    PAYMENTS_AGAIN_TURN,
    PAYMENTS_BEHAVIOR_TURN,
    PAYMENTS_DONE_TURN,
    REQUIREMENTS_TURNS,
    ROOT_AGAIN_TURN,
    ROOT_BEHAVIOR_TURN,
    ROOT_DONE_TURN,
    STRUCTURE_TURNS,
    VERIFICATION_TURNS,
    ToyTurn,
    placed,
    script,
)
from mage_infra.testing.toy_model import action_body, sends
from mage_infra.testing.toy_repo import write_toy_repo

type Json = Any
type DerivingEngine = Callable[..., LiveEngine]

RUN_DEADLINE_S = 360.0
"""A whole derivation of the toy with the rounds of a request, on a loaded machine."""

ASKED_OF_BILLING = ("Billing::InvoicePort", "settled")
"""What the instruction MAGE gives Billing, for the request it carries, names."""


@dataclass(frozen=True)
class Derived:
    """What a derivation left: its run as the engine ended it, the repository's folder, the
    folder of the scripted agent's script and the harness's logs, and the turns the script
    played."""

    run: Json
    repo: Path
    script: Path
    turns: tuple[ToyTurn, ...]

    @property
    def store(self) -> Path:
        return RepoMageLayout(self.repo).history


async def derive(folder: Path, deriving: DerivingEngine, turns: tuple[ToyTurn, ...]) -> Derived:
    """The toy derived in a real engine whose scripted agent plays `turns`, to the run's end."""
    toy, played = folder / "toy", folder / "script"
    write_toy_repo(toy)
    with EngineLauncher(folder) as launcher:
        engine = deriving(launcher, placed(script(turns), toy), played)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
        finally:
            await engine.stop()
    return Derived(ended, toy, played, turns)


def asked(derived: Derived, pass_name: str) -> list[str]:
    """The turns of the pass in the order the engine first prompted their pieces of work, by
    their names, from the harness's log of every prompt (`PROMPTS`)."""
    names = {turn.name for turn in derived.turns if turn.pass_name == pass_name}
    return [piece for piece in first_prompts(derived.script) if piece in names]


ROUND_0 = {BILLING_BEHAVIOR_TURN, GATEWAY_BEHAVIOR_TURN, PAYMENTS_BEHAVIOR_TURN}
"""The pieces' turns of the pass's first round: the pass runs the root's pieces all at once, so
Billing's turn runs beside Payments' branch, in no fixed order with it."""


def in_rounds(order: list[str]) -> tuple[set[str], list[str]]:
    """The turns asked, as round 0's pieces' turns, then every later turn in its order. Within
    round 0 only one order is fixed: Gateway's turn before Payments', a part's after its pieces'."""
    first, later = order[: len(ROUND_0)], order[len(ROUND_0) :]
    if GATEWAY_BEHAVIOR_TURN in first and PAYMENTS_BEHAVIOR_TURN in first:
        assert first.index(GATEWAY_BEHAVIOR_TURN) < first.index(PAYMENTS_BEHAVIOR_TURN), order
    return set(first), later


def told(derived: Derived, conversation: str, opening: str) -> list[str]:
    """The paragraphs that open with these words in the prompts MAGE sent the pieces of work of
    the conversation (`behavior/Bookshop/Billing`: its part's in that pass), reviews left out."""
    found: list[str] = []
    for sent in prompts(derived.script):
        piece = piece_of(sent["text"])
        if piece is None or not piece.startswith(f"{conversation}/"):
            continue
        for paragraph in sent["text"].split("\n\n"):
            if paragraph.startswith(opening) and paragraph not in found:
                found.append(paragraph)
    return found


REQUEST_OPENS = "A request for your own file, from "
"""How the instruction MAGE gives an owner, for a request it carries, begins."""

ANSWER_OPENS = "Your request is answered: "
"""How the instruction MAGE gives an asker, once the owner has had its turn, begins."""


AFTER_BEHAVIOR = VERIFICATION_TURNS + REQUIREMENTS_TURNS
"""The verification and requirements passes, as the toy's script plays them after either ending;
each ending then plays its own specification pass (`BESIDE_SPECIFICATION_TURNS`,
`ACROSS_SPECIFICATION_TURNS`), which leaves unspecified the parts the request changed."""


def published(derived: Derived) -> dict[str, str]:
    """The model files of the run's last published version, its views pass's, which holds what
    the behavior pass published."""
    (version, run, pass_name), *_ = versions(derived.store)
    assert (run, pass_name) == (derived.run["id"], "views")
    return files_at(derived.store, version)


async def test_a_request_to_the_part_beside_is_answered_and_then_used(
    tmp_path: Path, deriving: DerivingEngine
) -> None:
    derived = await derive(
        tmp_path,
        deriving,
        STRUCTURE_TURNS + BESIDE_REQUEST_TURNS + AFTER_BEHAVIOR + BESIDE_SPECIFICATION_TURNS,
    )

    assert derived.run["status"] == "succeeded", derived.run["error"]
    model = published(derived)
    assert "in item settled : SettledAmount;" in model["Bookshop/Billing.sysml"]
    asking = sends(action_body(model["Bookshop/Payments.sysml"], "ChargeOrder"))
    assert any("Billing::SettledAmount" in one and "via invoices" in one for one in asking)
    # MAGE gave Billing the request, and gave Payments the answer
    (request,) = told(derived, "behavior/Bookshop/Billing", REQUEST_OPENS)
    assert all(word in request for word in ASKED_OF_BILLING)
    (answer,) = told(derived, "behavior/Bookshop/Payments", ANSWER_OPENS)
    assert all(word in answer for word in ASKED_OF_BILLING)
    # the owner's round before the asker's, each after the root's turn that named it
    assert in_rounds(asked(derived, "behavior")) == (
        ROUND_0,
        [
            ROOT_BEHAVIOR_TURN,
            BILLING_ANSWER_TURN,
            ROOT_AGAIN_TURN,
            PAYMENTS_AGAIN_TURN,
            ROOT_DONE_TURN,
        ],
    )


async def test_a_request_across_two_branches_reaches_the_published_version(
    tmp_path: Path, deriving: DerivingEngine
) -> None:
    derived = await derive(
        tmp_path,
        deriving,
        STRUCTURE_TURNS + ACROSS_REQUEST_TURNS + AFTER_BEHAVIOR + ACROSS_SPECIFICATION_TURNS,
    )

    assert derived.run["status"] == "succeeded", derived.run["error"]
    model = published(derived)
    assert "in item settled : SettledAmount;" in model["Bookshop/Billing.sysml"]
    asking = sends(action_body(model["Bookshop/Payments/Gateway.sysml"], "HandleCharge"))
    assert any("Billing::SettledAmount" in one and "via charges" in one for one in asking)
    # MAGE gave Billing the request, and carried the answer to Gateway through Payments
    (request,) = told(derived, "behavior/Bookshop/Billing", REQUEST_OPENS)
    assert all(word in request for word in ASKED_OF_BILLING)
    (answer,) = told(derived, "behavior/Bookshop/Payments/Gateway", ANSWER_OPENS)
    assert all(word in answer for word in ASKED_OF_BILLING)
    # Payments only passes the request on; then the owner's round, then the asker's, reached
    # through Payments in a round inside Payments' own
    assert in_rounds(asked(derived, "behavior")) == (
        ROUND_0,
        [
            ROOT_BEHAVIOR_TURN,
            BILLING_ANSWER_TURN,
            ROOT_AGAIN_TURN,
            PAYMENTS_AGAIN_TURN,
            GATEWAY_AGAIN_TURN,
            PAYMENTS_DONE_TURN,
            ROOT_DONE_TURN,
        ],
    )
