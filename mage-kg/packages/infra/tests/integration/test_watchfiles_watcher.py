"""`WatchfilesWatcher` beyond the contract: its thread, its stop, bursts, git's own files and
failures. Every wait is bounded; "not reported" is proved with a sentinel after a settle barrier."""

import asyncio
import errno
import logging
import os
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import watchfiles
from mage_core.testing.watching import Notices
from mage_core.watching import WatchTarget
from mage_infra.fs.watching import WatchfilesWatcher
from mage_infra.testing.fixture_repos import build_corpus
from mage_infra.testing.watching import SETTLE_S

_STOP_BUDGET_S = 0.5
# A hang guard on watcher events, not a speed check: generous so a loaded machine never trips it.
_DEADLINE_S = 30.0
_ABSENCE_S = 0.2
_RESTARTS = 4


def _target(folder: Path, *, excluded: tuple[Path, ...] = ()) -> WatchTarget:
    return WatchTarget(folder=folder, excluded=excluded)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The test's folder, canonical as the watcher reports paths."""
    return tmp_path.resolve()


@pytest.fixture
def folder(root: Path) -> Path:
    path = root / "repo"
    path.mkdir()
    return path


def _write(path: Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


async def test_runs_in_a_dedicated_thread(folder: Path) -> None:
    before = set(threading.enumerate())

    watch = await WatchfilesWatcher(debounce_ms=50).start(_target(folder), Notices())
    try:
        started = set(threading.enumerate()) - before
        assert [(t.name, t.daemon) for t in started] == [(f"watch {folder}", True)]
    finally:
        await watch.stop()
    assert not started.pop().is_alive()


async def test_stop_returns_within_half_a_second(folder: Path) -> None:
    watch = await WatchfilesWatcher(debounce_ms=50).start(_target(folder), Notices())

    async with asyncio.timeout(_STOP_BUDGET_S):
        await watch.stop()


async def test_a_burst_of_writes_is_reported_in_full(folder: Path) -> None:
    notices = Notices()
    watch = await WatchfilesWatcher(debounce_ms=50).start(_target(folder), notices)
    try:
        await notices.quiet(SETTLE_S)
        written = [folder / "burst" / f"file-{n:02d}.txt" for n in range(20)]
        for path in written:
            _write(path)

        await notices.until(lambda: all(notices.names(path) for path in written))
    finally:
        await watch.stop()


async def test_git_changes_are_not_reported_but_a_working_tree_change_is(root: Path) -> None:
    """A branch switch and an index-only change (`git rm --cached`) touch only git's own files."""
    repo = build_corpus(root / "repos", ["small"])["small"].path
    target = WatchTarget(folder=repo, excluded=())
    notices = Notices()
    watch = await WatchfilesWatcher(debounce_ms=50).start(target, notices)
    try:
        await notices.quiet(SETTLE_S)
        notices.received.clear()  # what the corpus build replayed must not satisfy the assertion

        await _git(repo, "checkout", "--quiet", "-b", "x")
        await _git(repo, "rm", "-r", "--cached", "--quiet", ".")
        sentinel = repo / "sentinel.txt"
        _write(sentinel)

        await notices.until_named(sentinel)
        assert not any(".git" in path.split("/") for n in notices.received for path in n.paths)
    finally:
        await watch.stop()


async def _git(folder: Path, *arguments: str) -> str:
    environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    done = await asyncio.to_thread(
        subprocess.run,
        ["git", "-C", str(folder), *arguments],
        capture_output=True,
        text=True,
        check=True,
        env=environment,
    )
    return done.stdout.strip()


async def test_writes_in_an_own_folder_inside_the_watched_folder_are_not_reported(
    folder: Path,
) -> None:
    own = folder / ".mage-data"
    notices = Notices()
    watch = await WatchfilesWatcher(debounce_ms=50).start(_target(folder, excluded=(own,)), notices)
    try:
        await notices.quiet(SETTLE_S)

        _write(own / "mage.sqlite3-wal")
        sentinel = folder / "sentinel.txt"
        _write(sentinel)

        await notices.until_named(sentinel)
        assert not notices.names(own / "mage.sqlite3-wal")
    finally:
        await watch.stop()


async def test_a_missing_folder_reports_limited(root: Path) -> None:
    notices = Notices()
    watch = await WatchfilesWatcher(debounce_ms=50).start(_target(root / "gone"), notices)

    await notices.until(lambda: any(notice.updates == "limited" for notice in notices.received))

    assert watch.updates == "limited"
    await watch.stop()


async def test_a_watch_error_reports_limited_and_logs_once(
    folder: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fails(*paths: object, **options: object) -> None:
        raise OSError(errno.ENOSPC, "inotify watch limit reached")

    monkeypatch.setattr(watchfiles, "watch", fails)
    notices = Notices()
    with caplog.at_level(logging.WARNING, logger="mage_infra.fs.watching"):
        watch = await WatchfilesWatcher(debounce_ms=50).start(_target(folder), notices)
        await notices.until(lambda: any(n.updates == "limited" for n in notices.received))
        await watch.stop()

    assert watch.updates == "limited"
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert str(folder) in caplog.text


async def test_a_folder_that_stays_missing_logs_its_watch_failure_once(
    root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    watcher = WatchfilesWatcher(debounce_ms=50)
    with caplog.at_level(logging.DEBUG, logger="mage_infra.fs.watching"):
        for _retry in range(3):  # the indexer starts a new watch every 60 s while it is limited
            watch = await watcher.start(_target(root / "gone"), Notices())
            await watch.stop()

    assert [record.levelno for record in caplog.records] == [
        logging.WARNING,
        logging.DEBUG,
        logging.DEBUG,
    ]


async def test_a_failure_after_a_watch_succeeded_again_is_logged_at_warning(
    root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    watcher = WatchfilesWatcher(debounce_ms=50)
    repo = root / "repo"
    with caplog.at_level(logging.DEBUG, logger="mage_infra.fs.watching"):
        await (await watcher.start(_target(repo), Notices())).stop()  # missing: WARNING
        repo.mkdir()
        watch = await watcher.start(_target(repo), Notices())  # it is back: watched
        await watch.stop()
        repo.rmdir()
        await (await watcher.start(_target(repo), Notices())).stop()  # missing again: WARNING

    assert [record.levelno for record in caplog.records] == [logging.WARNING, logging.WARNING]


async def test_a_write_right_after_start_returns_is_reported(root: Path) -> None:
    """Pins the readiness the functional check chose: `start` returns only once the native
    watch exists, so a write made at once is never missed."""
    for attempt in range(_RESTARTS):
        watched = root / f"repo-{attempt}"
        watched.mkdir()
        notices = Notices()
        watch = await WatchfilesWatcher(debounce_ms=50).start(_target(watched), notices)
        try:
            changed = watched / "right-after.txt"
            _write(changed)

            await notices.until_named(changed)
        finally:
            await watch.stop()


async def test_start_returns_only_once_the_watch_has_yielded(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first yield of `watchfiles.watch` is the readiness signal (the OS may replay recent
    changes, which hides an early return from the test above, so this pins it directly)."""
    entered = threading.Event()
    release = threading.Event()

    def watch_that_is_slow_to_establish(
        *paths: object, stop_event: threading.Event, **options: object
    ) -> Iterator[set[object]]:
        entered.set()
        release.wait(_DEADLINE_S)
        yield set()
        stop_event.wait(_DEADLINE_S)

    monkeypatch.setattr(watchfiles, "watch", watch_that_is_slow_to_establish)
    starting = asyncio.ensure_future(WatchfilesWatcher().start(_target(folder), Notices()))
    assert await asyncio.to_thread(entered.wait, _DEADLINE_S)

    finished, _pending = await asyncio.wait([starting], timeout=_ABSENCE_S)
    assert not finished, "start returned before the watch had yielded"

    release.set()
    watch = await starting
    await watch.stop()


async def test_empty_ticks_do_not_wake_the_event_loop(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticked = threading.Event()

    def watch_with_many_ticks(
        *paths: object, stop_event: threading.Event, **options: object
    ) -> Iterator[set[object]]:
        for _tick in range(5):
            yield set()
        ticked.set()
        stop_event.wait(_DEADLINE_S)

    monkeypatch.setattr(watchfiles, "watch", watch_with_many_ticks)
    loop = asyncio.get_running_loop()
    wake_ups: list[object] = []
    real_call_soon_threadsafe = loop.call_soon_threadsafe

    def counting_call_soon_threadsafe(callback: Callable[..., object], *args: object) -> object:
        wake_ups.append(callback)
        return real_call_soon_threadsafe(callback, *args)

    monkeypatch.setattr(loop, "call_soon_threadsafe", counting_call_soon_threadsafe)
    watch = await WatchfilesWatcher().start(_target(folder), Notices())
    try:
        assert await asyncio.to_thread(ticked.wait, _DEADLINE_S)

        assert len(wake_ups) == 1, "only the first tick, the readiness signal, wakes the loop"
    finally:
        await watch.stop()


async def test_a_watch_that_ends_without_being_stopped_reports_limited(
    folder: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def watch_that_gives_up(*paths: object, **options: object) -> Iterator[set[object]]:
        yield set()

    monkeypatch.setattr(watchfiles, "watch", watch_that_gives_up)
    notices = Notices()
    with caplog.at_level(logging.WARNING, logger="mage_infra.fs.watching"):
        watch = await WatchfilesWatcher().start(_target(folder), notices)
        await notices.until(lambda: any(n.updates == "limited" for n in notices.received))
        await watch.stop()

    assert watch.updates == "limited"
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
