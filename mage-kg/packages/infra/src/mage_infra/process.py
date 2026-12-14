"""Shared async process-group signalling and teardown helpers."""

import asyncio
import os
import signal
from contextlib import suppress

POLL_S = 0.01


def signal_group(pgid: int, sig: signal.Signals) -> None:
    """Send `sig` to process group `pgid`, ignoring ESRCH and macOS unreaped-child EPERM."""
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def kill_group(process: asyncio.subprocess.Process) -> None:
    """Kill `process`'s process group immediately with `SIGKILL`."""
    signal_group(process.pid, signal.SIGKILL)


def group_left(pgid: int) -> bool:
    """Return whether any process in process group `pgid` still exists."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # killed, and not yet reaped by its new parent (macOS answers so)
        return True
    return True


async def ended_within(process: asyncio.subprocess.Process, seconds: float) -> bool:
    """Wait up to `seconds` for `process` to exit, returning whether it has ended."""
    with suppress(TimeoutError):
        async with asyncio.timeout(seconds):
            await process.wait()
        return True
    return False


async def group_gone_within(pgid: int, seconds: float, *, poll_s: float = POLL_S) -> bool:
    """Poll up to `seconds` until no process remains in process group `pgid`."""
    with suppress(TimeoutError):
        async with asyncio.timeout(seconds):
            # the group's other processes are init's children now: no event tells of their end
            while group_left(pgid):  # noqa: ASYNC110 - poll, with a deadline
                await asyncio.sleep(poll_s)
        return True
    return False


async def stop_process_group(process: asyncio.subprocess.Process) -> None:
    """Kill `process`'s group with `SIGKILL` if still running, and await `process.wait()`."""
    if process.returncode is None:
        kill_group(process)
    await process.wait()
