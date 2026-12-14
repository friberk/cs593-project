"""Unit tests for `mage_infra.agents.acp_running.start` environment construction."""

from collections.abc import Mapping
from pathlib import Path

import pytest
from mage_infra.agents import acp_running
from mage_infra.agents.acp_process import Deadlines
from mage_infra.agents.profiles import PROFILES, AgentProfile
from mage_infra.agents.sessions import AgentUnavailable


async def test_acp_running_start_strips_parent_mage_vars_and_injects_internal_session_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_env: dict[str, str] = {}

    async def fake_spawn(command: tuple[str, ...], env: Mapping[str, str]) -> object:
        del command
        captured_env.update(env)
        raise OSError("stop after capturing env")

    monkeypatch.setattr(acp_running, "spawn", fake_spawn)

    with pytest.raises(AgentUnavailable):
        await acp_running.start(
            PROFILES["codex"],
            {
                "PATH": "/usr/bin",
                "MAGE_ENGINE_TOKEN": "secret-token",
                "MAGE_DATA_DIR": "/tmp/custom-mage",
                "MAGE_INTERNAL_SESSION": "0",
                "OPENAI_API_KEY": "sk-test",
            },
            dev_home=False,
            deadlines=Deadlines(),
            logged=set(),
            live=set(),
        )

    assert captured_env == {
        "PATH": "/usr/bin",
        "OPENAI_API_KEY": "sk-test",
        "MAGE_INTERNAL_SESSION": "1",
    }


async def test_acp_running_start_preserves_marker_alongside_dev_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_env: dict[str, str] = {}
    fake_home = tmp_path / "dev-home"

    async def fake_spawn(command: tuple[str, ...], env: Mapping[str, str]) -> object:
        del command
        captured_env.update(env)
        raise OSError("stop after capturing env")

    def fake_fresh_home(_profile: AgentProfile) -> tuple[str, Path]:
        return ("CODEX_HOME", fake_home)

    monkeypatch.setattr(acp_running, "spawn", fake_spawn)
    monkeypatch.setattr(acp_running, "fresh_home", fake_fresh_home)

    with pytest.raises(AgentUnavailable):
        await acp_running.start(
            PROFILES["codex"],
            {"PATH": "/usr/bin", "MAGE_PORT": "4100"},
            dev_home=True,
            deadlines=Deadlines(),
            logged=set(),
            live=set(),
        )

    assert captured_env == {
        "PATH": "/usr/bin",
        "CODEX_HOME": str(fake_home),
        "MAGE_INTERNAL_SESSION": "1",
    }
