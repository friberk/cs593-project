"""The environment an index worker starts with: fixed, small, and never the engine's own."""

from pathlib import Path

import pytest
from mage_infra.index.subprocess import worker_environment


def test_the_worker_gets_exactly_the_fixed_environment(tmp_path: Path) -> None:
    base = {
        "PATH": "/bin",
        "HOME": "/home/u",
        "OPENAI_API_KEY": "sk-x",
        "MAGE_ENGINE_TOKEN": "t",
    }

    assert worker_environment(tmp_path, base) == {
        "PATH": "/bin",
        "HOME": "/home/u",
        "GRAPHIFY_BACKEND": "none",
        "GRAPHIFY_QUERY_LOG_DISABLE": "1",
        "GRAPHIFY_OUT": str(tmp_path),
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.fsmonitor",
        "GIT_CONFIG_VALUE_0": "false",
    }


def test_a_path_or_home_the_engine_lacks_is_left_out(tmp_path: Path) -> None:
    environment = worker_environment(tmp_path, {"LANG": "C"})

    assert "PATH" not in environment
    assert "HOME" not in environment
    assert "LANG" not in environment


def test_a_relative_output_folder_is_made_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # graphify reads a relative GRAPHIFY_OUT against the folder it indexes, and would write there
    monkeypatch.chdir(tmp_path)

    environment = worker_environment(Path("out"), {})

    assert environment["GRAPHIFY_OUT"] == str(tmp_path / "out")
