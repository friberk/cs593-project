import json
import subprocess
import sys
import webbrowser
from pathlib import Path

import mage_engine
import pytest
from mage_engine.cli import app
from mage_engine.runtime.discovery import Discovery, write_discovery
from mage_engine.settings import EngineSettings
from mage_infra.skills import canonical_skill_names
from typer.testing import CliRunner

runner = CliRunner(env={"COLUMNS": "200"})  # one line per error: Rich wraps at the width


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "Application Support %x"
    folder.mkdir()
    return folder


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """webbrowser.open is the boundary to the user's browser: record instead of opening."""
    urls: list[str] = []

    def record(url: str, new: int = 0, autoraise: bool = True) -> bool:
        urls.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", record)
    return urls


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def test_ui_opens_the_running_engine_and_prints_no_token(
    data_dir: Path, fake_engine: Discovery, opened: list[str]
) -> None:
    write_discovery(data_dir / "engine.json", fake_engine)

    result = runner.invoke(app, ["ui", "--data-dir", str(data_dir)])

    assert result.exit_code == 0, result.output
    assert opened == [f"{fake_engine.url}/?token={fake_engine.token}"]
    assert f"Opened MAGE at {fake_engine.url}" in result.output
    assert fake_engine.token not in result.output


def test_status_json_reports_running_without_the_token(
    data_dir: Path, fake_engine: Discovery
) -> None:
    write_discovery(data_dir / "engine.json", fake_engine)

    result = runner.invoke(app, ["status", "--data-dir", str(data_dir), "--json"])

    assert result.exit_code == 0, result.output
    assert fake_engine.token not in result.output
    assert json.loads(result.output) == {
        "running": True,
        "url": fake_engine.url,
        "pid": fake_engine.pid,
        "profile": "prod",
        "version": fake_engine.version,
        "data_dir": str(data_dir),
        "discovery_file": str(data_dir / "engine.json"),
    }


def test_status_exits_1_when_not_running(data_dir: Path) -> None:
    result = runner.invoke(app, ["status", "--data-dir", str(data_dir), "--json"])

    assert result.exit_code == 1
    assert json.loads(result.output) == {
        "running": False,
        "url": None,
        "pid": None,
        "profile": "prod",
        "version": mage_engine.__version__,
        "data_dir": str(data_dir),
        "discovery_file": str(data_dir / "engine.json"),
    }


def test_status_treats_a_stale_discovery_as_not_running(
    data_dir: Path, fake_engine: Discovery
) -> None:
    write_discovery(data_dir / "engine.json", fake_engine.model_copy(update={"pid": _dead_pid()}))

    result = runner.invoke(app, ["status", "--data-dir", str(data_dir), "--json"])

    assert result.exit_code == 1
    assert json.loads(result.output)["running"] is False


def test_status_plain_form_states_the_same_facts(data_dir: Path, fake_engine: Discovery) -> None:
    write_discovery(data_dir / "engine.json", fake_engine)

    result = runner.invoke(app, ["status", "--data-dir", str(data_dir)])

    assert result.exit_code == 0
    assert result.output.splitlines() == [
        f"MAGE engine running at {fake_engine.url} (pid {fake_engine.pid})",
        "profile: prod",
        f"version: {fake_engine.version}",
        f"data dir: {data_dir}",
        f"discovery file: {data_dir / 'engine.json'}",
    ]
    assert fake_engine.token not in result.output


def test_status_plain_form_when_not_running(data_dir: Path) -> None:
    result = runner.invoke(app, ["status", "--data-dir", str(data_dir)])

    assert result.exit_code == 1
    assert result.output.splitlines()[0] == "MAGE engine not running"


def test_reload_with_parent_watchdog_is_a_usage_error(data_dir: Path) -> None:
    result = runner.invoke(
        app, ["daemon", "--data-dir", str(data_dir), "--reload", "--parent-watchdog"]
    )

    assert result.exit_code == 2
    assert "--reload and --parent-watchdog cannot be combined" in result.output
    assert list(data_dir.iterdir()) == []  # nothing started


def test_ui_says_how_to_continue_when_no_browser_opens(
    data_dir: Path, fake_engine: Discovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(url: str, new: int = 0, autoraise: bool = True) -> bool:
        return False

    monkeypatch.setattr(webbrowser, "open", fail)
    write_discovery(data_dir / "engine.json", fake_engine)

    result = runner.invoke(app, ["ui", "--data-dir", str(data_dir)])

    assert result.exit_code == 1
    assert "Opened MAGE" not in result.output
    assert f"Could not open a browser for MAGE at {fake_engine.url}" in result.output
    assert fake_engine.token not in result.output


@pytest.mark.parametrize("port", ["-1", "65536"])
def test_daemon_rejects_a_port_out_of_range(data_dir: Path, port: str) -> None:
    result = runner.invoke(app, ["daemon", "--data-dir", str(data_dir), "--port", port])

    assert result.exit_code == 2
    assert list(data_dir.iterdir()) == []


def test_an_empty_engine_token_is_a_clear_usage_error(data_dir: Path) -> None:
    result = runner.invoke(
        app, ["status", "--data-dir", str(data_dir)], env={"MAGE_ENGINE_TOKEN": ""}
    )

    assert result.exit_code == 2
    assert "MAGE_ENGINE_TOKEN: must not be empty" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    ("env", "said"),
    [
        ({"MAGE_AGENT": "claude"}, "MAGE_AGENT: no agent MAGE knows is named 'claude'"),
        ({"MAGE_AGENT_COMMAND": ""}, "MAGE_AGENT_COMMAND: must name a command"),
        ({"MAGE_AGENT_COMMAND": "  "}, "MAGE_AGENT_COMMAND: must name a command"),
        ({"MAGE_AGENT_COMMAND": 'codex-acp "open'}, "MAGE_AGENT_COMMAND: cannot be split"),
    ],
    ids=["unknown agent", "empty command", "blank command", "unbalanced quote"],
)
def test_the_daemon_refuses_a_wrong_agent_setting_as_a_usage_error_before_it_starts(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], said: str
) -> None:
    """A wrong agent setting is caught with the other settings, at start, not when the engine's
    services are opened (a failed lifespan) or when a derivation first starts the agent."""
    started: list[EngineSettings] = []

    def run_engine(settings: EngineSettings, **_given: object) -> int:  # never an engine here
        started.append(settings)
        return 0

    monkeypatch.setattr("mage_engine.cli.run_engine", run_engine)

    result = runner.invoke(app, ["daemon", "--data-dir", str(data_dir)], env=env)

    assert result.exit_code == 2
    assert f"MAGE: invalid setting {said}" in result.output
    assert "Traceback" not in result.output
    assert started == []


def test_an_unknown_agent_is_refused_with_the_names_of_the_known_ones(data_dir: Path) -> None:
    result = runner.invoke(
        app, ["status", "--data-dir", str(data_dir)], env={"MAGE_AGENT": "claude"}
    )

    assert result.exit_code == 2
    assert "the known agents are codex" in result.output


def test_tracebacks_never_show_local_variables() -> None:
    # A local may hold the token, and Typer's pretty tracebacks would print it.
    assert app.pretty_exceptions_show_locals is False


def test_setup_with_no_agent_on_the_path_reports_each_as_not_installed_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", "")

    result = runner.invoke(app, ["setup"])

    assert result.exit_code == 0, result.output
    assert "codex: not installed, skipped." in result.output
    assert list(home.iterdir()) == []


def _fake_codex(folder: Path) -> None:
    """A `codex` that lists no servers and accepts an add, as a script on a PATH of the test's."""
    folder.mkdir()
    codex = folder / "codex"
    codex.write_text("#!/bin/sh\n[ \"$2\" = list ] && echo '[]'\nexit 0\n")
    codex.chmod(0o755)


def test_setup_with_an_unwritable_home_reports_the_failure_and_exits_1_with_no_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".agents").write_text("a file where a folder should be")
    _fake_codex(tmp_path / "bin")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    result = runner.invoke(app, ["setup"])

    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit)
    assert "skill mage: failed:" in result.output
    assert "mage mcp: registered" in result.output


def test_setup_says_what_it_wrote_and_how_to_undo_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _fake_codex(tmp_path / "bin")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    result = runner.invoke(app, ["setup"])

    skills = home / ".agents/skills"
    assert result.exit_code == 0, result.output
    for skill in canonical_skill_names():
        assert f"skill {skill}: installed at {skills / skill}" in result.output
    assert "to undo: codex mcp remove mage" in result.output
    expected = " and ".join(str(skills / skill) for skill in canonical_skill_names())
    assert f"to undo: delete {expected}" in result.output


def test_setup_forwards_project_option_and_defaults_to_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mage_engine.setup import Report

    calls: list[Path | None] = []

    def fake_setup(
        agents: object,
        *,
        run: object,
        home: Path,
        path: str | None = None,
        project: Path | None = None,
    ) -> Report:
        del agents, run, home, path
        calls.append(project)
        return Report(())

    monkeypatch.setattr("mage_engine.setup.setup", fake_setup)
    project = tmp_path / "repo"

    default_result = runner.invoke(app, ["setup"])
    project_result = runner.invoke(app, ["setup", "--project", str(project)])

    assert default_result.exit_code == 0, default_result.output
    assert project_result.exit_code == 0, project_result.output
    assert calls == [None, project]


def test_setup_with_project_installs_skills_into_project_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "repo"
    project.mkdir()
    _fake_codex(tmp_path / "bin")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    result = runner.invoke(app, ["setup", "--project", str(project)])

    assert result.exit_code == 0, result.output
    assert list(home.iterdir()) == []
    for skill in canonical_skill_names():
        assert (project / ".agents/skills" / skill / "SKILL.md").is_file()


def test_setup_with_an_agent_that_cannot_start_says_so_and_exits_1_with_no_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    codex = bin_folder / "codex"
    codex.write_text("#!/no/such/interpreter\n")  # found on the PATH, but it cannot start
    codex.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(bin_folder))

    result = runner.invoke(app, ["setup"])

    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit)
    assert "mage mcp: failed: could not start codex" in result.output
