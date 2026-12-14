"""Browsing folders to pick one to add: any folder the operating system lets MAGE read. No IO."""

from dataclasses import dataclass
from typing import Protocol

from mage_core.errors import DomainError


@dataclass(frozen=True)
class DirectoryEntry:
    name: str
    path: str
    is_git_repository: bool


@dataclass(frozen=True)
class Place:
    """A folder the add dialog offers as a shortcut (in v1, the home folder). `path` is
    canonical."""

    name: str
    path: str


@dataclass(frozen=True)
class DirectoryListing:
    """The visible sub-folders of `path`, and the places. `parent` is `None` only at the
    filesystem root."""

    path: str
    parent: str | None
    is_git_repository: bool
    entries: tuple[DirectoryEntry, ...]
    places: tuple[Place, ...]


@dataclass(eq=False)
class PathNotFound(DomainError):
    path: str


@dataclass(eq=False)
class NotADirectory(DomainError):
    path: str


@dataclass(eq=False)
class DirectoryUnreadable(DomainError):
    path: str


class DirectoryBrowser(Protocol):
    async def resolve(self, path: str) -> str:
        """The canonical path (`..` and symlinks resolved) of an existing folder that can be
        listed. Raises `PathNotFound` (a relative path included), `NotADirectory` or
        `DirectoryUnreadable` (the operating system refuses to look at the folder or to list it,
        as a macOS privacy denial does)."""
        ...

    async def list_all(self, path: str | None) -> DirectoryListing:
        """The visible sub-folders of `path` (the start folder when `None`), sorted
        case-insensitively; symlinked folders are listed and followed. Hidden folders and
        anything that is not a folder are left out. Raises what `resolve` raises (a start folder
        that does not exist answers like any missing path)."""
        ...
