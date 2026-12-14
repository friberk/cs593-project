from pathlib import Path

import pytest
from mage_engine.runtime.lock import AlreadyRunningError, EngineLock


def test_second_lock_on_the_same_file_raises_already_running(tmp_path: Path) -> None:
    path = tmp_path / "engine.lock"

    with EngineLock(path), pytest.raises(AlreadyRunningError), EngineLock(path):
        pass


def test_lock_is_released_on_exit(tmp_path: Path) -> None:
    path = tmp_path / "engine.lock"
    with EngineLock(path):
        pass

    with EngineLock(path):
        pass


def test_lock_in_a_folder_with_a_space_and_percent(tmp_path: Path) -> None:
    folder = tmp_path / "Application Support %x"
    folder.mkdir()

    with EngineLock(folder / "engine.lock"):
        assert (folder / "engine.lock").exists()
