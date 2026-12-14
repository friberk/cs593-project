"""Test support for the `FolderWatcher` port: an in-memory fake, the driver a contract test uses to
change a watched folder, and the contract every watcher meets.

Each adapter's tests subclass `FolderWatcherContract` as `Test<Adapter>Contract` and override the
`watcher` and `driver` fixtures. A "not reported" test touches the dropped path, then a relevant
sentinel, and once the sentinel's notice arrives checks that no notice named the dropped path: a
real watcher may report events late, so silence proves nothing.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from pathlib import Path
from typing import Protocol

import pytest

from mage_core.watching import (
    FolderWatcher,
    OnNotice,
    Updates,
    Watch,
    WatchNotice,
    WatchTarget,
    is_relevant,
)

DEADLINE_S = 10.0
"""The longest a contract test waits for a notice that must arrive."""


class FakeWatch:
    """A running fake watch: applies `is_relevant` to what `FakeFolderWatcher.emit` reports."""

    def __init__(self, owner: FakeFolderWatcher, target: WatchTarget, on_notice: OnNotice) -> None:
        self._owner = owner
        self.target = target
        self._on_notice = on_notice
        self._ignored: frozenset[str] = frozenset()
        self._updates: Updates = "live"
        self._running = True

    @property
    def updates(self) -> Updates:
        return self._updates

    @property
    def running(self) -> bool:
        return self._running

    @property
    def ignored(self) -> frozenset[str]:
        return self._ignored

    def ignore(self, prefixes: Collection[str]) -> None:
        self._ignored = frozenset(prefixes)

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._owner.stopped.append(self.target.folder)

    def report(self, path: str) -> None:
        if (
            self._running
            and self._updates == "live"
            and is_relevant(path, self.target, self._ignored)
        ):
            self._on_notice(WatchNotice((path,), "live"))

    def limit(self) -> None:
        if self._running and self._updates == "live":
            self._updates = "limited"
            self._on_notice(WatchNotice((), "limited"))


class FakeFolderWatcher:
    """A `FolderWatcher` whose changes are made by the test: `emit(path)` reaches every running
    watch for which the path is relevant, as the real watcher would report it."""

    def __init__(self) -> None:
        self.started: list[Path] = []
        """The folder of every watch, in the order it was started."""
        self.stopped: list[Path] = []
        """The folder of every watch, in the order it was stopped."""
        self._watches: list[FakeWatch] = []
        self._fail_next_start = False

    async def start(self, target: WatchTarget, on_notice: OnNotice) -> Watch:
        watch = FakeWatch(self, target, on_notice)
        self.started.append(target.folder)
        self._watches.append(watch)
        if self._fail_next_start:
            self._fail_next_start = False
            watch.limit()
        return watch

    def emit(self, path: str) -> None:
        for watch in list(self._watches):
            watch.report(path)

    def fail(self, folder: Path) -> None:
        """Make the running watches of `folder` report `limited`."""
        for watch in list(self._watches):
            if watch.target.folder == folder:
                watch.limit()

    def fail_next_start(self) -> None:
        """Make the next watch report `limited` as soon as it starts."""
        self._fail_next_start = True

    def watches(self, folder: Path) -> bool:
        """Whether a watch of `folder` is running."""
        return any(watch.running and watch.target.folder == folder for watch in self._watches)

    def ignored(self, folder: Path) -> frozenset[str]:
        """What the running watches of `folder` were last told to ignore (`Watch.ignore`)."""
        ignored: set[str] = set()
        for watch in self._watches:
            if watch.running and watch.target.folder == folder:
                ignored |= watch.ignored
        return frozenset(ignored)


class WatchDriver(Protocol):
    """What a contract test needs of a watched place: where it is, and how to change it."""

    @property
    def folder(self) -> Path:
        """The canonical folder to watch."""
        ...

    def touch(self, path: Path) -> None:
        """Change the file at the absolute `path`, creating its folders."""
        ...

    def fail(self) -> None:
        """Make the next watch started fail."""
        ...

    async def settle(self, notices: Notices) -> None:
        """Wait until what was done to the folder before the watch started can no longer be
        reported: a real watcher is replayed recent events by the OS, so wait until `notices`
        (that watch's collector) has been quiet. A no-op for the fake."""
        ...


class FakeWatchDriver:
    """Drives a `FakeFolderWatcher`."""

    def __init__(self, watcher: FakeFolderWatcher, folder: Path) -> None:
        self._watcher = watcher
        self.folder = folder

    def touch(self, path: Path) -> None:
        self._watcher.emit(str(path))

    def fail(self) -> None:
        self._watcher.fail_next_start()

    async def settle(self, notices: Notices) -> None:
        return None


class Notices:
    """The notices one watch delivered, with a bounded wait for the ones a test expects."""

    def __init__(self) -> None:
        self.received: list[WatchNotice] = []
        self._arrived = asyncio.Event()

    def __call__(self, notice: WatchNotice) -> None:
        self.received.append(notice)
        self._arrived.set()

    def names(self, path: Path) -> bool:
        return any(str(path) in notice.paths for notice in self.received)

    async def until(self, condition: Callable[[], bool]) -> None:
        """Wait for `condition` (checked after each notice), at most `DEADLINE_S`."""
        async with asyncio.timeout(DEADLINE_S):
            while not condition():
                self._arrived.clear()
                await self._arrived.wait()

    async def quiet(self, for_s: float) -> None:
        """Wait until no notice has arrived for `for_s` (settle barrier), within `DEADLINE_S`."""
        async with asyncio.timeout(DEADLINE_S):
            while True:
                self._arrived.clear()
                try:
                    await asyncio.wait_for(self._arrived.wait(), for_s)
                except TimeoutError:
                    return

    async def until_named(self, path: Path) -> None:
        await self.until(lambda: self.names(path))


class FolderWatcherContract:
    """Behaviour every `FolderWatcher` must show.

    A test starts watches through `watch_of`, which stops them at the end of the test.
    """

    @pytest.fixture
    def watcher(self) -> FolderWatcher:
        raise NotImplementedError("override with the watcher under test")

    @pytest.fixture
    def driver(self) -> WatchDriver:
        raise NotImplementedError("override with a driver of a folder to watch")

    @pytest.fixture
    def target(self, driver: WatchDriver) -> WatchTarget:
        return WatchTarget(
            folder=driver.folder,
            excluded=(driver.folder / ".mage-data",),
        )

    @pytest.fixture
    async def watch_of(
        self, watcher: FolderWatcher, target: WatchTarget
    ) -> AsyncIterator[Callable[[Notices], Awaitable[Watch]]]:
        started: list[Watch] = []

        async def start(notices: Notices) -> Watch:
            watch = await watcher.start(target, notices)
            started.append(watch)
            return watch

        yield start
        for watch in started:
            await watch.stop()

    async def test_reports_a_change_in_the_folder(
        self,
        driver: WatchDriver,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        notices = Notices()
        await watch_of(notices)
        await driver.settle(notices)

        changed = driver.folder / "src" / "app.py"
        driver.touch(changed)

        await notices.until_named(changed)

    async def test_a_change_right_after_start_is_reported(
        self,
        driver: WatchDriver,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        notices = Notices()
        await watch_of(notices)

        changed = driver.folder / "right-after.txt"
        driver.touch(changed)

        await notices.until_named(changed)

    async def test_drops_changes_under_ignored_prefixes_set_after_start(
        self,
        driver: WatchDriver,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        notices = Notices()
        watch = await watch_of(notices)
        watch.ignore(["build"])
        await driver.settle(notices)

        dropped = driver.folder / "build" / "out.bin"
        sentinel = driver.folder / "sentinel.txt"
        driver.touch(dropped)
        driver.touch(sentinel)

        await notices.until_named(sentinel)
        assert not notices.names(dropped)

    async def test_drops_git_data(
        self,
        driver: WatchDriver,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        notices = Notices()
        await watch_of(notices)
        await driver.settle(notices)

        git = driver.folder / ".git"
        dropped_paths = (
            git / "index",
            git / "info" / "exclude",
            git / "HEAD",
            git / "refs" / "heads" / "x",
            git / "objects" / "ab" / "cdef",
            driver.folder / "vendor" / "lib" / ".git" / "HEAD",
        )
        sentinel = driver.folder / "sentinel.txt"
        for dropped in dropped_paths:
            driver.touch(dropped)
        driver.touch(sentinel)

        await notices.until_named(sentinel)
        assert not any(notices.names(dropped) for dropped in dropped_paths)

    async def test_reports_limited_when_the_watch_fails(
        self,
        driver: WatchDriver,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        driver.fail()
        notices = Notices()
        watch = await watch_of(notices)

        await notices.until(lambda: any(n.updates == "limited" for n in notices.received))

        assert all(not n.paths for n in notices.received if n.updates == "limited")
        assert watch.updates == "limited"

    async def test_reports_nothing_after_stop(
        self,
        driver: WatchDriver,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        stopped_notices = Notices()
        watching_notices = Notices()
        stopped = await watch_of(stopped_notices)
        await watch_of(watching_notices)
        await driver.settle(watching_notices)
        await stopped.stop()

        changed = driver.folder / "after-stop.txt"
        driver.touch(changed)

        await watching_notices.until_named(changed)
        assert not stopped_notices.names(changed)

    async def test_stop_is_idempotent(
        self,
        watch_of: Callable[[Notices], Awaitable[Watch]],
    ) -> None:
        watch = await watch_of(Notices())

        await watch.stop()
        await watch.stop()
