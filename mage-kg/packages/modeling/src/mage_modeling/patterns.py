"""Glob patterns over a repository's kept files (spec section 9.4a).

A realization entry is one pattern, repository-relative, matched with Python's own path matching
(`PurePosixPath.full_match`). Matching is case-sensitive, `**` means any depth, and a pattern is
matched against the files the run's frozen index kept, never against the disk.
"""

from collections.abc import Collection
from pathlib import PurePosixPath


class PatternError(ValueError):
    """A pattern that could leave the repository, or that has a second spelling of its path."""


def _validate(pattern: str) -> None:
    if not pattern:
        raise PatternError("a pattern cannot be empty")
    if "\\" in pattern:
        raise PatternError(f"a pattern uses forward slashes, not backslashes: {pattern!r}")
    if pattern.startswith("/"):
        raise PatternError(f"a pattern is relative to the repository, not absolute: {pattern!r}")
    parts = pattern.split("/")
    if ".." in parts:
        raise PatternError(f"a pattern cannot leave the repository with '..': {pattern!r}")
    # pathlib would silently drop these, so the pattern would not mean what it says
    if "." in parts or "" in parts:
        raise PatternError(
            f"a pattern has one spelling per path, without '.' or empty parts: {pattern!r}"
        )


def matched(pattern: str, files: Collection[str]) -> frozenset[str]:
    """The files that the pattern matches, of the kept files given."""
    _validate(pattern)
    return frozenset(
        file for file in files if PurePosixPath(file).full_match(pattern, case_sensitive=True)
    )
