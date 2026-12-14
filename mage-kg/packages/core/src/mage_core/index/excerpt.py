"""An excerpt of a node's source, and the `FileReader` port it is read through. No IO.

An excerpt starts at the node's line (graphify stores no end line) and holds at most the lines
asked for. Only a file the index's walk kept is ever read.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

VerifiedStatus = Literal["ok", "source_changed", "source_unavailable"]


@dataclass(frozen=True)
class VerifiedText:
    """Verified repository source text read against a frozen SHA-256 digest."""

    status: VerifiedStatus
    text: str | None = None


@dataclass(frozen=True)
class Excerpt:
    file: str
    """Relative to the repository, in POSIX form."""
    start_line: int
    """1-based: the node's line."""
    text: str


class FileUnreadable(Exception):
    """The file cannot be read: it is missing, it is no regular file, it cannot be opened, or its
    path leaves the folder. Its one argument is the path as it was asked for."""


class FileReader(Protocol):
    async def read_text(self, folder: str, relative_path: str) -> str:
        """The text of the file at `relative_path` inside `folder`, decoded as UTF-8 with
        replacement characters. Raises `FileUnreadable`, also for a path that leaves `folder`
        (an absolute path, a `..` above it, or a symlink out of it)."""
        ...

    async def read_verified(
        self,
        folder: str,
        relative_path: str,
        digests: Mapping[str, str] | None,
    ) -> VerifiedText:
        """Read and verify `relative_path` inside `folder` against `digests` (SHA-256 hex).

        Returns `VerifiedText("ok", text)` when `relative_path` is in `digests`, confined to
        `folder`, readable as a regular file, and its SHA-256 matches `digests[relative_path]`;
        `VerifiedText("source_changed")` when the live file's SHA-256 differs; and
        `VerifiedText("source_unavailable")` when the path is unindexed, confined out of `folder`,
        not a regular file, or cannot be read (including when `digests` is `None`)."""
        ...
