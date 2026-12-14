from datetime import UTC, datetime

from mage_core.recorder import ProgressThrottle
from mage_core.testing.clock import FakeClock

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


def test_first_report_is_emitted() -> None:
    throttle = ProgressThrottle(FakeClock(START))

    assert throttle.admit("run_1", "hash", 1, 100)


def test_reports_within_a_quarter_second_are_dropped() -> None:
    clock = FakeClock(START)
    throttle = ProgressThrottle(clock)
    throttle.admit("run_1", "hash", 1, 100)

    clock.advance(0.249)
    dropped = throttle.admit("run_1", "hash", 2, 100)
    clock.advance(0.002)
    emitted = throttle.admit("run_1", "hash", 3, 100)

    assert (dropped, emitted) == (False, True)


def test_final_count_is_always_emitted() -> None:
    throttle = ProgressThrottle(FakeClock(START))
    throttle.admit("run_1", "hash", 1, 100)

    assert throttle.admit("run_1", "hash", 100, 100)


def test_a_reset_step_emits_its_next_report() -> None:
    throttle = ProgressThrottle(FakeClock(START))
    throttle.admit("run_1", "hash", 5, 100)

    throttle.reset("run_1", "hash")

    assert throttle.admit("run_1", "hash", 0, 100)


def test_at_most_four_per_second_per_step() -> None:
    clock = FakeClock(START)
    throttle = ProgressThrottle(clock)
    emitted = {"list": 0, "hash": 0}

    for tick in range(100):  # one second of reports every 10 ms, for two steps at once
        for step in emitted:
            if throttle.admit("run_1", step, tick + 1, 1000):
                emitted[step] += 1
        clock.advance(0.01)

    assert emitted == {"list": 4, "hash": 4}
