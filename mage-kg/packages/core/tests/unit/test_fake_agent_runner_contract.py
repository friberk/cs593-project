from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.agents import AgentRunner, TurnRequest, TurnResult, Usage
from mage_core.testing.agents import (
    BLOCKED_REASON,
    CHECKED_FILE,
    RIGHT,
    STRAY_FILE,
    WRONG,
    AgentRunnerContract,
    FakeAgentRunner,
    RequestFor,
    ScriptedTurn,
    WorkEndingsContract,
    a_request,
)

ROUNDS = 2
"""The results the fake's agent of `never` gives, each refused."""
REPLIES = 3
"""The prompts the fake's agent of `endless` is sent."""


class TestFakeAgentRunnerContract(AgentRunnerContract):
    @pytest.fixture
    def runner(self) -> AgentRunner:
        done = TurnResult("satisfied", {"answer": RIGHT}, None, Usage(prompts=1))
        never = ScriptedTurn(
            attempts=(((CHECKED_FILE, WRONG),),) * ROUNDS,
            result=TurnResult("unsatisfied", {"answer": WRONG}, None, Usage(prompts=ROUNDS)),
        )
        cut_off = (  # its first entry is cut off in its checks; the next one passes
            ScriptedTurn(attempts=(((CHECKED_FILE, WRONG), (STRAY_FILE, "stray")),), result=done),
            ScriptedTurn(attempts=(((CHECKED_FILE, RIGHT),),), result=done),
        )
        entries: list[str] = []

        def play(request: TurnRequest) -> ScriptedTurn:
            if request.message_id == "cut-off":
                entries.append(request.message_id)
                return cut_off[len(entries) > 1]
            return scripted[request.message_id]

        scripted = {
            "endless": ScriptedTurn(
                attempts=(((CHECKED_FILE, RIGHT),),),
                result=TurnResult(
                    "failed",
                    None,
                    "The agent ended its turn without giving its result.",
                    Usage(prompts=REPLIES),
                ),
            ),
            "never": never,
            "never-again": never,
            "pass": ScriptedTurn(attempts=(((CHECKED_FILE, RIGHT),),), result=done),
            "retry": ScriptedTurn(
                attempts=(((CHECKED_FILE, "wrong"),), ((CHECKED_FILE, RIGHT),)),
                result=replace(done, objections=("The exact checks report: 1 problem",)),
            ),
        }
        return FakeAgentRunner(play)

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return lambda scenario: a_request(tmp_path, message_id=scenario.replace(" ", "-"))

    @pytest.fixture
    def replies(self) -> int:
        return REPLIES

    @pytest.fixture
    def rounds(self) -> int:
        return ROUNDS


class TestFakeAgentRunnerWorkEndings(WorkEndingsContract):
    @pytest.fixture
    def runner(self) -> AgentRunner:
        return FakeAgentRunner(
            {
                "blocked": ScriptedTurn(
                    result=TurnResult("blocked", None, BLOCKED_REASON, Usage(prompts=1)),
                ),
                "refused-once": ScriptedTurn(
                    result=TurnResult("satisfied", {"answer": WRONG}, None, Usage(prompts=2)),
                    corrections=({"answer": RIGHT},),
                ),
            }
        )

    @pytest.fixture
    def request_for(self, tmp_path: Path) -> RequestFor:
        return lambda scenario: a_request(tmp_path, message_id=scenario.replace(" ", "-"))

    @pytest.fixture
    def unavailable_runner(self) -> AgentRunner:
        return FakeAgentRunner({}, unavailable=self.UNAVAILABLE)
