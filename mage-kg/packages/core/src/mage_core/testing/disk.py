"""Test support: an in-memory filesystem for the fake file reader and the world's index worker
(`FakeFileReader`, `WorldIndexWorker`), so their tests need no folders.

Paths are absolute POSIX paths. Every change stamps the entry's `mtime_ns` and `ctime_ns` from the
clock's `now()` (or from the `mtime_ns` a caller gives `touch`). Every change also calls
`on_change(path)`, the way a watcher would hear of it.
"""

import posixpath
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from mage_core.testing.clock import FakeClock

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_DEVICE = 1
_MODES = {"file": 0o100644, "link": 0o120777, "fifo": 0o010644, "dir": 0o040755}

type Kind = Literal["file", "link", "fifo", "dir"]


@dataclass(frozen=True)
class DiskStat:
    """What `lstat` would say about an entry. A symlink's `size` is its target's length."""

    kind: Kind
    size: int
    mtime_ns: int
    ctime_ns: int
    ino: int
    dev: int
    mode: int
    dataless: bool


@dataclass
class _Entry:
    kind: Kind
    mtime_ns: int
    ctime_ns: int
    ino: int
    content: bytes = b""
    target: str = ""
    denied: bool = False
    dataless: bool = False
    flaky: bool = False


@dataclass(kw_only=True)
class FakeDisk:
    """The filesystem. `reads` counts the files `read` was asked for."""

    clock: FakeClock = field(kw_only=False)
    on_change: Callable[[str], None] | None = None
    reads: int = field(init=False, default=0)
    _entries: dict[str, _Entry] = field(init=False, default_factory=dict[str, _Entry])
    _next_ino: int = field(init=False, default=1)

    # -- changes ----------------------------------------------------------------------------------

    def mkdir(self, path: str) -> None:
        self._make_dir(path)
        self._changed(path)

    def write(self, path: str, content: bytes) -> None:
        entry = self._put(path, "file")
        entry.content = content
        self._changed(path)

    def link(self, path: str, target: str) -> None:
        self._put(path, "link").target = target
        self._changed(path)

    def fifo(self, path: str) -> None:
        self._put(path, "fifo")
        self._changed(path)

    def remove(self, path: str) -> None:
        for name in [name for name in self._entries if _within(name, path)]:
            del self._entries[name]
        self._changed(path)

    def deny(self, path: str) -> None:
        """Reading the file, or listing the folder, fails with `PermissionError`. Like a `chmod`, it
        changes the entry's times, and the entry shows no permissions."""
        entry = self._existing(path)
        entry.denied = True
        self._stamp(entry)
        self._changed(path)

    def dataless(self, path: str) -> None:
        """The file's content lives elsewhere (a cloud placeholder): it must not be opened."""
        entry = self._existing(path)
        entry.dataless = True
        self._stamp(entry)
        self._changed(path)

    def flaky(self, path: str) -> None:
        """The file changes on every read, so no read of it is ever stable."""
        entry = self._existing(path)
        entry.flaky = True
        self._stamp(entry)
        self._changed(path)

    def touch(self, path: str, *, mtime_ns: int | None = None) -> None:
        """Same bytes, new times: `mtime_ns` when given, otherwise the clock's."""
        self._stamp(self._existing(path), mtime_ns)
        self._changed(path)

    # -- reading ----------------------------------------------------------------------------------

    def stat(self, path: str) -> DiskStat | None:
        """The entry's `lstat`; `None` when it, or a parent folder, is missing or not a folder.
        Raises `PermissionError` when a parent folder is denied."""
        entry = self._lookup(path)
        if entry is None:
            return None
        size = len(entry.target.encode()) if entry.kind == "link" else len(entry.content)
        return DiskStat(
            entry.kind,
            size,
            entry.mtime_ns,
            entry.ctime_ns,
            entry.ino,
            _DEVICE,
            _MODES[entry.kind] & ~0o777 if entry.denied else _MODES[entry.kind],
            entry.dataless,
        )

    def read(self, path: str) -> bytes:
        """The file's bytes (a flaky file changes as it is read). Raises `FileNotFoundError` for a
        path that is not a file, `PermissionError` for a denied file."""
        entry = self._lookup(path)
        if entry is None or entry.kind != "file":
            raise FileNotFoundError(path)
        if entry.denied:
            raise PermissionError(path)
        self.reads += 1
        content = entry.content
        if entry.flaky:
            entry.content += b"."
            entry.mtime_ns += 1
        return content

    def readlink(self, path: str) -> str:
        entry = self._lookup(path)
        if entry is None or entry.kind != "link":
            raise FileNotFoundError(path)
        return entry.target

    def children(self, path: str) -> list[str]:
        """The names in a folder, sorted. Raises `FileNotFoundError` when it is not a folder and
        `PermissionError` when it is denied."""
        entry = self._lookup(path)
        if entry is None or entry.kind != "dir":
            raise FileNotFoundError(path)
        if entry.denied:
            raise PermissionError(path)
        return sorted(
            posixpath.basename(name)
            for name in self._entries
            if posixpath.dirname(name) == path.rstrip("/")
        )

    # -- internals --------------------------------------------------------------------------------

    def _now_ns(self) -> int:
        return round((self.clock.now() - _EPOCH) / timedelta(microseconds=1)) * 1000

    def _stamp(self, entry: _Entry, mtime_ns: int | None = None) -> None:
        stamp = self._now_ns() if mtime_ns is None else mtime_ns
        entry.mtime_ns = stamp
        entry.ctime_ns = stamp

    def _changed(self, path: str) -> None:
        if self.on_change is not None:
            self.on_change(path)

    def _new(self, kind: Kind) -> _Entry:
        entry = _Entry(kind, 0, 0, self._next_ino)
        self._next_ino += 1
        self._stamp(entry)
        return entry

    def _make_dir(self, path: str) -> None:
        parent = posixpath.dirname(path)
        if parent not in ("", "/") and parent not in self._entries:
            self._make_dir(parent)
        if path not in self._entries:
            self._entries[path] = self._new("dir")

    def _put(self, path: str, kind: Kind) -> _Entry:
        """The entry at `path` as a fresh `kind` (a replaced entry keeps its inode when the kind is
        the same), with the folders above it, stamped."""
        self._make_dir(posixpath.dirname(path))
        existing = self._entries.get(path)
        entry = existing if existing is not None and existing.kind == kind else self._new(kind)
        self._entries[path] = entry
        entry.dataless = False
        entry.flaky = False
        self._stamp(entry)
        return entry

    def _existing(self, path: str) -> _Entry:
        entry = self._entries.get(path)
        if entry is None:
            raise FileNotFoundError(path)
        return entry

    def _lookup(self, path: str) -> _Entry | None:
        parent = posixpath.dirname(path)
        while parent not in ("", "/"):
            entry = self._entries.get(parent)
            if entry is None or entry.kind != "dir":
                return None
            if entry.denied:
                raise PermissionError(parent)
            parent = posixpath.dirname(parent)
        return self._entries.get(path)


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")
