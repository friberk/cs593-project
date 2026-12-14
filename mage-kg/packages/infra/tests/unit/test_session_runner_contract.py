"""`SessionRunner` held to the agent runner's contracts, over `ScriptedSessions`: the agent plays
`CONTRACT`, a scripted agent's steps for each scenario, in process and in virtual time
(`VirtualTime`). A piece of work's prompts are its packet and one reminder (`RunnerSettings`)."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.agents import AgentRunner, TurnRequest
from mage_core.testing.agents import (
    AgentRunnerContract,
    PiecesOfWorkContract,
    RequestFor,
    WorkEndingsContract,
    a_request,
)
from mage_infra.agents.piece import AcpAdditionalDirsSetting, Piece, RunnerSettings
from mage_infra.agents.runner import SessionRunner, Step, steps_for
from mage_infra.agents.sessions import Asked, ToolServer
from mage_infra.agents.work import WorkRegistry
from mage_infra.skills import packaged_skills_root
from mage_infra.testing.agent_script import Script, end, submit, tool, write
from mage_infra.testing.sessions import CONTRACT, TOKEN_VARIABLE, ScriptedSessions, VirtualTime
from pydantic import BaseModel


class Answer(BaseModel):
    answer: str


def a_server(token: str) -> ToolServer:
    return ToolServer("mage-work", ("mage", "mcp"), {TOKEN_VARIABLE: token})


def anything(
    request: TurnRequest, tools: ToolServer, *, edits: bool = True
) -> Callable[[Asked], bool]:
    """The permits of a test whose agent asks for nothing."""
    del request, tools, edits
    return lambda _asked: True


def a_runner(
    sessions: ScriptedSessions,
    registry: WorkRegistry,
    time: VirtualTime,
    steps: Sequence[Step] = (),
) -> SessionRunner:
    return SessionRunner(
        sessions,
        registry,
        RunnerSettings(),
        tools=a_server,
        permits=anything,
        steps=steps,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )


def requests(tmp_path: Path) -> RequestFor:
    def build(scenario: str) -> TurnRequest:
        return replace(
            a_request(tmp_path, message_id=scenario.replace(" ", "-")), result_type=Answer
        )

    return build


class TestSessionRunnerContract(AgentRunnerContract):
    @pytest.fixture
    def runner(self) -> AgentRunner:
        registry = WorkRegistry()
        return a_runner(ScriptedSessions(CONTRACT, registry), registry, VirtualTime())

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return requests(tmp_path)

    @pytest.fixture
    def replies(self) -> int:
        """The packet's prompt and its one reminder."""
        return 1 + RunnerSettings().reminders

    @pytest.fixture
    def rounds(self) -> int:
        """The submissions the scripted agent of `never` makes, each refused by the checks."""
        return 2


class TestSessionRunnerPiecesOfWorkContract(PiecesOfWorkContract):
    @pytest.fixture
    def registry(self) -> WorkRegistry:
        return WorkRegistry()

    @pytest.fixture
    def sessions(self, registry: WorkRegistry) -> ScriptedSessions:
        return ScriptedSessions(CONTRACT, registry, rate_limit_marks=("rate limit",))

    @pytest.fixture
    def time(self) -> VirtualTime:
        return VirtualTime()

    @pytest.fixture
    def stepped(self) -> list[str]:
        return []

    @pytest.fixture
    def runner(
        self,
        sessions: ScriptedSessions,
        registry: WorkRegistry,
        time: VirtualTime,
        stepped: list[str],
    ) -> AgentRunner:
        async def step(piece: Piece) -> None:
            stepped.append(piece.request.message_id)

        return a_runner(sessions, registry, time, steps=(step,))

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return requests(tmp_path)

    @pytest.fixture
    def sessions_opened(self, sessions: ScriptedSessions) -> Callable[[], int]:
        return lambda: len(sessions.opened)

    @pytest.fixture
    def past_the_tool_wait(self, time: VirtualTime) -> Callable[[], Awaitable[None]]:
        async def past() -> None:
            time.advance(RunnerSettings().tool_wait_s + 1)

        return past


class TestSessionRunnerWorkEndingsContract(WorkEndingsContract):
    @pytest.fixture
    def runner(self) -> AgentRunner:
        registry = WorkRegistry()
        return a_runner(ScriptedSessions(CONTRACT, registry), registry, VirtualTime())

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return requests(tmp_path)

    @pytest.fixture
    def unavailable_runner(self) -> AgentRunner:
        registry = WorkRegistry()
        sessions = ScriptedSessions(CONTRACT, registry, unavailable=self.UNAVAILABLE)
        return a_runner(sessions, registry, VirtualTime())


@pytest.mark.parametrize(
    ("setting", "supports", "skills", "expects_packaged"),
    [
        ("off", True, ("mage-spec-generation",), False),
        ("packaged", False, ("mage-spec-generation",), False),
        ("packaged", True, (), False),
        ("packaged", True, ("mage-spec-generation",), True),
    ],
)
async def test_contract_runner_additional_directories_gating(
    tmp_path: Path,
    setting: AcpAdditionalDirsSetting,
    supports: bool,
    skills: tuple[str, ...],
    expects_packaged: bool,
) -> None:
    registry = WorkRegistry()
    sessions = ScriptedSessions(CONTRACT, registry, supports_additional_directories=supports)
    time = VirtualTime()
    runner = SessionRunner(
        sessions,
        registry,
        RunnerSettings(acp_additional_dirs=setting),
        tools=a_server,
        permits=anything,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )
    await runner.ready()
    assert sessions.opened == []

    request = replace(requests(tmp_path)("pass"), skills=skills)
    await runner.run_turn(request, exact_checks=lambda _checkout: _no_problems())

    (session,) = sessions.opened
    expected = (packaged_skills_root().resolve(),) if expects_packaged else ()
    assert session.additional_directories == expected
    assert request.repository not in session.additional_directories
    assert request.repository.resolve() not in session.additional_directories


async def test_default_runner_settings_review_only_behavior_and_specification_without_second_look(
    tmp_path: Path,
) -> None:
    defaults = RunnerSettings()
    assert defaults.review == "behavior-specification"
    assert "second_look" not in RunnerSettings.__dataclass_fields__
    registry = WorkRegistry()
    review_ok = [tool("objections", verdict="satisfied", objections=[], expect="Recorded"), end()]
    write_ok = [write("answer.txt", "right"), submit({"answer": "right"}), end()]
    script: Script = {
        "structure": [write_ok],
        "behavior": [write_ok],
        "behavior#review": [review_ok],
        "specification": [write_ok],
        "specification#review": [review_ok],
    }
    sessions = ScriptedSessions(script, registry)
    time = VirtualTime()
    steps = steps_for(defaults, sessions, registry, a_server, anything, "read-only")
    runner = SessionRunner(
        sessions,
        registry,
        defaults,
        tools=a_server,
        permits=anything,
        steps=steps,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )

    async def checks(checkout: Path) -> str:
        return "0 problems" if (checkout / "answer.txt").read_text() == "right" else "1 problem"

    for stage in ("structure", "behavior", "specification"):
        (tmp_path / stage).mkdir()
        await runner.run_turn(
            replace(requests(tmp_path / stage)(stage), stage=stage), exact_checks=checks
        )

    assert [s.prompts[0].splitlines()[0] for s in sessions.opened] == [
        "Piece of work: structure",
        "Piece of work: behavior",
        "Review of the piece of work: behavior",
        "Piece of work: specification",
        "Review of the piece of work: specification",
    ]


async def _no_problems() -> str:
    return "0 problems"
