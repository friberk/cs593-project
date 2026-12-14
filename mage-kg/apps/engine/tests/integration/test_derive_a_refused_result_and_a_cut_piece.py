"""What the flow does with a piece of work the session runner ends, on a real engine
(`derive_harness.py`, the scripted ACP agent playing a variant of
`mage_infra.testing.toy_derivation`'s script):

- a connecting piece whose result names a piece that does not exist (`Ghost`) twice is stopped
  by its own `submit` and ends `unsatisfied` with that result; the flow holds the result to the
  same rules and sends the refusal back as a correction round, a new session, which names only
  real pieces and publishes, or repeats it, and the run ends `derive-turn-stuck` naming it;
- a cutting piece cut off by a killed engine after it wrote a new piece's file and changed its
  part's patterns is entered again by a second engine on its checkout as it was before it, so
  the second session's message is the first one's, naming no piece the cut-off session made.
"""

import os
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from mage_engine.testing.client import LiveEngine, until
from mage_engine.testing.daemon import EngineLauncher
from mage_infra.agents.work import STOPPED
from mage_infra.testing.acp_harness import agents_of, end_all, left_after
from mage_infra.testing.agent_script import REVIEW_KEY, Script, Step, submit
from mage_infra.testing.derive_folder import HELD, held_at, message_of, piece_of, prompts
from mage_infra.testing.toy_derivation import (
    PAYMENTS_CONNECT_ROUND,
    PAYMENTS_CONNECT_TURN,
    PAYMENTS_CUT_TURN,
    REVIEW,
    SCRIPT,
    placed,
)
from mage_infra.testing.toy_repo import write_toy_repo

type Json = Any
type Deriving = Callable[..., LiveEngine]

RUN_DEADLINE_S = 300.0
HELPER = "sysml-grpc"
REFUSED = "MAGE cannot keep this result"  # what `submit` answers a result the rules refuse
GHOST: Step = submit(
    {"summary": "Connected.", "again": [{"piece": "Ghost", "instruction": "Fix the ghost."}]},
    expect=REFUSED,
)
GHOST_AGAIN: Step = {**GHOST, "expect": STOPPED}


def naming_a_ghost(correction: list[Step]) -> Script:
    """`SCRIPT` with Payments' connecting piece tied, then naming `Ghost` in its `again` twice
    (refused, then stopped, so it ends `unsatisfied` with that result and is not reviewed), and
    the correction round the flow then starts playing `correction`, reviewed when it ends."""
    (connecting,) = SCRIPT[PAYMENTS_CONNECT_TURN]
    *tied, _result = connecting
    made = {
        key: prompts for key, prompts in SCRIPT.items() if key != PAYMENTS_CONNECT_TURN + REVIEW_KEY
    }
    made[PAYMENTS_CONNECT_TURN] = [[*tied, GHOST, GHOST_AGAIN]]
    made[PAYMENTS_CONNECT_ROUND] = [correction]
    made[PAYMENTS_CONNECT_ROUND + REVIEW_KEY] = [REVIEW]
    return made


async def derived(
    tmp_path: Path, deriving: Deriving, played: Script
) -> tuple[str, Json, list[dict[str, Any]]]:
    """Derives the toy with an engine whose agent plays `played`: the run's status, the run, and
    every prompt the agent was sent."""
    toy, folder = tmp_path / "toy", tmp_path / "script"
    write_toy_repo(toy)
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, placed(played, toy), folder)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            status = await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
        finally:
            await engine.stop()
    left = await left_after(agents_of(folder))
    end_all(left)
    assert left == []
    return status, ended, prompts(folder)


def first_prompt_of(sent: list[dict[str, Any]], piece: str) -> str:
    return next(s["text"] for s in sent if piece_of(s["text"]) == piece)


def pieces_prompted(sent: list[dict[str, Any]]) -> set[str]:
    return {piece for s in sent if (piece := piece_of(s["text"])) is not None}


async def test_a_piece_stuck_on_a_result_the_rules_refuse_is_corrected_in_a_round_and_publishes(
    tmp_path: Path, deriving: Deriving
) -> None:
    (connecting,) = SCRIPT[PAYMENTS_CONNECT_TURN]
    status, ended, sent = await derived(
        tmp_path,
        deriving,
        naming_a_ghost([connecting[-1]]),  # the toy's own result
    )

    assert status == "succeeded", ended["error"]
    round_ = message_of(first_prompt_of(sent, PAYMENTS_CONNECT_ROUND))
    assert "MAGE cannot keep the result you gave: " in round_  # the refusal, sent back
    assert "Ghost" in round_
    assert not [piece for piece in pieces_prompted(sent) if "Ghost" in piece]


async def test_a_correction_round_that_repeats_the_refused_result_ends_the_run_stuck(
    tmp_path: Path, deriving: Deriving
) -> None:
    status, ended, sent = await derived(tmp_path, deriving, naming_a_ghost([GHOST, GHOST_AGAIN]))

    assert status == "failed"
    assert ended["error"]["type"] == "derive-turn-stuck"
    assert "made no progress" in ended["error"]["detail"]
    assert "Ghost" in ended["error"]["detail"]  # the refusal, by its own words
    assert f"{PAYMENTS_CONNECT_TURN}#verify2" not in pieces_prompted(sent)


def helpers_of(pid: int) -> list[int]:
    """The pids of the engine's OpenSysML helper processes."""
    listing = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    return [
        int(row.split(None, 2)[0])
        for row in listing.splitlines()
        if int(row.split(None, 2)[1]) == pid and HELPER in row.split(None, 2)[2]
    ]


def gone(pids: list[int]) -> Callable[[], Awaitable[bool]]:
    def alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    async def all_gone() -> bool:
        return not any(alive(pid) for pid in pids)

    return all_gone


def marker(folder: Path, name: str) -> Callable[[], Awaitable[bool]]:
    async def found() -> bool:
        return (folder / name).exists()

    return found


async def test_a_cutting_piece_cut_off_is_entered_again_on_the_files_it_started_from(
    tmp_path: Path, deriving: Deriving
) -> None:
    """Payments' cutting piece writes Gateway's file and cuts Checkout out of its own file (new
    patterns), and its engine is killed there, inside the session; a second engine enters the
    piece again, and its new session's message, computed on the checkout put back, is the
    first's."""
    toy, folder = tmp_path / "toy", tmp_path / "script"
    write_toy_repo(toy)
    script = held_at(placed(SCRIPT, toy), PAYMENTS_CUT_TURN, 2, folder)  # after both writes
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, script, folder)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            await until(marker(folder, HELD), "the hold in Payments' cut", RUN_DEADLINE_S)
            helpers = helpers_of(engine.process.process.pid)
            await engine.kill()
            end_all(agents_of(folder))  # the killed engine's agent: no engine is left to end it
            await until(gone(helpers), "the killed engine's OpenSysML helper to end")

            await engine.start()
            helpers = helpers_of(engine.process.process.pid)
            status = await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
        finally:
            await engine.stop()
        await until(gone(helpers), "the second engine's OpenSysML helper to end")
    left = await left_after(agents_of(folder))
    end_all(left)

    assert left == []
    assert ended is not None
    assert status == "succeeded", ended["error"]
    cut = [s for s in prompts(folder) if piece_of(s["text"]) == PAYMENTS_CUT_TURN]
    assert len({s["engine"] for s in cut}) == len(cut) == 2  # cut off, then entered again
    first, again = (message_of(s["text"]) for s in cut)
    assert again == first
