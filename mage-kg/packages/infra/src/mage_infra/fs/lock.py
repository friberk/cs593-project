"""Per-repository advisory file lock over `<repo>/.mage/.lock` (`fcntl.flock`)."""

import fcntl
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore


class RepoLockedError(RuntimeError):
    """Another process or open descriptor holds `<repo>/.mage/.lock`."""


@contextmanager
def repo_lock(repo_root: Path, *, blocking: bool) -> Generator[None]:
    """Acquire an exclusive `fcntl.flock` on `<repo_root>/.mage/.lock`.

    Creates `<repo_root>/.mage` with `mkdir(exist_ok=True)` (never `parents=True`, so a deleted
    repository folder raises `FileNotFoundError` instead of being recreated) and creates
    `.gitignore` once if absent via `ensure_mage_gitignore`.
    """
    layout = RepoMageLayout(repo_root)
    layout.root.mkdir(exist_ok=True)
    fd = os.open(layout.lock, os.O_RDWR | os.O_CREAT, 0o600)
    flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        fcntl.flock(fd, flags)
    except BlockingIOError as exc:
        os.close(fd)
        raise RepoLockedError(str(layout.lock)) from exc
    except BaseException:
        os.close(fd)
        raise
    try:
        ensure_mage_gitignore(layout.root)
        yield
    finally:
        os.close(fd)
