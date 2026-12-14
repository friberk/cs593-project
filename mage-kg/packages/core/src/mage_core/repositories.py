"""Repositories the user added, and the store port for them. No IO."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath
from typing import Literal, Protocol

from mage_core.errors import DomainError

type RepositoryId = str


@dataclass(frozen=True)
class Repository:
    id: RepositoryId
    name: str
    path: str
    added_at: datetime


@dataclass(eq=False)
class RepositoryNotFound(DomainError):
    repository_id: RepositoryId


@dataclass(eq=False)
class RepositoryNotIndexed(DomainError):
    """The repository has no index (no graph is loaded for it), so nothing can be read from it or
    derived from it."""

    repository_id: RepositoryId


@dataclass(eq=False)
class RepositoryAlreadyAdded(DomainError):
    """`repository_id` is the id of the repository already added at `path`."""

    repository_id: RepositoryId
    path: str


type FolderNotAllowedReason = Literal["filesystem-root", "own-folder", "inside-own-folder"]


@dataclass(eq=False)
class FolderNotAllowed(DomainError):
    """MAGE will not read this folder as a repository: the filesystem root, one of MAGE's own
    folders, or a folder inside one."""

    path: str
    reason: FolderNotAllowedReason


def check_addable(path: str, own_folders: Sequence[str]) -> None:
    """Raises `FolderNotAllowed` unless the folder at `path` may be added. `path` and
    `own_folders` are canonical, and compared part by part.

    A folder strictly inside an own folder is checked first, so the log folder, inside the data
    folder, is `inside-own-folder`. A folder that holds an own folder may be added only if its
    `.mage` subfolder does not equal, lie inside, or contain any own folder.
    """
    folder = PurePath(path)
    if folder == folder.parent:
        raise FolderNotAllowed(path, "filesystem-root")
    owns = [PurePath(own) for own in own_folders]
    if any(folder != own and folder.is_relative_to(own) for own in owns):
        raise FolderNotAllowed(path, "inside-own-folder")
    mage_dir = folder / ".mage"
    if folder in owns or any(
        mage_dir.is_relative_to(own) or own.is_relative_to(mage_dir) for own in owns
    ):
        raise FolderNotAllowed(path, "own-folder")


class RepositoryStore(Protocol):
    async def add(self, repository: Repository) -> None:
        """Raises `RepositoryAlreadyAdded` when a repository with the same path exists."""
        ...

    async def get(self, repository_id: RepositoryId) -> Repository | None: ...

    async def get_by_path(self, path: str) -> Repository | None: ...

    async def list_all(self) -> list[Repository]:
        """Every repository, in the order added."""
        ...

    async def remove(self, repository_id: RepositoryId) -> None:
        """Raises `RepositoryNotFound`."""
        ...


class RepositoryFolders(Protocol):
    async def remove(self, repository_id: RepositoryId) -> None:
        """Removes MAGE's derived work folder (`WorkLayout`) for the repository; quiet when none
        exists. Never touches the repository's own folder or `.mage/`."""
        ...
