"""Test support for the folder watcher adapters: a driver that changes real folders.

`FsWatchDriver` is the `WatchDriver` of `mage_core.testing.watching` for a real folder.
"""

import errno
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn, Protocol

SETTLE_S = 1.5
"""How long a watch must stay quiet before a test trusts that what was done to the folder before
it started has been delivered. FSEvents replays events from shortly before a watch begins (about
200 ms were measured) and says nothing when the replay has ended."""


class QuietNotices(Protocol):
    """The part of a notice collector the settle barrier needs. It is
    `mage_core.testing.watching.Notices`, which `mage_infra` test support may not import."""

    async def quiet(self, for_s: float) -> None: ...


class FsWatchDriver:
    """Changes a real folder; makes the next `watchfiles.watch` fail with `ENOSPC`."""

    def __init__(
        self, folder: Path, replace_watch: Callable[[Callable[..., object]], None]
    ) -> None:
        """`replace_watch` makes `watchfiles.watch` the given function for the rest of the test
        (the test's `monkeypatch`)."""
        self.folder = folder
        self._replace_watch = replace_watch
        self._writes = 0

    def touch(self, path: Path) -> None:
        self._writes += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"write {self._writes}\n")

    def fail(self) -> None:
        def no_watches_left(*paths: object, **options: object) -> NoReturn:
            raise OSError(errno.ENOSPC, "inotify watch limit reached")

        self._replace_watch(no_watches_left)

    async def settle(self, notices: QuietNotices) -> None:
        await notices.quiet(SETTLE_S)
