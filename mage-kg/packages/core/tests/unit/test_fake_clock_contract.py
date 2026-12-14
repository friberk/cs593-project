import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
from mage_core.clock import Clock
from mage_core.testing.clock import ClockContract, FakeClock

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


class TestFakeClockContract(ClockContract):
    @pytest.fixture
    def clock(self) -> Clock:
        return FakeClock(START, step=0.001)

    @pytest.fixture
    def elapse(self, clock: Clock) -> Callable[[float], Awaitable[None]]:
        assert isinstance(clock, FakeClock)

        async def advance(seconds: float) -> None:
            clock.advance(seconds)

        return advance


def test_fake_clock_stands_still_by_default() -> None:
    clock = FakeClock(START)

    assert [clock.now(), clock.now()] == [START, START]
    assert [clock.monotonic(), clock.monotonic()] == [0.0, 0.0]


def test_fake_clock_advance_moves_now_and_monotonic() -> None:
    clock = FakeClock(START)

    clock.advance(1.5)

    assert clock.now() == START + timedelta(seconds=1.5)
    assert clock.monotonic() == 1.5


def test_fake_clock_moves_by_its_step_after_every_reading() -> None:
    clock = FakeClock(START, step=2)

    assert clock.now() == START
    assert clock.monotonic() == 2.0
    assert clock.now() == START + timedelta(seconds=4)


async def test_fake_clock_sleep_waits_for_advance_to_pass_its_deadline() -> None:
    clock = FakeClock(START)
    sleeping = asyncio.create_task(clock.sleep(10))
    await asyncio.sleep(0)

    clock.advance(9)
    await asyncio.sleep(0)
    assert not sleeping.done()

    clock.advance(1)
    async with asyncio.timeout(5):
        await sleeping


async def test_fake_clock_sleep_of_nothing_returns_at_once() -> None:
    clock = FakeClock(START)

    async with asyncio.timeout(5):
        await clock.sleep(0)
