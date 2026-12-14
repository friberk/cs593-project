"""`SessionRunner` on the real ACP adapter: B7's contracts of pieces of work and of their endings
run on `AcpSessions`, and so does a piece of work cut off and entered again, with the scripted
ACP agent as a process playing `CONTRACT`, MAGE's MCP server and its bridge as each session's
tools, and `permissions.permit` as the permits; then a
piece of work reviewed by a second session and revised, and a specification given its second
look, so that both sessions and the later prompts go through the adapter. The runner's time is
real here, so its settings are small: a piece of work has `LIMIT_S`."""

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from mage_core.agents import AgentRunner, TurnRequest
from mage_core.json import JsonValue
from mage_core.runs import RunError, RunFailure
from mage_core.testing.agents import (
    CHECKED_FILE,
    STRAY_FILE,
    PiecesOfWorkContract,
    RequestFor,
    WorkEndingsContract,
    a_request,
    checks_of_answer,
)
from mage_infra import code_graph
from mage_infra.agents import record as records
from mage_infra.agents.acp import AcpSessions
from mage_infra.agents.acp_process import Deadlines
from mage_infra.agents.permissions import permit
from mage_infra.agents.piece import Piece, RunnerSettings
from mage_infra.agents.runner import SessionRunner, Step, steps_for
from mage_infra.agents.sessions import Asked, ToolServer, Wanted
from mage_infra.agents.work import WorkRegistry
from mage_infra.testing.acp_harness import calls_of, served, sessions_of, the_profile, tools_for
from mage_infra.testing.agent_script import Script, end, submit, tool, write
from mage_infra.testing.sessions import CONTRACT
from pydantic import BaseModel

LIMIT_S = 3.0  # a piece of work's limit: what the case that hangs waits
SETTINGS = RunnerSettings(
    tool_wait_s=1.0,
    work_limit_s=LIMIT_S,
    spec_work_limit_s=LIMIT_S,
    settle_s=0.5,
    rate_limit_patience_s=0.5,  # one wait, then the next rate limit is past it
)
DEADLINES = Deadlines(start_s=15.0, answer_s=10.0, cancel_s=3.0)
RATE_LIMIT_MARKS = ("rate limit",)  # what `CONTRACT`'s rate limit says
REVIEW_MODE = "read-only"  # one of the scripted agent's modes
WITHIN_S = 30.0  # a ceiling on one piece of work, far above what it takes


class Answer(BaseModel):
    """The contracts' result."""

    answer: str


class Revised(BaseModel):
    """The result of the pieces of work given a step: `answer`, and what a later phase changed."""

    answer: str
    revised: str = ""


@dataclass(frozen=True)
class Agent:
    """The adapter over the scripted agent, with MAGE's server for its sessions' tokens."""

    sessions: AcpSessions
    registry: WorkRegistry
    url: str


@asynccontextmanager
async def an_agent(root: Path, script: Script, *flags: str) -> AsyncGenerator[Agent]:
    """The scripted agent playing `script`, its sessions' server, and, once the block is left,
    no process of it left (`sessions_of`)."""
    registry = WorkRegistry()
    profile = replace(the_profile(root, script, *flags), rate_limit_marks=RATE_LIMIT_MARKS)
    async with (
        served(registry) as url,
        sessions_of(root, profile, deadlines=DEADLINES) as sessions,
    ):
        yield Agent(sessions, registry, url)


def a_runner(
    agent: Agent, settings: RunnerSettings = SETTINGS, steps: Sequence[Step] = ()
) -> SessionRunner:
    return SessionRunner(
        agent.sessions,
        agent.registry,
        settings,
        tools=tools_for(agent.url),
        permits=permit,
        steps=steps,
    )


def requests(root: Path) -> RequestFor:
    def build(scenario: str) -> TurnRequest:
        return replace(a_request(root, message_id=scenario.replace(" ", "-")), result_type=Answer)

    return build


class TestSessionRunnerOverAcpPiecesOfWorkContract(PiecesOfWorkContract):
    @pytest.fixture
    async def agent(self, tmp_path: Path) -> AsyncGenerator[Agent]:
        async with an_agent(tmp_path, CONTRACT) as agent:
            yield agent

    @pytest.fixture
    def stepped(self) -> list[str]:
        return []

    @pytest.fixture
    def runner(self, agent: Agent, stepped: list[str]) -> AgentRunner:
        async def step(piece: Piece) -> None:
            stepped.append(piece.request.message_id)

        return a_runner(agent, steps=(step,))

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return requests(tmp_path)

    @pytest.fixture
    def sessions_opened(self, tmp_path: Path) -> Callable[[], int]:
        return lambda: len(calls_of(tmp_path, "session/new"))

    @pytest.fixture
    def past_the_tool_wait(self) -> Callable[[], Awaitable[None]]:
        async def past() -> None:
            await asyncio.sleep(SETTINGS.tool_wait_s + 0.5)  # the runner's own time is real

        return past


class TestSessionRunnerOverAcpWorkEndingsContract(WorkEndingsContract):
    UNAVAILABLE = (  # the adapter's own words for the scripted agent, which asks to be signed in
        "The agent scripted asks to be signed in: sign in to the agent scripted as you usually "
        "do, outside MAGE, then start again."
    )

    @pytest.fixture
    async def agent(self, tmp_path: Path) -> AsyncGenerator[Agent]:
        async with an_agent(tmp_path, CONTRACT) as agent:
            yield agent

    @pytest.fixture
    def runner(self, agent: Agent) -> AgentRunner:
        return a_runner(agent)

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return requests(tmp_path)

    @pytest.fixture
    async def unavailable_runner(self, tmp_path: Path) -> AsyncGenerator[AgentRunner]:
        root = tmp_path / "unavailable"
        root.mkdir()
        async with an_agent(root, {}, "--auth-required") as agent:
            yield a_runner(agent)


async def test_a_piece_of_work_cut_off_is_put_back_when_it_is_entered_again_on_the_adapter(
    tmp_path: Path,
) -> None:
    """The port's contract has this case; here the session that is cut off is a real process's,
    and `enter` puts its checkout back before the piece is run again in a new session."""
    reached = asyncio.Event()

    async def quick(_checkout: Path) -> str:
        reached.set()
        return "1 problem"

    request = replace(requests(tmp_path)("cut off"), quick_checks=quick)
    async with an_agent(tmp_path, CONTRACT) as agent:
        runner = a_runner(agent)
        cut = asyncio.create_task(runner.run_turn(request, exact_checks=checks_of_answer))
        await asyncio.wait_for(reached.wait(), WITHIN_S)
        cut.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cut
        assert (request.checkout / STRAY_FILE).exists()  # a cancelled run settles nothing

        ended = await runner.enter(request)

        assert not ended
        assert not (request.checkout / STRAY_FILE).exists()
        result = await asyncio.wait_for(
            runner.run_turn(request, exact_checks=checks_of_answer), WITHIN_S
        )

    assert result.ending == "satisfied"
    assert (request.checkout / CHECKED_FILE).read_text() == "right"
    assert len(calls_of(tmp_path, "session/new")) == 2


# --- the steps after an accepted piece of work, on the adapter -----------------------------------

SHOP = "package Shop {\n    part def Till {\n        action def Charge;\n    }\n}\n"
CHARGED = (
    "package Shop {\n    part def Till {\n        action def Charge { doc /* ok */ }\n    }\n}\n"
)
CODE = "def charge(order):\n    result = provider.charge(order.total)\n    return result.ok\n"
RIGHT: dict[str, JsonValue] = {"answer": "right"}
REVISED: dict[str, JsonValue] = {"answer": "right", "revised": "yes"}
OBJECTION: dict[str, Any] = {
    "kind": "fidelity",
    "file": "/Shop.sysml",
    "element": "Shop::Till::Charge",
    "path": "services/till.py",
    "quote": "return result.ok",
    "observed": "Charge says nothing of the provider's answer.",
    "proposed": "Say that it answers the provider's result.",
    "requires": "",
}


def a_piece(root: Path, message_id: str, *, stage: str, seed_digests: bool = True) -> TurnRequest:
    """A piece of work of `stage` whose repository holds `services/till.py`, kept."""
    root.mkdir(parents=True, exist_ok=True)
    repository = root / "repository"
    (repository / "services").mkdir(parents=True)
    till = repository / "services/till.py"
    till.write_text(CODE)
    request = replace(
        a_request(root, message_id=message_id),
        result_type=Revised,
        stage=stage,
        repository=repository,
        kept=frozenset({"services/till.py"}),
        review_rules="Judge whether each action says what its code does.",
    )
    if seed_digests:
        digests = {"services/till.py": hashlib.sha256(till.read_bytes()).hexdigest()}
        request.graph_file.parent.mkdir(parents=True, exist_ok=True)
        request.graph_file.with_name("digests.json").write_text(
            json.dumps(digests, sort_keys=True), encoding="utf-8"
        )
    return request


def a_stepping_runner(agent: Agent, settings: RunnerSettings) -> SessionRunner:
    """A runner whose steps are what `steps_for` gives for `settings`."""
    tools = tools_for(agent.url)
    steps = steps_for(settings, agent.sessions, agent.registry, tools, permit, REVIEW_MODE)
    return a_runner(agent, settings, steps)


def saved(request: TurnRequest) -> records.Record:
    record = records.read(request)
    assert record is not None
    return record


async def test_a_review_in_a_second_session_and_its_revision_run_on_the_adapter(
    tmp_path: Path,
) -> None:
    script: Script = {
        "reviewed": [
            [write("Shop.sysml", SHOP), write("answer.txt", "right"), submit(RIGHT), end()],
            [write("Shop.sysml", CHARGED), submit(REVISED), end()],
        ],
        "reviewed#review": [
            [
                tool(
                    "objections",
                    verdict="needs_revision",
                    objections=[OBJECTION],
                    expect="Recorded",
                ),
                end(),
            ]
        ],
    }
    settings = replace(SETTINGS, review="all")
    request = a_piece(tmp_path / "piece", "reviewed", stage="behavior")

    async with an_agent(tmp_path, script) as agent:
        result = await asyncio.wait_for(
            a_stepping_runner(agent, settings).run_turn(request, exact_checks=checks_of_answer),
            WITHIN_S,
        )

    assert result.ending == "satisfied"
    assert result.result == REVISED
    assert (request.checkout / "Shop.sysml").read_text() == CHARGED
    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised"
    assert len(calls_of(tmp_path, "session/new")) == 2
    prompted = [c["session_id"] for c in calls_of(tmp_path, "session/prompt")]
    assert prompted == ["session-1", "session-2", "session-1"]  # the work, the review, revision
    modes = [c["value"] for c in calls_of(tmp_path, "session/set_config_option")]
    assert modes[-1] == REVIEW_MODE  # the reviewer's session is set last


async def test_a_reviewer_answered_at_the_call_calls_again_and_is_acted_on_on_the_adapter(
    tmp_path: Path,
) -> None:
    """The scripted agent plays a reviewer that names a statement in place of an element, is
    answered once at the call (nothing recorded), and calls again with the element's name."""
    statement = OBJECTION | {"element": "first start then Charge;"}
    script: Script = {
        "answered": [
            [write("Shop.sysml", SHOP), write("answer.txt", "right"), submit(RIGHT), end()],
            [write("Shop.sysml", CHARGED), submit(REVISED), end()],
        ],
        "answered#review": [
            [
                tool(
                    "objections",
                    verdict="needs_revision",
                    objections=[statement],
                    expect="Objection 1: first start then Charge; is not an element of /Shop.sysml",
                ),
                tool(
                    "objections",
                    verdict="needs_revision",
                    objections=[OBJECTION],
                    expect="Recorded",
                ),
                end(),
            ]
        ],
    }
    settings = replace(SETTINGS, review="all")
    request = a_piece(tmp_path / "piece", "answered", stage="behavior")

    async with an_agent(tmp_path, script) as agent:
        result = await asyncio.wait_for(
            a_stepping_runner(agent, settings).run_turn(request, exact_checks=checks_of_answer),
            WITHIN_S,
        )

    assert result.ending == "satisfied"
    assert saved(request).reviewed == {"verdict": "needs_revision", "objections": [OBJECTION]}
    (kept,) = saved(request).objections
    assert kept["outcome"] == "revised"


async def test_default_review_setting_reviews_only_behavior_and_specification_on_the_adapter(
    tmp_path: Path,
) -> None:
    defaults = RunnerSettings()
    assert defaults.review == "behavior-specification"
    assert "second_look" not in RunnerSettings.__dataclass_fields__
    settings = replace(SETTINGS)
    wrote = [write("Shop.sysml", SHOP), write("answer.txt", "right"), submit(RIGHT), end()]
    script: Script = {
        "skipped": [wrote],
        "spec": [wrote],
        "spec#review": [
            [tool("objections", verdict="satisfied", objections=[], expect="Recorded"), end()]
        ],
    }
    structure = a_piece(tmp_path / "structure", "skipped", stage="structure")
    spec = a_piece(tmp_path / "spec", "spec", stage="specification")

    for name in ("s1", "s2"):
        (tmp_path / name).mkdir()
    async with an_agent(tmp_path / "s1", script) as agent1:
        s_res = await asyncio.wait_for(
            a_stepping_runner(agent1, settings).run_turn(structure, exact_checks=checks_of_answer),
            WITHIN_S,
        )
    async with an_agent(tmp_path / "s2", script) as agent2:
        spec_res = await asyncio.wait_for(
            a_stepping_runner(agent2, settings).run_turn(spec, exact_checks=checks_of_answer),
            WITHIN_S,
        )

    assert s_res.ending == "satisfied"
    assert spec_res.ending == "satisfied"
    assert len(calls_of(tmp_path / "s1", "session/new")) == 1
    assert len(calls_of(tmp_path / "s2", "session/new")) == 2
    prompted = [c["session_id"] for c in calls_of(tmp_path / "s2", "session/prompt")]
    assert prompted == ["session-1", "session-2"]  # one writer prompt (no second look), one review


@pytest.mark.parametrize(
    ("tool_name", "role"),
    [("check", "writer"), ("evidence", "writer"), ("evidence", "reviewer")],
)
async def test_mcp_fatal_source_drift_fails_work_and_runner_without_submit_on_the_adapter(
    tmp_path: Path, tool_name: str, role: str
) -> None:
    """When frozen repository bytes drift after opening-packet assembly, calling MCP `check` or
    `evidence` (writer or reviewer token) fails `Work` via `Work.fail` and causes `run_turn` to
    raise `RunFailure(source-changed)` without any subsequent `submit`."""
    msg_id = "drift"
    writer_step = tool(tool_name, expect="source-changed:")
    if role == "writer":
        script: Script = {msg_id: [[writer_step, end()]]}
    else:
        wrote = [write("Shop.sysml", SHOP), write("answer.txt", "right"), submit(RIGHT), end()]
        script = {
            msg_id: [wrote],
            f"{msg_id}#review": [[writer_step, end()]],
        }
    request = a_piece(tmp_path / "piece", msg_id, stage="behavior")
    digests = code_graph.load_frozen_digests(request.graph_file)

    def _check_frozen() -> None:
        check = code_graph.verify_kept_source(
            request.repository, request.kept, digests, "services/till.py"
        )
        if check.status != "ok":
            raise RunFailure(
                RunError("source-changed", f"{check.path} changed after freeze ({check.status})")
            )

    async def quick(_checkout: Path) -> str:
        _check_frozen()
        return "0 problems"

    async def evidence(_checkout: Path) -> str:
        _check_frozen()
        return "Code evidence: Charge."

    request_with_checks = replace(request, quick_checks=quick)

    def mutating_permits(
        request: TurnRequest, tools: ToolServer, *, edits: bool = True
    ) -> Callable[[Asked], bool]:
        should_mutate = (role == "writer" and edits) or (role == "reviewer" and not edits)
        if should_mutate:
            (request.repository / "services/till.py").write_text("# drifted after freeze\n")
        return permit(request, tools, edits=edits)

    (tmp_path / "agent").mkdir()
    async with an_agent(tmp_path / "agent", script) as agent:
        settings = replace(SETTINGS, review="all")
        steps = steps_for(
            settings,
            agent.sessions,
            agent.registry,
            tools_for(agent.url),
            mutating_permits,
            REVIEW_MODE,
        )
        runner = SessionRunner(
            agent.sessions,
            agent.registry,
            settings,
            tools=tools_for(agent.url),
            permits=mutating_permits,
            steps=steps,
        )
        with pytest.raises(RunFailure) as raised:
            await asyncio.wait_for(
                runner.run_turn(
                    request_with_checks,
                    exact_checks=checks_of_answer,
                    graph_evidence=evidence,
                ),
                WITHIN_S,
            )

    assert raised.value.error.type == "source-changed"
    assert "source-changed" in str(saved(request).error)


async def test_a_review_without_digests_sidecar_fails_closed_on_the_adapter(
    tmp_path: Path,
) -> None:
    script: Script = {
        "nodig": [
            [write("Shop.sysml", SHOP), write("answer.txt", "right"), submit(RIGHT), end()],
        ],
        "nodig#review": [
            [
                tool(
                    "objections",
                    verdict="needs_revision",
                    objections=[OBJECTION],
                    expect="Recorded",
                ),
                end(),
            ]
        ],
    }
    settings = replace(SETTINGS, review="all")
    request = a_piece(tmp_path / "piece", "nodig", stage="behavior", seed_digests=False)

    async with an_agent(tmp_path, script) as agent:
        result = await asyncio.wait_for(
            a_stepping_runner(agent, settings).run_turn(request, exact_checks=checks_of_answer),
            WITHIN_S,
        )

    assert result.ending == "unsatisfied"
    (kept,) = saved(request).objections
    assert "source_unavailable" in str(kept["outcome"])
    assert len(calls_of(tmp_path, "session/new")) == 2


async def test_stage_effort_validates_against_live_acp_config_options_and_isolates_reviewer(
    tmp_path: Path,
) -> None:
    from mage_core.agents import AgentUnavailable

    script: Script = {
        "se": [[write("Shop.sysml", SHOP), write("answer.txt", "right"), submit(RIGHT), end()]],
        "se#review": [
            [tool("objections", verdict="satisfied", objections=[], expect="Recorded"), end()]
        ],
    }
    request = a_piece(tmp_path / "piece", "se", stage="behavior")
    bad_settings = replace(SETTINGS, stage_effort={"behavior": "max"})
    good_settings = replace(
        SETTINGS,
        review="all",
        writer=Wanted(effort="medium"),
        reviewer=Wanted(effort="medium"),
        stage_effort={"behavior": "low"},
    )

    (tmp_path / "bad").mkdir()
    async with an_agent(tmp_path / "bad", script) as bad_agent:
        with pytest.raises(AgentUnavailable, match="max"):
            await asyncio.wait_for(a_stepping_runner(bad_agent, bad_settings).ready(), WITHIN_S)
    assert calls_of(tmp_path / "bad", "session/set_config_option") == []

    (tmp_path / "good").mkdir()
    async with an_agent(tmp_path / "good", script) as good_agent:
        runner = a_stepping_runner(good_agent, good_settings)
        await asyncio.wait_for(runner.ready(), WITHIN_S)
        assert calls_of(tmp_path / "good", "session/set_config_option") == []
        result = await asyncio.wait_for(
            runner.run_turn(request, exact_checks=checks_of_answer), WITHIN_S
        )

    assert result.ending == "satisfied"
    assert saved(request).effective_effort == "low"
    option_calls = [
        (c["config_id"], c["value"])
        for c in calls_of(tmp_path / "good", "session/set_config_option")
    ]
    # Readiness probe made no set_config_option calls; writer got effort=low,
    # reviewer got effort=medium (isolated from stage_effort["behavior"]="low").
    assert option_calls == [
        ("effort", "low"),
        ("mode", "workspace-write"),
        ("effort", "medium"),
        ("mode", "read-only"),
    ]
