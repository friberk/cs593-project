"""Root pytest configuration: derive markers from the test directory layout, and leave temporary
folders removable.

Every test must live under `<pkg>/tests/unit/`, `<pkg>/tests/integration/` or
`<pkg>/tests/e2e/`. A test anywhere else would carry no marker and be silently
deselected by `-m unit` / `-m integration`, so collection fails loudly instead.
"""

import contextlib
import os
import stat
import time
from datetime import timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from hypothesis import settings

# Contract suites live in the test-support packages rather than in test modules, so pytest would
# not rewrite their asserts: register them, so a failing contract shows the values it compared.
pytest.register_assert_rewrite("mage_core.testing", "mage_infra.testing")

# Hypothesis runs derandomised (the same examples on every run and machine), with a deadline that
# suits parallel runs and no example database (Hypothesis still caches constants in `.hypothesis/`).
settings.register_profile(
    "mage",
    derandomize=True,
    deadline=timedelta(seconds=2),
    database=None,
    print_blob=False,
)
settings.load_profile("mage")

_MARKERS = frozenset({"unit", "integration", "e2e"})
_LOCK_TIMEOUT_S = 3 * 24 * 60 * 60  # how long pytest respects another session's lock


def _marker_for(relative: Path) -> str | None:
    for parent, child in pairwise(relative.parts):
        if parent == "tests" and child in _MARKERS:
            return child
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    root = config.rootpath.resolve()
    offenders: list[str] = []
    for item in items:
        path = item.path.resolve()
        marker = _marker_for(path.relative_to(root)) if path.is_relative_to(root) else None
        if marker is None:
            offenders.append(str(path))
        else:
            item.add_marker(getattr(pytest.mark, marker))
    if offenders:
        listing = "\n".join(f"  {path}" for path in sorted(set(offenders)))
        raise pytest.UsageError(
            "tests must live under the rootdir in <pkg>/tests/unit/, <pkg>/tests/integration/ "
            "or <pkg>/tests/e2e/, otherwise they never run under -m unit/integration. "
            f"Offending paths:\n{listing}"
        )


def _make_removable(folder: Path) -> None:
    """Give the owner full access to every folder under `folder`, top down, so that one a test
    made read-only or unreadable (`chmod 000`) can still be listed and emptied. Best
    effort: a folder that cannot be changed or listed (it vanished, or is not ours) is left, and
    the rest carry on."""
    with contextlib.suppress(OSError):
        os.chmod(folder, stat.S_IRWXU)
    try:
        with os.scandir(folder) as entries:
            children = [
                Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False)
            ]
    except OSError:
        return
    for child in children:
        _make_removable(child)


def _in_use(folder: Path) -> bool:
    """Whether another session holds `folder`: pytest marks one with a `.lock` file and leaves a
    folder alone for three days after the lock was made, so such a folder is not deleted either."""
    try:
        return time.time() - (folder / ".lock").stat().st_mtime < _LOCK_TIMEOUT_S
    except OSError:
        return False


@pytest.fixture(scope="session", autouse=True)
def _repair_temporary_folders_earlier_sessions_left(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """pytest deletes the older `pytest-N` and `garbage-*` folders when a session ends. One that
    holds a folder nobody may list (a session killed in the middle of a test that makes one) makes
    its `rm_rf` warn, and under `filterwarnings = ["error"]` that warning escapes pytest's
    clean-up half way through its `os.scandir` scan: the unclosed iterator then fails a run whose
    tests all passed. So make the ones pytest may delete removable first, and leave a session
    that is still running (the unit and integration gates run side by side) alone."""
    basetemp = tmp_path_factory.getbasetemp()
    for sibling in basetemp.parent.iterdir():
        if sibling == basetemp or sibling.is_symlink() or not sibling.is_dir():
            continue
        if not _in_use(sibling):
            _make_removable(sibling)
