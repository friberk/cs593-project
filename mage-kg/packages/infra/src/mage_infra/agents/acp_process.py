"""The life of a coding agent's process: started in a process group of its own, and ended with
its whole group, within deadlines.

A group of its own means that MAGE can end the agent with whatever it started, and that a signal
sent to the engine's group (a Ctrl-C in a terminal) does not reach it: an agent whose engine went
away ends when its input ends. Its standard error goes nowhere: what an agent prints there may
hold a secret, so nothing quotes it."""

import asyncio
import logging
import signal
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mage_infra.process import POLL_S, ended_within, group_gone_within, kill_group, signal_group

__all__ = ["Deadlines", "end", "kill_group", "spawn"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Deadlines:
    """How long MAGE waits for the agent's process, at each step of its life."""

    start_s: float = 30.0
    """For `initialize` (and the dev home's sign-in) to be answered."""
    answer_s: float = 30.0
    """For `session/new`, `session/set_config_option` and `session/close` to be answered."""
    cancel_s: float = 10.0
    """For a cancel to be sent and its prompt to settle, together."""
    ending_s: float = 2.0
    """For the process to end once its input is closed."""
    terminating_s: float = 1.0
    """For its group to end once asked to (SIGTERM), and to be gone once killed (SIGKILL)."""
    killed_s: float = 1.0
    """At the engine's stop, for every process of the agent to be gone once its group was killed
    at once (`AcpSessions.close`), all of them together."""


async def spawn(command: Sequence[str], env: Mapping[str, str]) -> asyncio.subprocess.Process:
    """The agent's process, in a process group of its own, with exactly the environment `env`;
    its input and output are pipes, and its standard error goes nowhere."""
    return await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=dict(env),
        start_new_session=True,
    )


async def end(process: asyncio.subprocess.Process, deadlines: Deadlines) -> None:
    """Ends the process and its group, and waits: its input is closed and it is given `ending_s`
    to end by itself; then its group is asked to end (SIGTERM) and given `terminating_s`; then it
    is killed (SIGKILL) and waited for up to `terminating_s` again: asyncio sees a process end only
    once every one of its pipes is closed, which a process outside its group may hold open. Whatever
    of its group outlived it is killed, and the group is waited for, up to `terminating_s`. An
    ending that is itself cancelled (as at the loop's shutdown) kills the group before the cancel
    goes on, so that no agent is left behind."""
    try:
        if process.stdin is not None:
            process.stdin.close()
        if not await ended_within(process, deadlines.ending_s):
            signal_group(process.pid, signal.SIGTERM)
            if not await ended_within(process, deadlines.terminating_s):
                signal_group(process.pid, signal.SIGKILL)
                if not await ended_within(process, deadlines.terminating_s):
                    logger.warning(
                        "the agent's process %s had not ended %g s after it was killed",
                        process.pid,
                        deadlines.terminating_s,
                    )
        signal_group(process.pid, signal.SIGKILL)
        if not await group_gone_within(process.pid, deadlines.terminating_s, poll_s=POLL_S):
            logger.warning("a process of the agent's group %s was still there", process.pid)
    except asyncio.CancelledError:
        signal_group(process.pid, signal.SIGKILL)
        raise
