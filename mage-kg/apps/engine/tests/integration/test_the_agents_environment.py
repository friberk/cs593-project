"""The coding agent's process as the engine composes it (`agent_sessions_for`), with the scripted
ACP agent as the settings' agent: it is started without the engine's own variables."""

import shlex
from pathlib import Path

import pytest
from mage_engine import services
from mage_engine.settings import EngineSettings
from mage_infra.agents.sessions import Wanted
from mage_infra.testing.acp_harness import (
    calls_of,
    end_all,
    left_after,
    pids_of,
    the_profile,
    within,
)


async def test_the_engines_agent_is_started_without_the_engines_own_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under `--reload` the engine's environment holds its token, its port and its data folder
    (`runtime/engine.py`): none reaches the agent; the agent's own variables do."""
    monkeypatch.setenv("MAGE_ENGINE_TOKEN", "the-engines-token")
    monkeypatch.setenv("MAGE_PORT", "4100")
    monkeypatch.setenv("MAGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("THE_AGENTS_OWN", "its-own")
    command = shlex.join(the_profile(tmp_path, {}).command)
    sessions = services.agent_sessions_for(EngineSettings(agent="scripted", agent_command=command))

    try:
        await within(sessions.ready([Wanted()]))
    finally:
        try:
            await within(sessions.close())
        finally:
            end_all(await left_after(pids_of(tmp_path)))

    (seen,) = [c["variables"] for c in calls_of(tmp_path, "initialize")]
    assert [name for name in seen if name.startswith("MAGE_")] == ["MAGE_INTERNAL_SESSION"]
    assert "THE_AGENTS_OWN" in seen
