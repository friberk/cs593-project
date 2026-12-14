"""`FakeFolderWatcher` meets the folder watcher contract, and its own recording helpers work."""

from pathlib import Path

import pytest
from mage_core.testing.watching import (
    FakeFolderWatcher,
    FakeWatchDriver,
    FolderWatcherContract,
    Notices,
    WatchDriver,
)
from mage_core.watching import FolderWatcher, WatchTarget


class TestFakeFolderWatcherContract(FolderWatcherContract):
    @pytest.fixture
    def fake(self) -> FakeFolderWatcher:
        return FakeFolderWatcher()

    @pytest.fixture
    def watcher(self, fake: FakeFolderWatcher) -> FolderWatcher:
        return fake

    @pytest.fixture
    def driver(self, fake: FakeFolderWatcher) -> WatchDriver:
        return FakeWatchDriver(fake, Path("/work/repo"))


_TARGET = WatchTarget(Path("/work/repo"), ())


async def test_records_the_order_watches_start_and_stop() -> None:
    fake = FakeFolderWatcher()
    first = await fake.start(WatchTarget(Path("/work/a"), ()), Notices())
    second = await fake.start(WatchTarget(Path("/work/b"), ()), Notices())

    await second.stop()
    await first.stop()

    assert fake.started == [Path("/work/a"), Path("/work/b")]
    assert fake.stopped == [Path("/work/b"), Path("/work/a")]


async def test_watches_tells_whether_a_folder_is_being_watched() -> None:
    fake = FakeFolderWatcher()
    watch = await fake.start(_TARGET, Notices())
    assert fake.watches(_TARGET.folder)

    await watch.stop()

    assert not fake.watches(_TARGET.folder)


async def test_fail_reports_limited_once_and_then_nothing() -> None:
    fake = FakeFolderWatcher()
    notices = Notices()
    watch = await fake.start(_TARGET, notices)

    fake.fail(_TARGET.folder)
    fake.fail(_TARGET.folder)
    fake.emit("/work/repo/a.txt")

    assert [notice.updates for notice in notices.received] == ["limited"]
    assert watch.updates == "limited"


async def test_ignored_tells_what_the_running_watch_of_a_folder_was_told_to_ignore() -> None:
    fake = FakeFolderWatcher()
    assert fake.ignored(_TARGET.folder) == frozenset()
    watch = await fake.start(_TARGET, Notices())

    watch.ignore(["dist", "node_modules"])
    watch.ignore(["build"])

    assert fake.ignored(_TARGET.folder) == frozenset({"build"})
    await watch.stop()
    assert fake.ignored(_TARGET.folder) == frozenset()
