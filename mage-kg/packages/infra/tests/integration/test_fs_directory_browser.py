import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from mage_core.browse import DirectoryEntry, DirectoryUnreadable, PathNotFound, Place
from mage_infra.fs.browser import FsDirectoryBrowser

_PLACES = (Place("Home", "/"),)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir()
    return root


def browser_at(start: Path) -> FsDirectoryBrowser:
    return FsDirectoryBrowser(start=start, places=_PLACES)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS keeps /var under /private")
async def test_var_and_private_var_resolve_to_the_same_folder(tmp_path: Path) -> None:
    private = tmp_path  # pytest's temp folders are canonical
    assert str(private).startswith("/private/var/")
    alias = Path(str(private).removeprefix("/private"))
    (private / "project").mkdir()
    browser = browser_at(alias)

    via_alias = await browser.list_all(str(alias / "project"))
    via_private = await browser.list_all(str(private / "project"))

    assert (await browser.list_all(None)).path == str(private)
    assert via_alias == via_private
    assert via_alias.path == str(private / "project")
    assert await browser.resolve(str(alias / "project")) == str(private / "project")


@pytest.fixture
def unreadable(root: Path) -> Iterator[Path]:
    folder = root / "locked"
    folder.mkdir()
    folder.chmod(0o000)
    yield folder
    folder.chmod(0o755)


async def test_unreadable_directory_raises_directory_unreadable(unreadable: Path) -> None:
    browser = browser_at(unreadable.parent)

    with pytest.raises(DirectoryUnreadable) as raised:
        await browser.list_all(str(unreadable))

    assert raised.value.path == str(unreadable)


async def test_resolve_refuses_an_unlistable_folder(unreadable: Path) -> None:
    """Adding resolves first: a folder that cannot be listed cannot be read, so it is refused
    before anything is stored."""
    browser = browser_at(unreadable.parent)

    with pytest.raises(DirectoryUnreadable) as raised:
        await browser.resolve(str(unreadable / ".." / unreadable.name))

    assert raised.value.path == str(unreadable)


async def test_a_folder_inside_an_unreadable_one_is_unreadable(unreadable: Path) -> None:
    browser = browser_at(unreadable.parent)

    with pytest.raises(DirectoryUnreadable) as raised:
        await browser.list_all(str(unreadable / ".." / unreadable.name / "inner"))

    assert raised.value.path == str(unreadable / "inner")  # canonical, as for the folder itself


async def test_symlinked_folders_are_listed_and_followed(tmp_path: Path, root: Path) -> None:
    (root / "real" / ".git").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (root / "link-in").symlink_to(root / "real", target_is_directory=True)
    (root / "link-out").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    (root / "to-hidden").symlink_to(root / "real" / ".git")  # a visible name for a hidden folder
    (root / "notes.txt").write_text("a file\n")
    (root / "dangling").symlink_to(root / "missing")
    browser = browser_at(root)

    listing = await browser.list_all(str(root))
    through_link = await browser.list_all(str(root / "link-in"))

    assert listing.entries == (
        DirectoryEntry("link-in", str(root / "link-in"), True),
        DirectoryEntry("link-out", str(root / "link-out"), False),
        DirectoryEntry("real", str(root / "real"), True),
        DirectoryEntry("to-hidden", str(root / "to-hidden"), False),
    )
    assert through_link.path == str(root / "real")
    assert through_link.is_git_repository


async def test_entries_sort_case_insensitively(root: Path) -> None:
    for name in ("beta", "Alpha", "gamma", "Delta"):
        (root / name).mkdir()

    listing = await browser_at(root).list_all(None)

    assert [entry.name for entry in listing.entries] == ["Alpha", "beta", "Delta", "gamma"]


async def test_a_git_file_marks_a_linked_worktree_as_a_repository(root: Path) -> None:
    (root / "worktree").mkdir()
    (root / "worktree" / ".git").write_text("gitdir: /somewhere/.git/worktrees/w\n")

    listing = await browser_at(root).list_all(None)

    assert listing.entries == (DirectoryEntry("worktree", str(root / "worktree"), True),)


async def test_a_missing_start_folder_is_not_found(tmp_path: Path) -> None:
    with pytest.raises(PathNotFound) as raised:
        await browser_at(tmp_path / "gone").list_all(None)

    assert raised.value.path == str(tmp_path / "gone")


async def test_a_path_with_a_nul_byte_is_not_found(root: Path) -> None:
    with pytest.raises(PathNotFound):
        await browser_at(root).resolve(f"{root}/a\0b")


def test_a_relative_start_is_refused() -> None:
    with pytest.raises(ValueError, match="absolute"):
        browser_at(Path("relative"))
