"""`FsDirectoryBrowser`: lists folders on disk, anywhere the operating system lets MAGE read.

Every path is canonicalised with `realpath` (so `..` and symlinks are resolved, and macOS's `/var`
becomes `/private/var`). Symlinked folders are listed and followed. A folder the operating system
will not let MAGE open or list, including a macOS privacy (TCC) denial, is `DirectoryUnreadable`.
"""

import asyncio
import os
import stat
from collections.abc import Sequence
from pathlib import Path

from mage_core.browse import (
    DirectoryEntry,
    DirectoryListing,
    DirectoryUnreadable,
    NotADirectory,
    PathNotFound,
    Place,
)

_ROOT = "/"


class FsDirectoryBrowser:
    """A `DirectoryBrowser` over the real filesystem. `start` (absolute) is listed when no path
    is given; `places` are handed back with every listing."""

    def __init__(self, *, start: Path, places: Sequence[Place]) -> None:
        if not start.is_absolute():
            raise ValueError(f"the start folder must be absolute: {start}")
        self._start = str(start)
        self._places = tuple(places)

    async def resolve(self, path: str) -> str:
        return await asyncio.to_thread(self._resolve, path)

    async def list_all(self, path: str | None) -> DirectoryListing:
        return await asyncio.to_thread(self._list, self._start if path is None else path)

    def _resolve(self, path: str) -> str:
        if not os.path.isabs(path):
            raise PathNotFound(path)
        try:
            canonical = os.path.realpath(path)
        except ValueError as invalid:  # an embedded NUL byte names nothing
            raise PathNotFound(path) from invalid
        try:
            mode = os.stat(canonical).st_mode
        except PermissionError as denied:
            raise DirectoryUnreadable(canonical) from denied
        except OSError as missing:
            raise PathNotFound(path) from missing
        if not stat.S_ISDIR(mode):
            raise NotADirectory(path)
        try:  # listable: opening it for reading is what listing it needs
            os.close(os.open(canonical, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        except PermissionError as denied:
            raise DirectoryUnreadable(canonical) from denied
        return canonical

    def _list(self, path: str) -> DirectoryListing:
        canonical = self._resolve(path)
        try:
            with os.scandir(canonical) as children:
                entries = [entry for child in children if (entry := _entry(child))]
        except PermissionError as denied:
            raise DirectoryUnreadable(canonical) from denied
        return DirectoryListing(
            path=canonical,
            parent=None if canonical == _ROOT else os.path.dirname(canonical),
            is_git_repository=_holds_git_entry(canonical),
            entries=tuple(sorted(entries, key=lambda entry: entry.name.casefold())),
            places=self._places,
        )


def _entry(child: os.DirEntry[str]) -> DirectoryEntry | None:
    """`child` as a listed folder, or `None` when it is hidden or not a folder (a symlink is
    followed to see)."""
    if child.name.startswith("."):
        return None
    if child.is_symlink():
        target = os.path.realpath(child.path)
        if not os.path.isdir(target):
            return None
    elif child.is_dir(follow_symlinks=False):
        target = child.path
    else:
        return None
    return DirectoryEntry(child.name, child.path, _holds_git_entry(target))


def _holds_git_entry(folder: str) -> bool:
    """A `.git` folder, or the `.git` file of a linked worktree; no git call."""
    return os.path.lexists(os.path.join(folder, ".git"))
