"""The composition root's choices that need no engine: the agent's sessions and the runner over
them, and the TLA+ checker."""

import stat
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import pytest
from mage_core.errors import ToolFailed
from mage_core.specs import SpecConfig, SpecLogContext
from mage_core.sysml import SysmlDocument
from mage_core.testing.agents import a_request, checks_of_answer
from mage_engine import services
from mage_engine.runtime.paths import EnginePaths
from mage_engine.settings import EngineSettings
from mage_infra.agents.acp import AcpSessions
from mage_infra.agents.piece import RunnerSettings
from mage_infra.agents.profiles import AgentProfile, profile_for
from mage_infra.agents.runner import SessionRunner
from mage_infra.agents.sessions import ToolServer, Wanted
from mage_infra.agents.work import WorkRegistry
from mage_infra.mcp.bridge import TOKEN_VARIABLE, URL_VARIABLE
from mage_infra.mcp.names import SERVER_NAME
from mage_infra.testing.agent_script import Script, end
from mage_infra.testing.sessions import ScriptedSessions
from mage_modeling.specs.checked import FAST, FULL, CheckDeadlines
from pydantic import BaseModel


def test_the_runners_settings_are_the_engines_with_the_agents_wait_and_reviewer_mode() -> None:
    """What a piece of work runs with: the engine's settings, and from the agent's record how long
    a tool call may wait and the mode in which its reviewer cannot write."""
    settings = EngineSettings(
        agent_model="writer-model",
        agent_effort="high",
        review_model="review-model",
        review_effort="low",
        review="behavior-specification",
        agent_sessions=2,
        work_limit_s=60,
        spec_work_limit_s=120,
        rate_limit_patience_s=5,
        acp_additional_dirs="packaged",
        stage_effort={"specification": "high", "behavior": "medium"},
    )
    profile = AgentProfile(
        name="an-agent", command=("an-agent",), tool_wait_s=30.0, review_mode="read-only"
    )

    assert "second_look" not in RunnerSettings.__dataclass_fields__
    assert services.runner_settings(settings, profile) == RunnerSettings(
        writer=Wanted("writer-model", "high"),
        reviewer=Wanted("review-model", "low", "read-only"),
        sessions_at_once=2,
        tool_wait_s=30.0,
        work_limit_s=60,
        spec_work_limit_s=120,
        rate_limit_patience_s=5,
        review="behavior-specification",
        acp_additional_dirs="packaged",
        stage_effort={"specification": "high", "behavior": "medium"},
    )
    default_runner = services.runner_settings(EngineSettings(), profile)
    assert default_runner.review == "behavior-specification"
    assert default_runner.acp_additional_dirs == "off"
    assert default_runner.stage_effort == {}


def test_services_uses_canonical_skill_names_and_drops_legacy_specular() -> None:
    from mage_infra.skills import canonical_skill_names

    assert not hasattr(services, "specular_skills")
    assert getattr(services, "canonical_skill_names", None) is canonical_skill_names


def test_a_session_is_given_the_bridge_to_the_engines_mcp_route_with_its_own_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "/a/bin")
    url = "http://127.0.0.1:9/mcp"
    work = services.WorkAccess(WorkRegistry(), url, ("python", "-m", "the.bridge"))

    tools = services.work_tools(work)

    assert tools("a-token") == ToolServer(
        SERVER_NAME,
        ("python", "-m", "the.bridge"),
        {"PATH": "/a/bin", URL_VARIABLE: url, TOKEN_VARIABLE: "a-token"},
    )


class _Asked:
    """Sessions of `profile`'s agent that keep what `ready` was asked for, and open none."""

    def __init__(self, profile: AgentProfile) -> None:
        self.profile = profile
        self.wanted: list[tuple[Wanted, ...]] = []

    async def ready(self, wanted: Sequence[Wanted]) -> None:
        self.wanted.append(tuple(wanted))

    async def open(self, **_given: Any) -> Any:
        raise AssertionError("no session is opened")

    async def close(self) -> None:
        pass


async def test_the_engine_runs_the_work_in_a_session_runner_ready_for_its_writer_and_reviewer() -> (
    None
):
    settings = EngineSettings(agent_model="writer-model", review_model="review-model")
    profile = AgentProfile(name="an-agent", command=("an-agent",), review_mode="read-only")
    sessions = _Asked(profile)
    work = services.WorkAccess(WorkRegistry(), "http://127.0.0.1:9/mcp", ("bridge",))

    runner = services.agent_runner(settings, sessions, work)
    await runner.ready()

    assert isinstance(runner, SessionRunner)
    assert sessions.wanted == [(Wanted("writer-model"), Wanted("review-model", mode="read-only"))]


class _ScriptedOf(ScriptedSessions):
    """Scripted sessions that stand for `profile`'s agent."""

    def __init__(self, profile: AgentProfile, script: Script, registry: WorkRegistry) -> None:
        super().__init__(script, registry)
        self.profile = profile


async def test_the_runner_names_tools_and_asks_for_a_reviewer_as_the_given_sessions_agent_does(
    tmp_path: Path,
) -> None:
    """The runner is built from the record of the agent whose sessions it is given, not from the
    agent the settings name."""
    other = AgentProfile(
        name="other", command=("other",), tool_name="other__{server}__{tool}", review_mode="plan"
    )
    settings = EngineSettings(agent="codex", review_model="review-model")
    work = services.WorkAccess(WorkRegistry(), "http://127.0.0.1:9/mcp", ("bridge",))
    asked = _Asked(other)
    scripted = _ScriptedOf(other, {"piece": [[end()], [end()]]}, work.registry)
    request = replace(a_request(tmp_path, message_id="piece"), result_type=_Answer)

    await services.agent_runner(settings, asked, work).ready()
    await services.agent_runner(
        settings.model_copy(update={"review": "off"}), scripted, work
    ).run_turn(request, exact_checks=checks_of_answer)

    assert asked.wanted[0][1].mode == "plan"
    assert f"`other__{SERVER_NAME}__submit`" in scripted.opened[0].prompts[0]


class _Answer(BaseModel):
    answer: str


def test_the_engines_own_agent_is_the_settings_one_and_building_it_starts_nothing(
    tmp_path: Path,
) -> None:
    """The agent's process starts when a derivation first needs it: a command that is not there
    fails nothing here."""
    settings = EngineSettings(agent="codex", agent_command=str(tmp_path / "no-agent"))

    sessions = services.agent_sessions_for(settings)

    assert isinstance(sessions, AcpSessions)
    assert sessions.profile == profile_for("codex", str(tmp_path / "no-agent"))


def test_the_engines_own_composition_has_no_way_to_the_dev_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the dev script's `--dev-home` asks for a settings folder of MAGE's own: the sessions
    the engine builds for itself (`open_services` given none) are on the agent's own home, no
    setting names a home, and no command of the engine's CLI takes one."""
    from mage_engine.cli import app
    from typer.testing import CliRunner

    built: list[dict[str, Any]] = []

    class Spied(AcpSessions):
        def __init__(self, profile: AgentProfile, **given: Any) -> None:
            built.append(given)
            super().__init__(profile, **given)

    monkeypatch.setattr(services, "AcpSessions", Spied)

    services.agent_sessions_for(EngineSettings())

    assert built
    assert all(not given.get("dev_home", False) for given in built)
    assert [name for name in EngineSettings.model_fields if "home" in name] == []
    runner = CliRunner()
    for command in ("daemon", "ui", "status", "mcp", "setup"):
        helped = runner.invoke(app, [command, "--help"]).output
        assert "home" not in helped.lower(), command


def _paths(tmp_path: Path) -> EnginePaths:
    return EnginePaths.resolve("prod", None, tmp_path / "data")


def _what_java_was_given(started: Path) -> tuple[Path, str]:
    """The folder the check ran in (the parent of its own folder) and Java's arguments."""
    folder, _, options = started.read_text(encoding="utf-8").partition(" ")
    return Path(folder).resolve().parent, options


async def test_the_engine_holds_a_checker_that_fails_a_derivation_where_java_is_missing(
    tmp_path: Path,
) -> None:
    """Building it needs neither Java nor the jar (the engine starts without them); a check
    without them fails with the way to get them."""
    settings = EngineSettings(java=tmp_path / "no-java", tla_jar=tmp_path / "no.jar")

    checker = services.spec_checker(settings, _paths(tmp_path))

    with pytest.raises(ToolFailed) as failed:
        await checker.check([SysmlDocument("A.tla", "")], "A", SpecConfig("A", ""), deadline_s=1)
    assert failed.value.tool == "TLA+ tools"
    assert "MAGE_JAVA" in failed.value.cause
    assert "MAGE_TLA_JAR" in failed.value.cause


async def test_the_engines_checks_run_in_the_tlc_folder_of_its_data_folder_with_its_heap(
    tmp_path: Path,
) -> None:
    java = tmp_path / "java"
    started = tmp_path / "started.txt"
    java.write_text(
        f'#!/bin/sh\nif [ "$1" != "-version" ]; then echo "$PWD $@" >> {started}; fi\n',
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    jar = tmp_path / "tla2tools.jar"
    jar.write_bytes(b"")
    settings = EngineSettings(java=java, tla_jar=jar, tla_heap_mb=1024)
    paths = _paths(tmp_path)

    checker = services.spec_checker(settings, paths)
    await checker.check([SysmlDocument("A.tla", "")], "A", SpecConfig("A", ""), deadline_s=30)

    folder, options = _what_java_was_given(started)
    assert folder == (paths.data_dir / "tlc").resolve()
    assert options.startswith("-Xmx1024m ")


async def test_the_engines_spec_checker_writes_run_scoped_tlc_logs_without_leaking_run_dir(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    java = bin_dir / "java"
    java.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-version" ]; then echo "openjdk version 21" >&2; exit 0; fi\n'
        'echo "RAW_ENGINE_STDOUT: $*"\n'
        'echo "RAW_ENGINE_STDERR: $*" >&2\n'
        'echo "@!@!@STARTMSG 2193:0 @!@!@"\n'
        'echo "Model checking completed. No error has been found."\n'
        'echo "@!@!@ENDMSG 2193 @!@!@"\n',
        encoding="utf-8",
    )
    java.chmod(java.stat().st_mode | stat.S_IXUSR)
    jar = tmp_path / "tla2tools.jar"
    jar.write_bytes(b"")
    settings = EngineSettings(java=java, tla_jar=jar)
    paths = _paths(tmp_path)
    run_dir = paths.work / "repo_1" / "run_1"

    checker = services.spec_checker(settings, paths)
    run = await checker.check(
        [SysmlDocument("A.tla", "")],
        "A",
        SpecConfig("A_cfg", ""),
        deadline_s=30,
        log_context=SpecLogContext(
            run_id="run_1",
            piece_slug="Bookshop/Billing",
            run_dir=run_dir,
        ),
    )

    assert run.outcome == "holds"
    assert str(run_dir) not in run.message
    assert "/tlc/" not in run.message
    logs = list((run_dir / "tlc" / "Bookshop__Billing").glob("A_cfg__*.log"))
    assert len(logs) == 1
    body = logs[0].read_text(encoding="utf-8")
    assert "RAW_ENGINE_STDOUT:" in body
    assert "RAW_ENGINE_STDERR:" in body


@pytest.mark.parametrize(("profile", "deadlines"), [("full", FULL), ("fast", FAST)])
def test_the_derivation_checks_specifications_with_the_profile_of_the_settings(
    profile: Literal["full", "fast"], deadlines: CheckDeadlines
) -> None:
    assert services.spec_deadlines(EngineSettings(spec_checks=profile)) == deadlines


async def test_open_services_wires_shared_located_spec_checker_onto_app_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mage_core.recorder import RunRecorder
    from mage_core.testing.jobs import FakeJobRunner
    from mage_core.testing.sysml import FakeSysmlTool
    from mage_core.usecases.runs import ReconcileReport
    from mage_infra.specs import LocatedSpecChecker
    from mage_modeling.derivation.run import DerivePorts, derive_flows

    captured_derivation: list[DerivePorts] = []

    class _FakeDb:
        reader = object()

        async def dispose(self) -> None:
            pass

    class _FakeOpenSysml(FakeSysmlTool):
        @classmethod
        async def start(cls) -> _FakeOpenSysml:
            return cls()

        async def close(self) -> None:
            pass

    class _FakeDbosJobRunner(FakeJobRunner):
        def __init__(self, *, recorder: RunRecorder, **_kwargs: Any) -> None:
            super().__init__(recorder)

        async def cancel_not_resumable(self) -> int:
            return 0

    def spy_derive_flows(ports: DerivePorts, *args: Any, **kwargs: Any) -> Any:
        captured_derivation.append(ports)
        return derive_flows(ports, *args, **kwargs)

    def fake_open_sqlite(_path: Path) -> _FakeDb:
        return _FakeDb()

    def fake_sessions_for(_settings: EngineSettings) -> _ScriptedOf:
        return _ScriptedOf(profile_for("codex"), {}, work.registry)

    async def noop_reconcile(_ports: Any) -> ReconcileReport:
        return ReconcileReport(left=0, finalised=0, interrupted=0)

    async def noop_follow(_ports: Any) -> None:
        pass

    async def noop_start_repos(_ports: Any, _graph_file: Any) -> None:
        pass

    monkeypatch.setattr(services, "open_sqlite", fake_open_sqlite)
    monkeypatch.setattr(services, "agent_sessions_for", fake_sessions_for)
    monkeypatch.setattr(services, "OpenSysmlTool", _FakeOpenSysml)
    monkeypatch.setattr(services, "DbosJobRunner", _FakeDbosJobRunner)
    monkeypatch.setattr(services, "derive_flows", spy_derive_flows)
    monkeypatch.setattr(services, "reconcile_runs", noop_reconcile)
    monkeypatch.setattr(services, "follow_derive_endings", noop_follow)
    monkeypatch.setattr(services, "start_repositories", noop_start_repos)

    work = services.WorkAccess(WorkRegistry(), "http://127.0.0.1:9/mcp", ("bridge",))
    async with services.open_services(
        EngineSettings(),
        _paths(tmp_path),
        application_version="0.1.0+wf24",
        work=work,
    ) as opened:
        assert len(captured_derivation) == 1
        assert isinstance(opened.ports.specs, LocatedSpecChecker)
        assert opened.ports.specs is captured_derivation[0].specs
        assert opened.ports.drafts is opened.ports.models
        assert isinstance(opened.ports.drift_check, services.ConformanceDriftCheck)


async def test_conformance_drift_check_detects_clean_drifted_part_and_unassigned_fallback() -> None:
    import hashlib

    from mage_core.testing.app import REPOSITORY, fake_app
    from mage_core.testing.sysml import DOCUMENTS
    from mage_core.usecases.ports import DriftSummary

    async with fake_app() as world:
        repository = await world.index()
        charge_path = "services/payments/charge.py"
        charge_bytes = b"def charge():\n    return 1\n"
        world.disk.write(f"{REPOSITORY}/{charge_path}", charge_bytes)
        await world.pass_quiet_period()
        index = await world.ports.indexes.get(repository.id)
        assert index is not None

        runfiles = world.stores.runfiles
        runfiles.kept = frozenset({charge_path})
        runfiles.code = frozenset({charge_path})
        runfiles.digests = {charge_path: hashlib.sha256(charge_bytes).hexdigest()}
        runfiles.version_label = index.version_label
        await world.ports.runfiles.freeze(repository.id, "run_c")

        await world.ports.models.begin_run(repository.id, "run_c", seed=DOCUMENTS)
        baseline = await world.ports.models.publish(
            repository.id,
            "run_c",
            "system",
            code_version=index.version_label,
        )

        drift = services.ConformanceDriftCheck(world.ports)
        assert await drift.check_drift(repository.id, baseline) == DriftSummary(
            drifted_parts=(), requires_full=False
        )

        # Delete Payments' realized file -> drifted_parts includes Payments::Payments
        world.disk.remove(f"{REPOSITORY}/{charge_path}")
        await world.pass_quiet_period()
        updated = await world.ports.indexes.get(repository.id)
        assert updated is not None
        runfiles.kept = frozenset()
        runfiles.code = frozenset()
        runfiles.digests = {}
        runfiles.version_label = updated.version_label

        summary_drifted = await drift.check_drift(repository.id, baseline)
        assert "Payments::Payments" in summary_drifted.drifted_parts

        # Restore realized file AND add an unassigned new module -> requires_full=True
        world.disk.write(f"{REPOSITORY}/{charge_path}", charge_bytes)
        unassigned_path = "services/new_feature/worker.py"
        unassigned_bytes = b"def run():\n    return 2\n"
        world.disk.write(f"{REPOSITORY}/{unassigned_path}", unassigned_bytes)
        await world.pass_quiet_period()
        updated2 = await world.ports.indexes.get(repository.id)
        assert updated2 is not None
        runfiles.kept = frozenset({charge_path, unassigned_path})
        runfiles.code = frozenset({charge_path, unassigned_path})
        runfiles.digests = {
            charge_path: hashlib.sha256(charge_bytes).hexdigest(),
            unassigned_path: hashlib.sha256(unassigned_bytes).hexdigest(),
        }
        runfiles.version_label = updated2.version_label

        summary_unassigned = await drift.check_drift(repository.id, baseline)
        assert summary_unassigned.requires_full is True
