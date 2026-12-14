"""`mage mcp`: what it hands the bridge, with the bridge itself and the process it starts stood
in for (the bridge would serve stdio, and the start would launch an engine)."""

import os
import socket
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from mage_engine.cli import app
from mage_engine.runtime.discovery import Discovery, write_discovery
from mage_engine.runtime.paths import EnginePaths
from mage_infra.mcp import bridge
from mage_infra.mcp.names import MODEL_TOOL_NAMES
from typer.testing import CliRunner

runner = CliRunner()


@dataclass
class Bridge:
    """What `mage mcp` did with the bridge's two entry points."""

    served: dict[str, Any] | None = None
    main_calls: int = 0
    started: list[tuple[str, ...]] = field(default_factory=list[tuple[str, ...]])


@pytest.fixture
def the_bridge(monkeypatch: pytest.MonkeyPatch) -> Bridge:
    seen = Bridge()

    async def serve(locate: Callable[[], object], **kwargs: Any) -> None:
        seen.served = {"locate": locate, **kwargs}

    def main() -> None:
        seen.main_calls += 1

    class Popen:
        def __init__(self, command: tuple[str, ...], **_: object) -> None:
            seen.started.append(tuple(command))

        def poll(self) -> None:
            return None

    for name in ("MAGE_WORK_TOKEN", "MAGE_DATA_DIR", "MAGE_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(bridge, "serve", serve)
    monkeypatch.setattr(bridge, "main", main)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    return seen


def _served(seen: Bridge) -> dict[str, Any]:
    assert seen.served is not None, "the bridge did not serve the user's agent"
    return seen.served


def test_the_users_agent_is_given_the_model_tools_as_its_listing(
    the_bridge: Bridge, tmp_path: Path
) -> None:
    result = runner.invoke(app, ["mcp", "--data-dir", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert tuple(tool.name for tool in _served(the_bridge)["listing"]) == MODEL_TOOL_NAMES


def test_the_users_agent_is_told_the_server_is_mage(the_bridge: Bridge, tmp_path: Path) -> None:
    runner.invoke(app, ["mcp", "--data-dir", str(tmp_path)])

    assert _served(the_bridge)["name"] == "mage"


def test_a_failed_start_answer_names_the_engines_log_file(
    the_bridge: Bridge, tmp_path: Path
) -> None:
    runner.invoke(app, ["mcp", "--data-dir", str(tmp_path)])

    assert str(tmp_path / "logs" / "engine.log") in _served(the_bridge)["absent"]


def test_the_engine_it_starts_gets_a_data_folder_only_when_the_user_named_one(
    the_bridge: Bridge, tmp_path: Path
) -> None:
    runner.invoke(app, ["mcp", "--profile", "dev"])
    unnamed = _served(the_bridge)
    unnamed["starting"].start()
    runner.invoke(app, ["mcp", "--profile", "dev", "--data-dir", str(tmp_path)])
    named = _served(the_bridge)
    named["starting"].start()

    unnamed_start, named_start = the_bridge.started
    assert "--data-dir" not in unnamed_start
    assert "--profile" in unnamed_start
    assert "--data-dir" not in unnamed["absent"]
    assert named_start[-2:] == ("--data-dir", str(tmp_path))
    assert f"--data-dir {tmp_path}" in named["absent"]


def test_a_work_token_serves_the_session_and_never_the_users_agent(
    the_bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAGE_WORK_TOKEN", "a-token")

    runner.invoke(app, ["mcp"])

    assert the_bridge.main_calls == 1
    assert the_bridge.served is None


def test_an_empty_work_token_counts_as_unset(
    the_bridge: Bridge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MAGE_WORK_TOKEN", "")

    runner.invoke(app, ["mcp", "--data-dir", str(tmp_path)])

    assert the_bridge.main_calls == 0
    assert the_bridge.served is not None


def _discovery(pid: int, port: int) -> Discovery:
    return Discovery(
        url=f"http://127.0.0.1:{port}",
        port=port,
        pid=pid,
        token="t" * 43,
        version="0.1.0",
        started_at="2026-10-27T12:00:00Z",
        repo_root=None,
        profile="prod",
    )


def _locate(the_bridge: Bridge, data_dir: Path) -> object:
    runner.invoke(app, ["mcp", "--data-dir", str(data_dir)])
    return _served(the_bridge)["locate"]()


def test_an_engine_whose_process_is_alive_but_does_not_answer_is_slow_not_absent(
    the_bridge: Bridge, tmp_path: Path
) -> None:
    paths = EnginePaths.resolve("prod", None, tmp_path)
    with socket.socket() as listener:  # takes the connection and never answers
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        write_discovery(paths.discovery, _discovery(os.getpid(), listener.getsockname()[1]))

        found = _locate(the_bridge, tmp_path)

    assert isinstance(found, bridge.Slow)


def test_no_discovery_file_is_an_absent_engine(the_bridge: Bridge, tmp_path: Path) -> None:
    assert _locate(the_bridge, tmp_path) is None


def test_a_refused_connection_is_an_absent_engine(the_bridge: Bridge, tmp_path: Path) -> None:
    paths = EnginePaths.resolve("prod", None, tmp_path)
    write_discovery(paths.discovery, _discovery(os.getpid(), 1))

    assert _locate(the_bridge, tmp_path) is None
