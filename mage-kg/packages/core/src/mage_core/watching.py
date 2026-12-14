"""The folder watcher port: which changes in a repository's folder are reported, and how.

A watcher reports the changed paths of a repository (never MAGE's own folders, never git's
internals) as batches. It does not wait for quiet: the indexer that consumes the notices owns the
quiet period. No IO: `is_relevant` is pure path arithmetic over the strings a watcher hands in.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Literal, Protocol

type Updates = Literal["live", "limited"]
"""`live`: changes are reported as they happen. `limited`: the watch failed, nothing more is
reported, and the indexer indexes on a timer instead."""


@dataclass(frozen=True)
class WatchTarget:
    """What to watch for one repository (all paths canonical and absolute)."""

    folder: Path
    excluded: tuple[Path, ...]
    """MAGE's own folders: never relevant, so the engine's writes never wake an indexer."""


@dataclass(frozen=True)
class WatchNotice:
    """One batch of changes. `paths` are the absolute relevant changed paths, sorted, and never
    empty for `live`; for `limited` they are empty."""

    paths: tuple[str, ...]
    updates: Updates


type OnNotice = Callable[[WatchNotice], None]
"""Called on the event loop."""


class Watch(Protocol):
    @property
    def updates(self) -> Updates: ...

    def ignore(self, prefixes: Collection[str]) -> None:
        """Replace the ignored folder prefixes (relative POSIX paths without a trailing `/`, from
        the latest listing). Safe to call from any thread."""
        ...

    async def stop(self) -> None:
        """Return once nothing more will be reported and the watching thread has ended.
        Idempotent."""
        ...


class FolderWatcher(Protocol):
    async def start(self, target: WatchTarget, on_notice: OnNotice) -> Watch:
        """Start watching and return once the watch is established, so a change made after this
        returns is reported. A watch that cannot be established, or fails later, reports
        `limited` through `on_notice` instead of raising."""
        ...


def is_relevant(path: str, target: WatchTarget, ignored: Collection[str]) -> bool:
    """Whether a change at the absolute `path` should be reported for `target`.

    A path counts when it is under the folder, not under an excluded folder, not under an ignored
    prefix, and has no `.git` component (git's own files, a nested repository's or a submodule's
    git data): git's files change no code.
    """
    changed = PurePath(path)
    if not changed.is_relative_to(target.folder):
        return False
    if any(changed.is_relative_to(own) for own in target.excluded):
        return False
    relative = changed.relative_to(target.folder).parts
    if ".git" in relative:
        return False
    return not any(_starts_with(relative, PurePath(prefix).parts) for prefix in ignored)


def _starts_with(parts: tuple[str, ...], prefix: tuple[str, ...]) -> bool:
    return len(prefix) > 0 and parts[: len(prefix)] == prefix
