"""`in_thread`: a worker-thread call a cancellation waits for.

Every wait on the thread is bounded: the work waits on events with a deadline, never for a time.
"""

import asyncio
import gc
import threading
from typing import Any

import pytest
from mage_infra.fs.threads import in_thread

_DEADLINE_S = 5.0


async def _wait_for(event: threading.Event) -> bool:
    return await asyncio.to_thread(event.wait, _DEADLINE_S)


async def _collect_garbage() -> None:
    for _ in range(3):
        gc.collect()
    await asyncio.sleep(0)


def _record_loop_errors() -> list[dict[str, Any]]:
    """Collect what asyncio would log at ERROR (such as "exception was never retrieved")."""
    reported: list[dict[str, Any]] = []
    asyncio.get_running_loop().set_exception_handler(
        lambda _loop, context: reported.append(context)
    )
    return reported


async def test_a_failure_of_the_call_after_cancellation_is_not_left_unretrieved() -> None:
    reported = _record_loop_errors()
    started = threading.Event()
    release = threading.Event()

    def call() -> None:
        started.set()
        release.wait(_DEADLINE_S)
        raise ValueError("failed while cancelled")

    task = asyncio.ensure_future(in_thread(call))
    assert await _wait_for(started)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    del task
    await _collect_garbage()

    assert reported == []
