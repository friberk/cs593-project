import threading
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
from mage_core.clock import Clock
from mage_core.testing.clock import ClockContract
from mage_infra.system import SystemClock


class TestSystemClockContract(ClockContract):
    @pytest.fixture
    def clock(self) -> Clock:
        return SystemClock()

    @pytest.fixture
    def elapse(self) -> Callable[[float], Awaitable[None]]:
        async def nothing_to_do(seconds: float) -> None:
            """A real clock lets the time pass by itself."""

        return nothing_to_do


def test_a_reading_in_one_thread_waits_for_a_reading_in_progress_in_another() -> None:
    first_is_reading = threading.Event()
    first_may_go_on = threading.Event()
    system_clock_reads = 0

    def wall() -> datetime:
        nonlocal system_clock_reads
        system_clock_reads += 1
        if system_clock_reads == 1:
            first_is_reading.set()
            first_may_go_on.wait(timeout=5)
        return datetime(2026, 10, 28, 9, 0, tzinfo=UTC)

    clock = SystemClock(wall=wall)
    first = threading.Thread(target=clock.now)
    second = threading.Thread(target=clock.now)

    first.start()
    first_is_reading.wait(timeout=5)
    second.start()
    second.join(timeout=0.2)  # without a lock the second thread has read the system clock by now
    reads_while_the_first_was_reading = system_clock_reads
    first_may_go_on.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert reads_while_the_first_was_reading == 1
    assert system_clock_reads == 2


def test_now_holds_still_while_the_system_clock_is_behind_its_last_reading() -> None:
    start = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
    system_time = iter([start + timedelta(seconds=s) for s in (2, 1, 3)])
    clock = SystemClock(wall=lambda: next(system_time))

    readings = [clock.now() for _ in range(3)]

    assert readings == [start + timedelta(seconds=s) for s in (2, 2, 3)]
