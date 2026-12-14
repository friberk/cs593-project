"""An engine asked to stop (SIGTERM) in the middle of a piece of work (the whole-branch review's
B2): a real `mage daemon` (`derive_harness.py`) whose scripted ACP agent plays the toy's script,
is held inside Gateway's cutting piece, and ignores SIGTERM (with a child of its group that holds
its pipes, `--deaf-to-sigterm`). The engine stops its jobs first, then kills the agent's group at
once (`AcpSessions.close`): it exits inside the stop's budget, no process of the agent is left,
the piece is not recorded as failed (its record keeps no result, and the run is not failed), and
a second engine on the same data folder runs the piece again and publishes every pass."""

import asyncio
import json
import signal
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from mage_engine.testing.client import LiveEngine, until
from mage_engine.testing.daemon import EngineLauncher
from mage_infra.agents.record import name_of
from mage_infra.fs.layout import WorkLayout
from mage_infra.testing.acp_harness import end_all, left_after, left_of, pids_of
from mage_infra.testing.derive_folder import HELD, held_at, piece_of, prompts
from mage_infra.testing.toy_derivation import GATEWAY_CUT_TURN, SCRIPT, placed
from mage_infra.testing.toy_repo import write_toy_repo

type Json = Any
type Deriving = Callable[..., LiveEngine]

RUN_DEADLINE_S = 300.0
STOP_BOUND_S = 4.5  # the stop's budget, inside the desktop shell's 5 s grace (`services.py`)
WAITED_S = 30.0  # how long the test waits for an engine that overran its budget, to see by how much


def held(folder: Path) -> Callable[[], Awaitable[bool]]:
    async def found() -> bool:
        return (folder / HELD).exists()

    return found


def engines_that_prompted(folder: Path, piece: str) -> set[int]:
    return {sent["engine"] for sent in prompts(folder) if piece_of(sent["text"]) == piece}


async def test_a_graceful_stop_during_a_piece_of_work_leaves_no_agent_and_the_piece_runs_again(
    tmp_path: Path, deriving: Deriving
) -> None:
    toy, folder = tmp_path / "toy", tmp_path / "script"
    write_toy_repo(toy)
    script = held_at(placed(SCRIPT, toy), GATEWAY_CUT_TURN, 2, folder)
    with EngineLauncher(tmp_path) as launcher:
        engine = deriving(launcher, script, folder, flags=("--deaf-to-sigterm",))
        await engine.start()
        try:
            repository = await engine.add_indexed(toy)
            work = WorkLayout(tmp_path / "data" / "work", repository["id"])
            run = await engine.post(f"/api/repositories/{repository['id']}/derive")
            await until(held(folder), "the agent held inside its piece", RUN_DEADLINE_S)
            agents = pids_of(folder)  # the agent and the child of its group
            process = engine.process.process

            stopping = time.monotonic()
            process.send_signal(signal.SIGTERM)
            code = await asyncio.to_thread(process.wait, WAITED_S)
            took = time.monotonic() - stopping
            left_at_exit = left_of(agents)
            await engine.stop()
            record_file = work.run(run["id"]).root / name_of(GATEWAY_CUT_TURN)
            record: Json = json.loads(record_file.read_text("utf-8"))

            await engine.start()
            status = await engine.wait_for_run(run["id"], deadline_s=RUN_DEADLINE_S)
            ended = await engine.run(run["id"])
        finally:
            await engine.stop()
    agents_left = await left_after(pids_of(folder))
    end_all(agents_left)

    assert code == 0
    assert took < STOP_BOUND_S, f"the engine took {took:.2f} s to stop"
    assert left_at_exit == []
    assert record["result"] is None  # not finished: entered again, it runs again
    assert status == "succeeded", ended
    assert len(engines_that_prompted(folder, GATEWAY_CUT_TURN)) == 2  # it ran again
    assert agents_left == []
