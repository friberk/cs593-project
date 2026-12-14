"""Blocking filesystem work on worker threads that a cancellation never outruns.

- `in_thread` runs a call in a worker thread and, when the caller is cancelled, waits for the thread
  to finish before the cancellation goes on, so clean-up never races the thread's last call.
"""

import asyncio
import contextlib
from collections.abc import Callable


async def in_thread[T](
    function: Callable[..., T], *args: object, discard: Callable[[T], object] | None = None
) -> T:
    """`function(*args)` in a worker thread. When the caller is cancelled, wait for the thread to
    finish first (handing a result nobody will use to `discard`), then re-raise."""
    future = asyncio.ensure_future(asyncio.to_thread(function, *args))
    try:
        await asyncio.wait([future])  # cancelling the caller leaves the thread's future alone
        return future.result()
    except asyncio.CancelledError:
        await _until_done(future)
        if discard is not None and not future.cancelled() and future.exception() is None:
            discard(future.result())
        raise


async def _until_done[T](future: asyncio.Future[T]) -> None:
    """Wait for the thread's future whatever happens to the caller, and mark a failure of the call
    as seen: nobody will use it, and asyncio would otherwise log it as never retrieved."""
    while not future.done():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait([future])
    if not future.cancelled():
        future.exception()
