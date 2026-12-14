import threading

import pytest
from mage_core.ids import Ids
from mage_core.testing.ids import IdsContract
from mage_infra.system import UlidIds

_MILLISECOND = 1_700_000_000_000


class TestUlidIdsContract(IdsContract):
    @pytest.fixture
    def ids(self) -> Ids:
        return UlidIds()


def test_ulid_ids_are_monotonic_within_a_millisecond() -> None:
    ids = UlidIds(time_ms=lambda: _MILLISECOND)

    made = [ids.new("run") for _ in range(10_000)]

    assert made == sorted(set(made))


def test_ulid_ids_made_in_two_threads_at_once_are_distinct() -> None:
    first_is_choosing = threading.Event()
    first_may_go_on = threading.Event()
    draws = 0

    def randbits(bits: int) -> int:
        nonlocal draws
        draws += 1
        if draws == 1:  # the first thread stops here, between reading the last id and writing it
            first_is_choosing.set()
            first_may_go_on.wait(timeout=5)
        return 7  # both threads would draw the same randomness

    ids = UlidIds(time_ms=lambda: _MILLISECOND, randbits=randbits)
    made: list[str] = []
    first = threading.Thread(target=lambda: made.append(ids.new("run")))
    second = threading.Thread(target=lambda: made.append(ids.new("run")))

    first.start()
    first_is_choosing.wait(timeout=5)
    second.start()
    second.join(timeout=0.2)  # without a lock the second thread is done by now
    first_may_go_on.set()
    first.join(timeout=5)
    second.join(timeout=5)

    assert len(made) == 2
    assert len(set(made)) == 2


def test_ulid_ids_sort_by_creation_when_the_system_clock_steps_back() -> None:
    times = iter([_MILLISECOND + 5, _MILLISECOND + 5, _MILLISECOND + 2, _MILLISECOND + 2])
    ids = UlidIds(time_ms=lambda: next(times))

    made = [ids.new("run") for _ in range(4)]

    assert made == sorted(set(made))


def test_ulid_ids_made_in_later_milliseconds_sort_after_earlier_ones() -> None:
    milliseconds = iter(range(_MILLISECOND, _MILLISECOND + 1_000))
    ids = UlidIds(time_ms=lambda: next(milliseconds))

    made = [ids.new("run") for _ in range(1_000)]

    assert made == sorted(set(made))


@pytest.mark.parametrize(
    ("milliseconds", "random_bits", "expected"),
    [
        pytest.param(0, 0, "00000000000000000000000000", id="zero"),
        pytest.param(1, 0, "00000000010000000000000000", id="timestamp-then-randomness"),
        pytest.param(0, 31, "0000000000000000000000000z", id="randomness-is-the-last-sixteen"),
        pytest.param(2**48 - 1, 2**80 - 1, "7zzzzzzzzzzzzzzzzzzzzzzzzz", id="largest"),
    ],
)
def test_ulid_ids_lay_out_a_48_bit_millisecond_then_80_bits_of_randomness_in_base32(
    milliseconds: int, random_bits: int, expected: str
) -> None:
    ids = UlidIds(time_ms=lambda: milliseconds, randbits=lambda bits: random_bits)

    assert ids.new("run") == f"run_{expected}"


def test_ulid_ids_carry_into_the_timestamp_instead_of_wrapping() -> None:
    ids = UlidIds(time_ms=lambda: 0, randbits=lambda bits: 2**80 - 1)

    made = [ids.new("run") for _ in range(2)]

    assert made == ["run_0000000000zzzzzzzzzzzzzzzz", "run_00000000010000000000000000"]
