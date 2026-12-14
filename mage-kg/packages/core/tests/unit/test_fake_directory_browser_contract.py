import pytest
from mage_core.browse import DirectoryBrowser, DirectoryUnreadable, PathNotFound, Place
from mage_core.testing.browse import (
    DirectoryBrowserContract,
    FakeDirectory,
    FakeDirectoryBrowser,
    FakeFile,
    FakeSymlink,
)

_HOME = "/home/user"
_START = f"{_HOME}/code"
_PLACES = (Place("Home", _HOME),)
_TREE = {
    _START: FakeDirectory(),
    f"{_START}/alpha": FakeDirectory(),
    f"{_START}/alpha/README.md": FakeFile(),
    f"{_START}/alpha/.git": FakeDirectory(),
    f"{_START}/beta": FakeDirectory(),
    f"{_START}/.hidden": FakeDirectory(),
    f"{_START}/link-out": FakeSymlink("/etc"),
    "/etc": FakeDirectory(),
}


class TestFakeDirectoryBrowserContract(DirectoryBrowserContract):
    @pytest.fixture
    def places(self) -> tuple[Place, ...]:
        return _PLACES

    @pytest.fixture
    def link_target(self) -> str:
        return "/etc"

    @pytest.fixture
    def browser(self) -> DirectoryBrowser:
        return FakeDirectoryBrowser(start=_START, places=_PLACES, tree=_TREE)


async def test_a_relative_symlink_is_listed_and_followed() -> None:
    browser = FakeDirectoryBrowser(
        start=_HOME,
        places=_PLACES,
        tree={f"{_HOME}/real": FakeDirectory(), f"{_HOME}/shortcut": FakeSymlink("real")},
    )

    listing = await browser.list_all(None)

    assert [entry.name for entry in listing.entries] == ["real", "shortcut"]
    assert await browser.resolve(f"{_HOME}/shortcut") == f"{_HOME}/real"


async def test_an_unreadable_folder_raises_directory_unreadable() -> None:
    browser = FakeDirectoryBrowser(
        start=_HOME, places=_PLACES, tree={f"{_HOME}/private": FakeDirectory(readable=False)}
    )

    with pytest.raises(DirectoryUnreadable) as listed:
        await browser.list_all(f"{_HOME}/private")
    with pytest.raises(DirectoryUnreadable) as resolved:
        await browser.resolve(f"{_HOME}/private")

    assert (listed.value.path, resolved.value.path) == (f"{_HOME}/private", f"{_HOME}/private")


async def test_a_missing_start_folder_is_not_found() -> None:
    browser = FakeDirectoryBrowser(start=f"{_HOME}/gone", places=_PLACES, tree={})

    with pytest.raises(PathNotFound):
        await browser.list_all(None)


async def test_a_folder_holding_a_git_file_is_a_git_repository() -> None:
    """A linked worktree's `.git` is a file, not a folder."""
    browser = FakeDirectoryBrowser(
        start=_HOME,
        places=_PLACES,
        tree={f"{_HOME}/linked": FakeDirectory(), f"{_HOME}/linked/.git": FakeFile()},
    )

    listing = await browser.list_all(_HOME)

    assert [(e.name, e.is_git_repository) for e in listing.entries] == [("linked", True)]
