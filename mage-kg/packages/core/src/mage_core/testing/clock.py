"""Test support for the `Clock` port: a controllable fake and the contract every clock meets.

Each adapter's tests subclass `ClockContract` as `Test<Adapter>Contract` and override the `clock`
fixture.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest

from mage_core.clock import Clock


class FakeClock:
    """A `Clock` that moves only when told: by `advance`, and by `step` seconds after every reading
    of either `now` or `monotonic`. `monotonic` counts from 0 at `start`.

    `sleep` waits without any real waiting and returns once `advance` has moved the clock to its
    deadline (the readings' `step` does not count).
    """

    def __init__(self, start: datetime, *, step: float = 0) -> None:
        self._start = start
        self._step = step
        self._elapsed = 0.0
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    def now(self) -> datetime:
        reading = self._start + timedelta(seconds=self._elapsed)
        self._elapsed += self._step
        return reading

    def monotonic(self) -> float:
        reading = self._elapsed
        self._elapsed += self._step
        return reading

    def advance(self, seconds: float) -> None:
        self._elapsed += seconds
        due = [sleeper for sleeper in self._sleepers if sleeper[0] <= self._elapsed]
        self._sleepers = [sleeper for sleeper in self._sleepers if sleeper not in due]
        for _, woken in due:
            if not woken.done():
                woken.set_result(None)

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        woken: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        sleeper = (self._elapsed + seconds, woken)
        self._sleepers.append(sleeper)
        try:
            await woken
        finally:
            if sleeper in self._sleepers:
                self._sleepers.remove(sleeper)


class ClockContract:
    """Behaviour every `Clock` must show."""

    @pytest.fixture
    def clock(self) -> Clock:
        raise NotImplementedError("override with the clock under test")

    @pytest.fixture
    def elapse(self) -> Callable[[float], Awaitable[None]]:
        """Lets `seconds` pass on the clock under test: a fake advances, a real clock needs no
        help."""
        raise NotImplementedError("override with how time passes on the clock under test")

    def test_now_is_timezone_aware_utc(self, clock: Clock) -> None:
        assert clock.now().tzinfo is UTC

    def test_now_never_goes_backwards(self, clock: Clock) -> None:
        readings = [clock.now() for _ in range(1000)]

        assert readings == sorted(readings)

    def test_monotonic_never_goes_backwards(self, clock: Clock) -> None:
        readings = [clock.monotonic() for _ in range(1000)]

        assert readings == sorted(readings)

    async def test_sleep_returns_once_the_time_has_passed(
        self, clock: Clock, elapse: Callable[[float], Awaitable[None]]
    ) -> None:
        started = clock.monotonic()
        sleeping = asyncio.create_task(clock.sleep(0.01))
        await asyncio.sleep(0)  # lets the sleep begin before the time passes

        await elapse(0.01)
        async with asyncio.timeout(5):
            await sleeping

        assert sleeping.done()
        assert clock.monotonic() - started >= 0.01
