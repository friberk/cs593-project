"""`is_relevant`: which changed paths a repository's watcher reports (pure; no folders are read)."""

from pathlib import Path

from mage_core.watching import WatchTarget, is_relevant

_FOLDER = Path("/work/repo")
_OWN = Path("/work/repo/.mage-data")
_NO_PREFIXES: tuple[str, ...] = ()


def _target() -> WatchTarget:
    return WatchTarget(folder=_FOLDER, excluded=(_OWN,))


def test_a_change_in_the_folder_is_relevant() -> None:
    assert is_relevant("/work/repo/src/app.py", _target(), _NO_PREFIXES)


def test_changes_under_ignored_prefixes_are_not_relevant() -> None:
    ignored = ["build", "web/node_modules"]

    assert not is_relevant("/work/repo/build/out.bin", _target(), ignored)
    assert not is_relevant("/work/repo/build", _target(), ignored)
    assert not is_relevant("/work/repo/web/node_modules/x/index.js", _target(), ignored)
    assert is_relevant("/work/repo/web/src/index.js", _target(), ignored)


def test_prefixes_match_whole_parts() -> None:
    assert is_relevant("/work/repo/buildings/x", _target(), ["build"])
    assert not is_relevant("/work/repo/build/x", _target(), ["build"])


def test_changes_under_own_folders_are_not_relevant() -> None:
    assert not is_relevant("/work/repo/.mage-data/mage.sqlite3", _target(), _NO_PREFIXES)
    assert not is_relevant("/work/repo/.mage-data", _target(), _NO_PREFIXES)
    assert is_relevant("/work/repo/.mage-data-notes.md", _target(), _NO_PREFIXES)


def test_nothing_in_a_git_dir_is_relevant() -> None:
    """git's own files change no code: not its index, not its exclude file, not HEAD or refs."""
    for irrelevant in (
        "index",
        "index.lock",
        "info/exclude",
        "HEAD",
        "refs/heads/main",
        "packed-refs",
        "objects/ab/cdef",
        "config",
    ):
        assert not is_relevant(f"/work/repo/.git/{irrelevant}", _target(), _NO_PREFIXES), irrelevant


def test_a_nested_repositorys_git_data_is_not_relevant() -> None:
    assert not is_relevant("/work/repo/vendor/lib/.git/HEAD", _target(), _NO_PREFIXES)
    assert not is_relevant("/work/repo/vendor/lib/.git", _target(), _NO_PREFIXES)
    assert is_relevant("/work/repo/vendor/lib/src/lib.py", _target(), _NO_PREFIXES)


def test_a_path_outside_the_watched_folder_is_not_relevant() -> None:
    assert not is_relevant("/work/other/file.txt", _target(), _NO_PREFIXES)
    assert not is_relevant("/work/repository/file.txt", _target(), _NO_PREFIXES)
