"""`WatchfilesWatcher` meets the folder watcher contract, on a real folder."""

from pathlib import Path

import pytest
import watchfiles
from mage_core.testing.watching import FolderWatcherContract, WatchDriver
from mage_core.watching import FolderWatcher
from mage_infra.fs.watching import WatchfilesWatcher
from mage_infra.testing.watching import FsWatchDriver


class TestWatchfilesWatcherContract(FolderWatcherContract):
    @pytest.fixture
    def watcher(self) -> FolderWatcher:
        return WatchfilesWatcher(debounce_ms=50)

    @pytest.fixture
    def driver(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WatchDriver:
        folder = tmp_path.resolve() / "repo"
        folder.mkdir()
        return FsWatchDriver(folder, lambda fake: monkeypatch.setattr(watchfiles, "watch", fake))
