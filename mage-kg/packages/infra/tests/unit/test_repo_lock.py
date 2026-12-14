import threading
from pathlib import Path

import pytest
from mage_infra.fs.lock import RepoLockedError, repo_lock


def test_repo_lock_creates_mage_dir_lock_and_gitignore_once(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    with repo_lock(repo, blocking=False):
        assert (repo / ".mage").is_dir()
        assert (repo / ".mage" / ".lock").is_file()
        gitignore = repo / ".mage" / ".gitignore"
        assert gitignore.read_text(encoding="utf-8").splitlines() == [
            "index/",
            "history.sqlite3",
            "history.sqlite3-journal",
            ".lock",
            ".publishing/",
            ".model.old/",
        ]

    gitignore.write_text("custom\n", encoding="utf-8")
    with repo_lock(repo, blocking=True):
        assert gitignore.read_text(encoding="utf-8") == "custom\n"


def test_repo_lock_does_not_recreate_deleted_repository_folder(tmp_path: Path) -> None:
    missing_repo = tmp_path / "deleted-repo"

    with pytest.raises(FileNotFoundError), repo_lock(missing_repo, blocking=True):
        pass

    assert not missing_repo.exists()


def test_non_blocking_repo_lock_contends_across_two_open_fds_and_releases(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    with (
        repo_lock(repo, blocking=True),
        pytest.raises(RepoLockedError),
        repo_lock(repo, blocking=False),
    ):
        pass

    with repo_lock(repo, blocking=False):
        pass


def test_blocking_repo_lock_waits_for_holder_to_release(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    acquired = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def holder() -> None:
        with repo_lock(repo, blocking=True):
            acquired.set()
            assert release.wait(timeout=5.0)

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert acquired.wait(timeout=5.0)

    def waiter() -> None:
        with repo_lock(repo, blocking=True):
            finished.set()

    waiter_thread = threading.Thread(target=waiter, daemon=True)
    waiter_thread.start()
    assert not finished.is_set()

    release.set()
    thread.join(timeout=5.0)
    waiter_thread.join(timeout=5.0)
    assert finished.is_set()


def test_repo_lock_supports_paths_with_spaces_and_percent(tmp_path: Path) -> None:
    repo = tmp_path / "My Repo %20"
    repo.mkdir()

    with repo_lock(repo, blocking=False):
        assert (repo / ".mage" / ".lock").is_file()
