"""Test support for the `DirectoryBrowser` port: an in-memory fake and the contract every browser
meets.

Each adapter's tests subclass `DirectoryBrowserContract` as `Test<Adapter>Contract` and override the
`browser`, `places` and `link_target` fixtures.
"""

import posixpath
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import pytest

from mage_core.browse import (
    DirectoryBrowser,
    DirectoryEntry,
    DirectoryListing,
    DirectoryUnreadable,
    NotADirectory,
    PathNotFound,
    Place,
)


@dataclass(frozen=True)
class FakeDirectory:
    """A folder. `readable=False` makes resolving or listing it fail with `DirectoryUnreadable`.
    Whether it is a git repository comes from the tree: it holds a `.git` entry, folder or
    file."""

    readable: bool = True


@dataclass(frozen=True)
class FakeFile:
    """A regular file."""


@dataclass(frozen=True)
class FakeSymlink:
    """A symbolic link; `target` is absolute, or relative to the folder holding the link."""

    target: str


type FakeNode = FakeDirectory | FakeFile | FakeSymlink

_ROOT = "/"
_MAX_LINK_DEPTH = 16


class FakeDirectoryBrowser:
    """A `DirectoryBrowser` over `tree`, which maps absolute paths to nodes.

    The filesystem root and each place are folders even when `tree` leaves them out; the start
    folder is not (a missing start answers like any missing path). Symlinks are followed while
    resolving.
    """

    def __init__(
        self, *, start: str, places: Sequence[Place], tree: Mapping[str, FakeNode]
    ) -> None:
        self._tree: dict[str, FakeNode] = {_ROOT: FakeDirectory()}
        self._tree.update({place.path: FakeDirectory() for place in places})
        self._tree.update(tree)
        self._start = start
        self._places = tuple(places)

    async def resolve(self, path: str) -> str:
        canonical = self._canonical(path)
        node = self._tree.get(canonical)
        if node is None:
            raise PathNotFound(path)
        if not isinstance(node, FakeDirectory):
            raise NotADirectory(path)
        if not node.readable:
            raise DirectoryUnreadable(canonical)
        return canonical

    async def list_all(self, path: str | None) -> DirectoryListing:
        canonical = await self.resolve(self._start if path is None else path)
        return DirectoryListing(
            path=canonical,
            parent=None if canonical == _ROOT else posixpath.dirname(canonical),
            is_git_repository=self._holds_git_entry(canonical),
            entries=tuple(self._entries(canonical)),
            places=self._places,
        )

    def _entries(self, folder: str) -> list[DirectoryEntry]:
        entries: list[DirectoryEntry] = []
        for child, node in self._tree.items():
            if posixpath.dirname(child) != folder or child == folder:
                continue
            name = posixpath.basename(child)
            if name.startswith("."):
                continue
            target = self._canonical(child) if isinstance(node, FakeSymlink) else child
            if isinstance(self._tree.get(target), FakeDirectory):
                entries.append(DirectoryEntry(name, child, self._holds_git_entry(target)))
        return sorted(entries, key=lambda entry: entry.name.casefold())

    def _holds_git_entry(self, folder: str) -> bool:
        return posixpath.join(folder, ".git") in self._tree

    def _canonical(self, path: str) -> str:
        """Resolve `..` and symlinks without checking that anything exists."""
        if not posixpath.isabs(path):
            raise PathNotFound(path)
        pending = path.split("/")[1:]
        resolved = _ROOT
        followed = 0
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                resolved = posixpath.dirname(resolved)
                continue
            candidate = posixpath.join(resolved, part)
            node = self._tree.get(candidate)
            if isinstance(node, FakeSymlink):
                followed += 1
                if followed > _MAX_LINK_DEPTH:
                    raise PathNotFound(path)
                target = node.target
                if not posixpath.isabs(target):
                    target = posixpath.join(resolved, target)
                pending = target.split("/")[1:] + pending
                resolved = _ROOT
            else:
                resolved = candidate
        return resolved


class DirectoryBrowserContract:
    """Behaviour every `DirectoryBrowser` must show.

    The `browser` fixture is a browser whose start folder holds:

    - `alpha/`, a git repository, holding the file `README.md`;
    - `beta/`, a plain folder;
    - `.hidden/`, a hidden folder;
    - `link-out`, a symbolic link to `link_target`, a canonical folder outside the start folder.

    The browser was given `places`.
    """

    @pytest.fixture
    def browser(self) -> DirectoryBrowser:
        raise NotImplementedError("override with a browser over the documented start folder")

    @pytest.fixture
    def places(self) -> tuple[Place, ...]:
        raise NotImplementedError("override with the places the browser was given")

    @pytest.fixture
    def link_target(self) -> str:
        raise NotImplementedError("override with the canonical folder `link-out` points to")

    @staticmethod
    async def _start(browser: DirectoryBrowser) -> str:
        return (await browser.list_all(None)).path

    async def test_lists_only_visible_directories_sorted(self, browser: DirectoryBrowser) -> None:
        start = await self._start(browser)

        listing = await browser.list_all(start)

        assert [entry.name for entry in listing.entries] == ["alpha", "beta", "link-out"]
        assert [entry.path for entry in listing.entries] == [
            posixpath.join(start, "alpha"),
            posixpath.join(start, "beta"),
            posixpath.join(start, "link-out"),
        ]

    async def test_marks_git_repositories(self, browser: DirectoryBrowser) -> None:
        start = await self._start(browser)

        listing = await browser.list_all(start)
        alpha = await browser.list_all(posixpath.join(start, "alpha"))

        assert {entry.name: entry.is_git_repository for entry in listing.entries} == {
            "alpha": True,
            "beta": False,
            "link-out": False,
        }
        assert alpha.is_git_repository
        assert not listing.is_git_repository

    async def test_defaults_to_the_start_folder(self, browser: DirectoryBrowser) -> None:
        listing = await browser.list_all(None)

        assert [entry.name for entry in listing.entries] == ["alpha", "beta", "link-out"]
        assert listing == await browser.list_all(listing.path)

    async def test_lists_a_folder_outside_the_start(
        self, browser: DirectoryBrowser, link_target: str
    ) -> None:
        above = posixpath.dirname(await self._start(browser))

        assert (await browser.list_all(above)).path == above
        assert (await browser.list_all(link_target)).path == link_target

    async def test_parent_is_none_only_at_the_filesystem_root(
        self, browser: DirectoryBrowser
    ) -> None:
        start = await self._start(browser)

        at_start = await browser.list_all(start)
        at_root = await browser.list_all("/")

        assert at_start.parent == posixpath.dirname(start)
        assert (at_root.path, at_root.parent) == ("/", None)

    async def test_dot_dot_resolves_canonically(self, browser: DirectoryBrowser) -> None:
        start = await self._start(browser)
        up = posixpath.join(start, "alpha", "..", "..")

        assert (await browser.list_all(up)).path == posixpath.dirname(start)
        assert await browser.resolve(up) == posixpath.dirname(start)

    async def test_a_symlink_resolves_to_its_target(
        self, browser: DirectoryBrowser, link_target: str
    ) -> None:
        link = posixpath.join(await self._start(browser), "link-out")

        assert (await browser.list_all(link)).path == link_target
        assert await browser.resolve(link) == link_target

    async def test_a_relative_path_is_not_found(self, browser: DirectoryBrowser) -> None:
        with pytest.raises(PathNotFound) as listed:
            await browser.list_all("alpha")
        with pytest.raises(PathNotFound) as resolved:
            await browser.resolve("alpha")

        assert (listed.value.path, resolved.value.path) == ("alpha", "alpha")

    async def test_resolve_returns_the_canonical_path(self, browser: DirectoryBrowser) -> None:
        start = await self._start(browser)
        untidy = posixpath.join(start, "alpha", "..", "beta") + "/"

        assert await browser.resolve(untidy) == posixpath.join(start, "beta")

    async def test_a_missing_path_raises_not_found(self, browser: DirectoryBrowser) -> None:
        missing = posixpath.join(await self._start(browser), "missing")

        with pytest.raises(PathNotFound) as raised:
            await browser.list_all(missing)

        assert raised.value.path == missing

    async def test_a_file_is_not_a_directory(self, browser: DirectoryBrowser) -> None:
        file = posixpath.join(await self._start(browser), "alpha", "README.md")

        with pytest.raises(NotADirectory) as raised:
            await browser.list_all(file)

        assert raised.value.path == file

    async def test_lists_the_places(
        self, browser: DirectoryBrowser, places: tuple[Place, ...], link_target: str
    ) -> None:
        start = await self._start(browser)

        assert (await browser.list_all(None)).places == places
        assert (await browser.list_all(link_target)).places == places
        assert (await browser.list_all(posixpath.join(start, "alpha"))).places == places
