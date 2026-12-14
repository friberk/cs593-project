"""A test session leaves its temporary folders for pytest to delete in a later session.

pytest keeps the newest few `pytest-N` folders and deletes older ones when a session ends. When
that deletion fails on something other than an `OSError` (a folder with no read permission makes
`rm_rf` warn, and the project's `filterwarnings = ["error"]` turns the warning into an exception),
pytest abandons its scan of the temporary root half way: its `os.scandir` iterator is finalised
unclosed, a `ResourceWarning` fails a run whose tests all passed, and the folder stays behind. A
session killed in the middle of such a test leaves the folder behind, so the root conftest makes
what earlier sessions left removable when a session starts.
"""

import getpass
import os
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).parents[2]
_SESSIONS = 4
_RETAINED = 1  # `tmp_path_retention_count`: so the second session already deletes the first's

_TEST_THAT_PASSES = "def test_passes(): pass\n"

_TEST_THAT_LEAVES_A_LOCKED_FOLDER = """
import os

def test_leaves_a_folder_nobody_may_read(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "kept.txt").write_text("x")
    os.chmod(locked, 0o000)
"""


def _make_removable(root: Path) -> None:
    for current, folders, _ in os.walk(root):
        os.chmod(current, stat.S_IRWXU)
        for folder in folders:
            os.chmod(Path(current, folder), stat.S_IRWXU)


def _thaw(root: Path) -> None:
    """Undo `os.chflags(..., UF_IMMUTABLE)` wherever pytest's clean-up moved the folder to."""
    for current, folders, _ in os.walk(root):
        for folder in folders:
            os.chflags(Path(current, folder), 0)


def _project(tmp_path: Path, test_body: str) -> Path:
    """A scratch project with the root conftest and this repository's warning filters."""
    project = tmp_path / "project"
    filters = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())["tool"]["pytest"][
        "ini_options"
    ]["filterwarnings"]
    (project / "pkg/tests/unit").mkdir(parents=True)
    (project / "pytest.ini").write_text(
        "[pytest]\n"
        "markers =\n    unit\n    integration\n    e2e\n"
        f"tmp_path_retention_count = {_RETAINED}\n"
        "filterwarnings =\n" + "".join(f"    {item}\n" for item in filters)
    )
    (project / "conftest.py").write_text((_REPO_ROOT / "conftest.py").read_text())
    (project / "pkg/tests/unit/test_scratch.py").write_text(test_body)
    return project


def _users_temporary_root(temporary_root: Path) -> Path:
    """Where pytest keeps its numbered folders for the current user."""
    folder = temporary_root / f"pytest-of-{getpass.getuser()}"
    folder.mkdir(mode=0o700, parents=True)
    return folder


def _leave_unreadable_folder(session_folder: Path) -> Path:
    """What a session killed in the middle of the test above leaves behind."""
    locked = session_folder / "locked"
    locked.mkdir(mode=0o700, parents=True)
    (locked / "kept.txt").write_text("x")
    locked.chmod(0o000)
    return locked


def _run_session(project: Path, temporary_root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:randomly", "-q"],
        cwd=project,
        env={**os.environ, "PYTEST_DEBUG_TEMPROOT": str(temporary_root)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _succeeded_cleanly(session: subprocess.CompletedProcess[str]) -> bool:
    return session.returncode == 0 and "unclosed scandir iterator" not in (
        session.stderr + session.stdout
    )


def test_sessions_that_leave_unreadable_folders_do_not_break_later_sessions(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, _TEST_THAT_LEAVES_A_LOCKED_FOLDER)
    temporary_root = tmp_path / "temporary-root"  # the sessions' own, outside what they collect
    temporary_root.mkdir()

    try:
        sessions = [_run_session(project, temporary_root) for _ in range(_SESSIONS)]
    finally:
        _make_removable(temporary_root)  # so this test's own cleanup can delete what is left

    assert [_succeeded_cleanly(session) for session in sessions] == [True] * _SESSIONS


def test_a_session_repairs_the_folders_a_killed_session_left_behind(tmp_path: Path) -> None:
    project = _project(tmp_path, _TEST_THAT_PASSES)
    users_root = _users_temporary_root(tmp_path / "temporary-root")
    _leave_unreadable_folder(users_root / "pytest-0")  # pytest deletes this one at the end
    _leave_unreadable_folder(users_root / "garbage-x")  # and this one: a clean-up that failed

    try:
        session = _run_session(project, users_root.parent)
    finally:
        _make_removable(users_root)

    assert _succeeded_cleanly(session), session.stdout + session.stderr


def test_a_session_leaves_the_folders_of_a_session_still_running_alone(tmp_path: Path) -> None:
    project = _project(tmp_path, _TEST_THAT_PASSES)
    users_root = _users_temporary_root(tmp_path / "temporary-root")
    running = users_root / "pytest-0"
    locked = _leave_unreadable_folder(running)
    (running / ".lock").write_text(str(os.getpid()))  # pytest's mark of a session in use

    try:
        session = _run_session(project, users_root.parent)
        mode_afterwards = stat.S_IMODE(locked.stat().st_mode)
    finally:
        _make_removable(users_root)

    assert (_succeeded_cleanly(session), mode_afterwards) == (True, 0o000)


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="needs a folder chmod cannot change")
def test_a_folder_that_cannot_be_repaired_does_not_fail_the_session(tmp_path: Path) -> None:
    project = _project(tmp_path, _TEST_THAT_PASSES)
    users_root = _users_temporary_root(tmp_path / "temporary-root")
    frozen = users_root / "pytest-0" / "frozen"
    frozen.mkdir(parents=True)
    os.chflags(frozen, stat.UF_IMMUTABLE)  # chmod now fails with EPERM

    try:
        session = _run_session(project, users_root.parent)
    finally:
        _thaw(users_root)  # pytest may have moved it: leave nothing the real clean-up cannot delete
        _make_removable(users_root)

    assert _succeeded_cleanly(session), session.stdout + session.stderr
