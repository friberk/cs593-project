from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def ns_at(seconds: float) -> int:
    return round(((START - EPOCH) + timedelta(seconds=seconds)).total_seconds() * 1e9)


def prepared() -> tuple[FakeDisk, FakeClock, list[str]]:
    clock = FakeClock(START)
    changes: list[str] = []
    disk = FakeDisk(clock, on_change=changes.append)
    disk.write("/work/file", b"one")
    disk.write("/work/other", b"two")
    changes.clear()
    clock.advance(5)
    return disk, clock, changes


CHANGES: dict[str, Callable[[FakeDisk], None]] = {
    "write": lambda disk: disk.write("/work/file", b"changed"),
    "write a new file": lambda disk: disk.write("/work/new", b"new"),
    "link": lambda disk: disk.link("/work/file", "elsewhere"),
    "fifo": lambda disk: disk.fifo("/work/file"),
    "touch": lambda disk: disk.touch("/work/file"),
    "dataless": lambda disk: disk.dataless("/work/file"),
    "deny": lambda disk: disk.deny("/work/file"),
    "flaky": lambda disk: disk.flaky("/work/file"),
}


@pytest.mark.parametrize("change", CHANGES)
def test_every_change_stamps_the_clock_and_calls_on_change(change: str) -> None:
    disk, _, changes = prepared()
    path = "/work/new" if change == "write a new file" else "/work/file"

    CHANGES[change](disk)

    stat = disk.stat(path)
    assert stat is not None
    assert (stat.mtime_ns, stat.ctime_ns) == (ns_at(5), ns_at(5))
    assert changes == [path]


def test_removing_calls_on_change_with_the_removed_path() -> None:
    disk, _, changes = prepared()

    disk.remove("/work/file")

    assert disk.stat("/work/file") is None
    assert changes == ["/work/file"]


def test_touch_sets_a_given_mtime() -> None:
    disk, _, _ = prepared()

    disk.touch("/work/file", mtime_ns=ns_at(-100))

    stat = disk.stat("/work/file")
    assert stat is not None
    assert stat.mtime_ns == ns_at(-100)


def test_a_flaky_file_is_unstable() -> None:
    disk, _, _ = prepared()
    disk.flaky("/work/file")

    before = disk.stat("/work/file")
    disk.read("/work/file")
    after = disk.stat("/work/file")

    assert before is not None
    assert after is not None
    assert before != after
    assert disk.reads == 1


def test_a_denied_file_shows_no_permissions() -> None:
    disk, _, _ = prepared()

    disk.deny("/work/file")

    stat = disk.stat("/work/file")
    assert stat is not None
    assert stat.mode & 0o777 == 0


def test_on_change_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        FakeDisk(FakeClock(START), print)  # type: ignore[misc]  # pyright: ignore[reportCallIssue]
