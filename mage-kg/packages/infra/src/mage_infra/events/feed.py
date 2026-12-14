"""The in-process `EventFeed`: bounded per-subscriber queues on the subscriber's event loop."""

import asyncio
import threading
from collections.abc import Callable

from mage_core.events import RunEvent, Subscription


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


class _Subscription:
    """A bounded queue on the event loop that subscribed.

    An event offered from that loop is queued at once. One offered from any other thread is handed
    over with `call_soon_threadsafe`, which also wakes the loop if it is idle.
    """

    def __init__(self, buffer: int, on_close: Callable[[_Subscription], None]) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[RunEvent] = asyncio.Queue(maxsize=buffer)
        self._on_close = on_close
        self._lagged = False

    @property
    def lagged(self) -> bool:
        return self._lagged

    def offer(self, event: RunEvent) -> None:
        if _running_loop() is self._loop:
            self._deliver(event)
        else:
            self._loop.call_soon_threadsafe(self._deliver, event)

    def _deliver(self, event: RunEvent) -> None:
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._lagged = True
        except asyncio.QueueShutDown:
            pass  # closed while the event was on its way from another thread

    def close(self) -> None:
        self._on_close(self)
        self._queue.shutdown(immediate=True)

    async def next(self, timeout_s: float) -> RunEvent | None:
        try:
            async with asyncio.timeout(timeout_s):
                return await self._queue.get()
        except TimeoutError, asyncio.QueueShutDown:
            return None

    def __aiter__(self) -> _Subscription:
        return self

    async def __anext__(self) -> RunEvent:
        try:
            return await self._queue.get()
        except asyncio.QueueShutDown:
            raise StopAsyncIteration from None


class InProcessEventFeed:
    def __init__(self, *, buffer: int = 1000) -> None:
        self._buffer = buffer
        self._lock = threading.Lock()
        self._subscriptions: dict[_Subscription, None] = {}

    def publish(self, event: RunEvent) -> None:
        with self._lock:
            subscriptions = list(self._subscriptions)
        for subscription in subscriptions:
            try:
                subscription.offer(event)
            except RuntimeError:
                # Its event loop has closed, so nobody can read it any more. Publishing is the
                # last step of an append that already committed, and must not fail.
                self._discard(subscription)

    def subscribe(self) -> Subscription:
        subscription = _Subscription(self._buffer, self._discard)
        with self._lock:
            self._subscriptions[subscription] = None
        return subscription

    def _discard(self, subscription: _Subscription) -> None:
        with self._lock:
            self._subscriptions.pop(subscription, None)
