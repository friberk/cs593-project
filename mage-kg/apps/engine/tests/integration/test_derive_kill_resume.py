"""An engine killed in the middle of a derivation finishes the same run after a restart (spec
sections 9.7 and 11.4; the plan's second review-focus item): a real `mage daemon`
(`derive_harness.py`, the scripted ACP agent playing `mage_infra.testing.toy_derivation`'s
script) holds at one point of the toy's derivation, is killed there with SIGKILL, and a second
engine on the same data folder carries on.

The points of the toy's own script: inside a nested part's piece of work (Gateway's, held in its
agent before its first edit), just before that piece's merge, just after it, inside a connecting
piece (Payments', held in its agent with its first edit made), and just before the merge of a
piece done again (Billing's, for the root); and around MAGE's verification of the connecting
piece, whose tasks are `<turn>`, `<turn>/verify.<n>` and `<turn>/merge`: just after the piece's
task and before its first verification, just before its merge task once a verification found
nothing, and just after the merge, before its task was kept; and, in a variant of the script in
which the connecting piece ends stuck with its pair untied (`stuck_then_corrected`), inside the
correction round MAGE's gate then starts (`<turn>#verify1`), before its first edit. For each, the
test checks what the
kill left (the piece's checkout and the draft), ends the killed engine's agent, and checks that
the second engine finished the run with every piece of work of the script prompted by one engine
alone (the one held inside its prompt by both, the second starting it again from its saved
image), every piece reviewed once, one version per pass, no checkout left, and no OpenSysML
helper and no agent of either engine alive. A run that did not succeed shows both engines'
warnings and errors, with their tracebacks, and the model store's SQLite history, since pytest
removes its temp folder.
"""

import os
import subprocess
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from mage_engine.testing.client import LiveEngine, until
from mage_engine.testing.daemon import EngineLauncher, log_problems
from mage_engine.testing.published import draft_files, draft_messages, history_dump, versions
from mage_infra.fs.layout import RepoMageLayout, WorkLayout
from mage_infra.testing.acp_harness import agents_of, end_all, left_after
from mage_infra.testing.agent_script import REVIEW_KEY, Script
from mage_infra.testing.derive_folder import (
    HELD,
    MERGED,
    first_prompts,
    held_at,
    lines,
    message_of,
    piece_of,
    prompts,
    review_of,
)
from mage_infra.testing.toy_derivation import (
    BILLING_AGAIN_TURN,
    GATEWAY_CUT_TURN,
    PAYMENTS_CONNECT_ROUND,
    PAYMENTS_CONNECT_TURN,
    SCRIPT,
    placed,
    stuck_then_corrected,
)
from mage_infra.testing.toy_repo import write_toy_repo

type Json = Any
type Deriving = Callable[..., LiveEngine]

RUN_DEADLINE_S = 300.0
HELPER = "sysml-grpc"


@dataclass(frozen=True)
class KillPoint:
    """Where the engine is killed, and what the piece of work there has written by then: `text`,
    in `file`, is in the piece's checkout (`None`: the checkout is gone) and in the draft or not.
    The engine holds at `hold` (`deriving_engine`'s `hold_at`), or the agent in the first prompt
    of the piece `inside`, before its step of that index."""

    file: str
    text: str
    in_checkout: bool | None
    in_draft: bool
    hold: Mapping[str, str] | None = None
    inside: tuple[str, int] | None = None


CHARGE_PORT = "port def ChargePort"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
TIE = "port gateway : ~Gateway::ChargePort"  # its id ends the line once ids are added
KILL_POINTS = {
    "inside a nested part's piece of work": KillPoint(
        "Bookshop/Payments/Gateway.sysml",
        CHARGE_PORT,
        in_checkout=False,
        in_draft=False,
        inside=(GATEWAY_CUT_TURN, 2),
    ),
    "before its merge": KillPoint(
        "Bookshop/Payments/Gateway.sysml",
        CHARGE_PORT,
        in_checkout=True,
        in_draft=False,
        hold={"before merge": GATEWAY_CUT_TURN},
    ),
    "after its merge": KillPoint(
        "Bookshop/Payments/Gateway.sysml",
        CHARGE_PORT,
        in_checkout=None,
        in_draft=True,
        hold={"after merge": GATEWAY_CUT_TURN},
    ),
    "inside a connecting piece of work": KillPoint(
        PAYMENTS_FILE, TIE, in_checkout=True, in_draft=False, inside=(PAYMENTS_CONNECT_TURN, 2)
    ),
    "before the merge of a piece done again": KillPoint(
        "Bookshop/Billing.sysml",
        "in attribute amount",
        in_checkout=True,
        in_draft=False,
        hold={"before merge": BILLING_AGAIN_TURN},
    ),
}

VERIFICATION_KILL_POINTS = {
    "after the piece's task, before its first verification": KillPoint(
        PAYMENTS_FILE,
        TIE,
        in_checkout=True,
        in_draft=False,
        hold={"before task": f"{PAYMENTS_CONNECT_TURN}/verify.0"},
    ),
    "before the merge task of a verified piece": KillPoint(
        PAYMENTS_FILE,
        TIE,
        in_checkout=True,
        in_draft=False,
        hold={"before task": f"{PAYMENTS_CONNECT_TURN}/merge"},
    ),
    "after the merge, before its task was kept": KillPoint(
        PAYMENTS_FILE,
        TIE,
        in_checkout=None,
        in_draft=True,
        hold={"after merge": PAYMENTS_CONNECT_TURN},
    ),
}

ROUND_KILL_POINT = KillPoint(
    PAYMENTS_FILE, TIE, in_checkout=False, in_draft=False, inside=(PAYMENTS_CONNECT_ROUND, 0)
)
"""Inside the correction round of Payments' connecting piece, before its first edit: the piece's
checkout holds the untied model the piece was left with."""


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


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def gone(pids: list[int]) -> Callable[[], Awaitable[bool]]:
    async def all_gone() -> bool:
        return not any(alive(pid) for pid in pids)

    return all_gone


def marker(folder: Path, name: str) -> Callable[[], Awaitable[bool]]:
    async def found() -> bool:
        return (folder / name).exists()

    return found


def checkouts(work: WorkLayout, run_id: str) -> list[Path]:
    """The pieces' checkouts in the run's turns folder (`turns/<segment>`)."""
    turns = work.run(run_id).turns
    return sorted(p for p in turns.iterdir() if p.is_dir()) if turns.is_dir() else []


def draft_text(history_db: Path, run_id: str, file: str) -> str:
    return draft_files(history_db, run_id).get(file, "")


def passes_published(history_db: Path) -> list[tuple[str, str]]:
    return [(run_id, pass_name) for _, run_id, pass_name in versions(history_db)]


@dataclass(frozen=True)
class Resumed:
    """A derivation killed at a point and finished by a second engine: what the kill left, and
    what the finished run shows."""

    run_id: str
    history_db: Path
    status: str
    error: str | None
    # the point's text in its file in the piece's checkout; None: no checkout
    in_checkout: bool | None
    in_draft: bool
    prompted: dict[str, set[int]]  # each piece of work prompted: the engines that prompted it
    reviewed: Counter[str]  # each piece of work reviewed: how many times its review began
    first_prompts: dict[str, str]  # each piece of work's first prompt
    # what the model store answered each call of `close_turn`, in both engines: (turn, merged)
    closed: list[tuple[str, bool]]
    leftover_checkouts: list[Path]
    agents_left: list[int]  # the agent processes left once both engines had gone
    # what a failed run shows, since its temp folder goes: the warnings and errors (with their
    # tracebacks) of both engines' log, and the model store's SQLite history
    log_problems: str
    history: str

    def failure(self) -> str:
        return (
            f"{self.error}\n\nThe engines' warnings and errors:\n{self.log_problems}\n"
            f"The model store's history:\n{self.history}"
        )


def prompted_by(folder: Path) -> dict[str, set[int]]:
    """Each piece of work the engines on `folder` prompted, with the engines that prompted it."""
    found: dict[str, set[int]] = {}
    for sent in prompts(folder):
        piece = piece_of(sent["text"])
        if piece is not None:
            found.setdefault(piece, set()).add(sent["engine"])
    return found


def reviews_begun(folder: Path) -> Counter[str]:
    """How many times each piece of work's review began: its first prompt's, once per review."""
    begun: Counter[str] = Counter()
    seen: set[tuple[int, str]] = set()
    for sent in prompts(folder):
        piece = review_of(sent["text"])
        if piece is not None and (sent["engine"], piece) not in seen:
            seen.add((sent["engine"], piece))
            begun[piece] += 1
    return begun


async def killed_and_resumed(
    tmp_path: Path, deriving: Deriving, point: KillPoint, played: Script = SCRIPT
) -> Resumed:
    """Derives the toy with an engine whose agent plays `played` and that holds at `point`, kills
    it there and ends its agent, and finishes the run with a second engine on the same data
    folder."""
    toy, folder = tmp_path / "toy", tmp_path / "script"
    write_toy_repo(toy)
    script: Script = placed(played, toy)
    if point.inside is not None:
        script = held_at(script, *point.inside, folder)
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, script, folder, point.hold)
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            history_db = RepoMageLayout(toy).history
            work = WorkLayout(tmp_path / "data" / "work", repository["id"])
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            where = point.hold or point.inside
            await until(marker(folder, HELD), f"the hold at {where}", RUN_DEADLINE_S)
            helpers = helpers_of(engine.process.process.pid)

            await engine.kill()
            killed_agents = agents_of(folder)
            end_all(killed_agents)  # the killed engine's agent: no engine is left to end it
            await until(gone(helpers), "the killed engine's OpenSysML helper to end")
            (left,) = checkouts(work, run["id"]) or [None]
            in_checkout = None if left is None else point.text in (left / point.file).read_text()
            in_draft = point.text in draft_text(history_db, run["id"], point.file)

            await engine.start()
            helpers = helpers_of(engine.process.process.pid)
            status = await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
        finally:
            await engine.stop()
        await until(gone(helpers), "the second engine's OpenSysML helper to end")
    agents_left = await left_after(agents_of(folder))
    end_all(agents_left)

    return Resumed(
        run_id=run["id"],
        history_db=history_db,
        status=status,
        error=ended["error"] if ended else None,
        in_checkout=in_checkout,
        in_draft=in_draft,
        prompted=prompted_by(folder),
        reviewed=reviews_begun(folder),
        first_prompts=first_prompts(folder),
        closed=[(entry["turn"], entry["merged"]) for entry in lines(folder / MERGED)],
        leftover_checkouts=checkouts(work, run["id"]),
        agents_left=agents_left,
        log_problems=log_problems((tmp_path / "data" / "logs" / "engine.log").read_text("utf-8")),
        history=history_dump(history_db),
    )


def assert_resumed(resumed: Resumed, point: KillPoint, played: Script = SCRIPT) -> None:
    """The kill left what `point` says, and the second engine finished the run: every piece of
    work of `played` prompted by one engine alone (the one held inside it by both), every piece
    `played` reviews reviewed once, one version per pass, no checkout and no agent left."""
    run_id = resumed.run_id
    held = None if point.inside is None else point.inside[0]
    pieces = {key for key in played if not key.endswith(REVIEW_KEY)}
    reviewed = {key.removesuffix(REVIEW_KEY) for key in played if key.endswith(REVIEW_KEY)}

    assert (resumed.in_checkout, resumed.in_draft) == (point.in_checkout, point.in_draft)
    assert resumed.status == "succeeded", resumed.failure()
    assert set(resumed.prompted) == pieces
    assert {
        piece: len(engines) for piece, engines in resumed.prompted.items() if len(engines) > 1
    } == ({} if held is None else {held: 2})
    assert resumed.reviewed == Counter(dict.fromkeys(reviewed, 1))
    assert resumed.leftover_checkouts == []
    assert resumed.agents_left == []
    assert passes_published(resumed.history_db) == [
        (run_id, "views"),
        (run_id, "verdicts"),
        (run_id, "specification"),
        (run_id, "requirements"),
        (run_id, "verification"),
        (run_id, "behavior"),
        (run_id, "structure"),
        (run_id, "system"),
    ]
    assert point.text in draft_text(resumed.history_db, run_id, point.file)


@pytest.mark.parametrize("point", KILL_POINTS.values(), ids=list(KILL_POINTS))
async def test_an_engine_killed_inside_a_piece_of_work_finishes_the_same_run_after_a_restart(
    tmp_path: Path, deriving: Deriving, point: KillPoint
) -> None:
    resumed = await killed_and_resumed(tmp_path, deriving, point)

    assert_resumed(resumed, point)


@pytest.mark.parametrize(
    "point", VERIFICATION_KILL_POINTS.values(), ids=list(VERIFICATION_KILL_POINTS)
)
async def test_an_engine_killed_around_the_verification_of_a_piece_merges_it_once_after_a_restart(
    tmp_path: Path, deriving: Deriving, point: KillPoint
) -> None:
    resumed = await killed_and_resumed(tmp_path, deriving, point)

    assert_resumed(resumed, point)
    # `close_turn` may be called again after a kill, and then answers that it merged nothing
    answers = [merged for turn, merged in resumed.closed if turn == PAYMENTS_CONNECT_TURN]
    assert answers.count(True) == 1
    # the draft takes a piece by a fast-forward: one commit of its name, holding its tie
    commits = draft_messages(resumed.history_db, resumed.run_id)
    assert commits.count(f"merge turn {PAYMENTS_CONNECT_TURN}") == 1


async def test_an_engine_killed_inside_a_correction_round_finishes_it_and_merges_the_piece_once(
    tmp_path: Path, deriving: Deriving
) -> None:
    """Payments' connecting piece submits its result untied twice and ends stuck; MAGE's gate
    finds the untied pair and starts a correction round (`#verify1`), a piece of work of its own,
    inside which the engine is killed. The second engine starts the round again from its saved
    image and does not prompt the piece itself again; the round ties the pair, its verification
    finds nothing (no second round), and the piece is merged once."""
    played = stuck_then_corrected()
    resumed = await killed_and_resumed(tmp_path, deriving, ROUND_KILL_POINT, played)

    assert_resumed(resumed, ROUND_KILL_POINT, played)
    assert "relation-untied Payments::Payments: " in message_of(
        resumed.first_prompts[PAYMENTS_CONNECT_ROUND]
    )
    answers = [merged for turn, merged in resumed.closed if turn == PAYMENTS_CONNECT_TURN]
    assert answers.count(True) == 1
    commits = draft_messages(resumed.history_db, resumed.run_id)
    assert commits.count(f"merge turn {PAYMENTS_CONNECT_TURN}") == 1
