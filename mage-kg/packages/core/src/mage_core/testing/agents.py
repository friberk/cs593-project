"""Test support for the `AgentRunner` port: the contract every runner meets."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from mage_core.agents import (
    AgentRateLimited,
    AgentRunner,
    AgentUnavailable,
    CallSliceQuery,
    CheckedVerdict,
    CheckoutText,
    CheckReport,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    Opened,
    OwedItemsQuery,
    SpecVerdicts,
    StructuredExactChecks,
    TurnRequest,
    TurnResult,
)
from mage_core.errors import ToolFailed
from mage_core.json import JsonValue

CHECKED_FILE = "answer.txt"
STRAY_FILE = "stray.txt"
RIGHT = "right"
WRONG = "wrong"
CLEAN = "0 problems"

type RequestFor = Callable[[str], TurnRequest]
type FileWrite = tuple[str, str]  # a path relative to the checkout, and its text


def a_request(
    root: Path,
    *,
    message_id: str,
    thread_id: str = "run_1/part",
    message: str = "go",
    writable: tuple[str, ...] = ("**",),
    skills: tuple[str, ...] = (),
) -> TurnRequest:
    """A `TurnRequest` whose folders all sit under `root` (the checkout is created)."""
    checkout = root / "checkout"
    checkout.mkdir(exist_ok=True)
    return TurnRequest(
        thread_id=thread_id,
        message_id=message_id,
        message=message,
        instructions="instructions",
        review_rules="rubric",
        result_type=object,
        checkout=checkout,
        writable=writable,
        repository=root / "repository",
        kept=frozenset(),
        graph_file=root / "graph.json",
        notes_dir=root / "notes",
        notes_file="notes.md",
        notes_read=(),
        run_dir=root / "run",
        skills=skills,
    )


@dataclass(frozen=True)
class ScriptedTurn:
    """What the agent does in one turn.

    Each attempt is the file writes it makes in the checkout. After an attempt the exact checks
    run; the agent stops at the first attempt whose checks report `0 problems`, or at the last
    one, and the turn ends with `result`.
    """

    result: TurnResult
    attempts: tuple[tuple[FileWrite, ...], ...] = ((),)
    corrections: tuple[JsonValue, ...] = ()
    """The results the agent gives, in order, each time the request's `result_rules` refuse the
    one before it (`result` first), as an agent told why its result is refused gives another."""


class FakeAgentRunner:
    """A scripted `AgentRunner`.

    `script` maps a `message_id` to its `ScriptedTurn`, or is a function of the request. A turn
    with no script fails with a `LookupError` naming its `message_id`. `asked` lists the
    `message_id` of every turn that ran, in order; `threads` gives the thread each ran on;
    `graph_evidence` gives the `graph_evidence` argument each was handed (None when it had none),
    and `review_facts` its `review_facts` argument, the same way; `skills` gives the skills its
    request lists.
    A scripted result is given to the request's `result_rules` with its checkout; when they
    refuse it, the agent gives the turn's next `corrections` result, and when it has none the
    turn ends `unsatisfied` with the refusal as its feedback. A result the rules keep ends with
    no feedback. `unavailable`, when given, is what `ready` raises `AgentUnavailable` with.
    A scripted `unsatisfied` result with no objections is given one for each attempt, the exact
    checks' answer to it, as the checks would refuse each of its results.
    A `message_id` that already finished in its run's folder returns its first result and runs
    nothing, as a runner's record does; in another run's folder it is a turn of its own. As a
    runner does, it keeps the checkout as each entry of a turn found it, and `enter` puts a turn
    entered and never finished back to it.
    Each turn lets the event loop run once, so a flow that never ends fails a test's timeout.
    """

    def __init__(
        self,
        script: Mapping[str, ScriptedTurn] | Callable[[TurnRequest], ScriptedTurn],
        *,
        unavailable: str | None = None,
    ) -> None:
        self._script = script
        self._unavailable = unavailable
        self.asked: list[str] = []
        self.threads: dict[str, str] = {}
        self.graph_evidence: dict[str, CheckoutText | EvidenceQuery | None] = {}
        self.review_facts: dict[str, CheckoutText | None] = {}
        self.spec_verdicts: dict[str, SpecVerdicts | None] = {}
        self.owed_items: dict[str, OwedItemsQuery | None] = {}
        self.graph_context: dict[str, GraphContextQuery | None] = {}
        self.call_slice: dict[str, CallSliceQuery | None] = {}
        self.skills: dict[str, tuple[str, ...]] = {}
        self.structured_checks: dict[str, list[CheckReport]] = {}
        self._finished: dict[tuple[Path, str], TurnResult] = {}
        self._images: dict[tuple[Path, str], dict[str, bytes]] = {}
        self._holds: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}

    def hold(self, message_id: str) -> None:
        """Stop the turn `message_id` when it starts, until `release`."""
        self._holds[message_id] = (asyncio.Event(), asyncio.Event())

    async def held(self, message_id: str) -> None:
        """Wait until a turn is stopped at `message_id`."""
        await self._holds[message_id][0].wait()

    def release(self, message_id: str) -> None:
        self._holds[message_id][1].set()

    async def ready(self) -> None:
        if self._unavailable is not None:
            raise AgentUnavailable(self._unavailable)

    async def enter(self, request: TurnRequest) -> bool:
        key = (request.run_dir, request.message_id)
        if key in self._finished:
            return True
        image = self._images.get(key)
        if image is not None:
            _put_back(request.checkout, image)
        return False

    async def run_turn(
        self,
        request: TurnRequest,
        *,
        exact_checks: ExactChecks,
        graph_evidence: CheckoutText | EvidenceQuery | None = None,
        review_facts: CheckoutText | None = None,
        spec_verdicts: SpecVerdicts | None = None,
        owed_items: OwedItemsQuery | None = None,
        graph_context: GraphContextQuery | None = None,
        call_slice: CallSliceQuery | None = None,
    ) -> TurnResult:
        # nothing here waits, so a flow that never ends would keep the loop from running a
        # test's timeout: let it run once per turn
        await asyncio.sleep(0)
        key = (request.run_dir, request.message_id)
        finished = self._finished.get(key)
        if finished is not None:
            return finished
        self._images[key] = _image_of(request.checkout)
        turn = self._turn_for(request)
        self.asked.append(request.message_id)
        self.threads[request.message_id] = request.thread_id
        self.graph_evidence[request.message_id] = graph_evidence
        self.review_facts[request.message_id] = review_facts
        self.spec_verdicts[request.message_id] = spec_verdicts
        self.owed_items[request.message_id] = owed_items
        self.graph_context[request.message_id] = graph_context
        self.call_slice[request.message_id] = call_slice
        self.skills[request.message_id] = request.skills
        hold = self._holds.get(request.message_id)
        if hold is not None:
            reached, released = hold
            reached.set()
            await released.wait()
        answers: list[str] = []
        for writes in turn.attempts:
            for path, text in writes:
                target = request.checkout / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
                if request.quick_checks is not None:
                    await request.quick_checks(request.checkout)
            if isinstance(exact_checks, StructuredExactChecks):
                report = await exact_checks.check_structured(request.checkout)
                self.structured_checks.setdefault(request.message_id, []).append(report)
                answers.append(report.text)
            else:
                answers.append(await exact_checks(request.checkout))
            if answers[-1].startswith(CLEAN):
                break
        result = await self._ruled(request, turn)
        if result.ending == "unsatisfied" and not result.objections:
            objections = tuple(f"The exact checks report: {answer}" for answer in answers)
            result = replace(result, objections=objections)
        self._finished[key] = result
        return result

    async def _ruled(self, request: TurnRequest, turn: ScriptedTurn) -> TurnResult:
        result = turn.result
        if request.result_rules is None or result.result is None:
            return result
        corrections = iter(turn.corrections)
        while (refusal := await request.result_rules(request.checkout, result.result)) is not None:
            correction = next(corrections, None)
            if correction is None:
                return replace(result, ending="unsatisfied", feedback=refusal)
            result = replace(result, result=correction, feedback=None)
        return result

    def _turn_for(self, request: TurnRequest) -> ScriptedTurn:
        if callable(self._script):
            return self._script(request)
        turn = self._script.get(request.message_id)
        if turn is None:
            raise LookupError(f"no script for message_id {request.message_id!r}")
        return turn


def _image_of(checkout: Path) -> dict[str, bytes]:
    """Every file of `checkout`, by its path in it."""
    return {
        path.relative_to(checkout).as_posix(): path.read_bytes()
        for path in checkout.rglob("*")
        if path.is_file()
    }


def _put_back(checkout: Path, image: Mapping[str, bytes]) -> None:
    """`checkout` made what `image` says: a file it lacks goes, with each folder that leaves
    empty; a file it holds is written as it was."""
    for path in sorted(checkout.rglob("*"), reverse=True):
        if path.is_file() and path.relative_to(checkout).as_posix() not in image:
            path.unlink()
            for folder in path.parents:
                if folder == checkout or any(folder.iterdir()):
                    break
                folder.rmdir()
    for relative, data in image.items():
        target = checkout / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


async def checks_of_answer(checkout: Path) -> str:
    """The contract's exact checks: clean when `answer.txt` holds `right`."""
    path = checkout / CHECKED_FILE
    return CLEAN if path.exists() and path.read_text() == RIGHT else "1 problem"


class AgentRunnerContract:
    """Behaviour every `AgentRunner` must show.

    The fixtures decide what the agent does in a turn. `request_for(scenario)` builds a request
    whose `message_id` the runner is set up for, with one of these scenarios:

    - `"pass"`: the agent writes `answer.txt` holding `right` and ends satisfied with the result
      `{"answer": "right"}`;
    - `"retry"`: the agent first writes `answer.txt` holding something else, and writes `right`
      once the exact checks have reported a problem, then ends satisfied with the same result;
    - `"endless"`: the agent writes `answer.txt` holding `right`, then keeps working and never
      gives its result, not even when asked for it;
    - `"never"`: the agent writes `answer.txt` holding `wrong` and gives the result
      `{"answer": "wrong"}` each time, and calls no exact checks itself; the exact checks refuse
      each result, and so it never passes;
    - `"never again"`: the same, as a later turn on the conversation of a `"never"` turn (a
      correction round after the gate);
    - `"cut off"`: the agent writes `answer.txt` holding `wrong` and `stray.txt`, runs the quick
      checks, and goes on until it is cut off; entered again, it writes `right` and ends
      satisfied with `{"answer": "right"}`.

    The exact checks the tests hand over report `0 problems` when `answer.txt` holds `right` and
    `1 problem` otherwise.
    """

    @pytest.fixture
    def runner(self) -> AgentRunner:
        raise NotImplementedError("override with a runner set up for the contract's scenarios")

    @pytest.fixture
    def request_for(self) -> RequestFor:
        raise NotImplementedError("override with a factory: scenario -> TurnRequest")

    @pytest.fixture
    def replies(self) -> int:
        """The most prompts a piece of work is sent before it ends `failed` (`"endless"`)."""
        raise NotImplementedError("override with the runner's count of prompts")

    @pytest.fixture
    def rounds(self) -> int:
        """How many results the agent of `"never"` gives, each refused by the checks."""
        raise NotImplementedError("override with the runner's count of refused results")

    async def test_a_turn_that_passes_ends_satisfied_with_its_result(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_turn_given_graph_evidence_still_ends_satisfied_with_its_result(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        async def evidence(_checkout: Path) -> str:
            return "the pairs the graph relates"

        result = await runner.run_turn(
            request, exact_checks=checks_of_answer, graph_evidence=evidence
        )

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_turn_given_facts_for_its_review_still_ends_satisfied_with_its_result(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        async def review_facts(_checkout: Path) -> str:
            return "What code chose for the review to read."

        result = await runner.run_turn(
            request, exact_checks=checks_of_answer, review_facts=review_facts
        )

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_turn_given_spec_verdicts_still_ends_satisfied_with_its_result(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        async def verdicts(_checkout: Path) -> tuple[CheckedVerdict, ...]:
            return (CheckedVerdict("InvoiceOnce", "Billing.cfg", "holds"),)

        result = await runner.run_turn(
            request, exact_checks=checks_of_answer, spec_verdicts=verdicts
        )

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_turn_given_graph_context_and_call_slice_with_cursor_ends_satisfied(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        async def context(
            target: str,
            /,
            *,
            direction: str = "both",
            depth: int = 1,
            min_confidence: str = "all",
            max_nodes: int = 80,
            max_edges: int = 200,
            include_source: bool = True,
            cursor: str | None = None,
        ) -> str:
            del direction, depth, min_confidence, max_nodes, max_edges
            return f"ctx:{target}:{include_source}:{cursor}"

        async def slice_fn(
            entry_symbol: str,
            /,
            *,
            part: str | None = None,
            max_depth: int = 4,
            min_confidence: str = "all",
            max_nodes: int = 80,
            max_edges: int = 200,
            include_exits: bool = True,
            include_source: bool = True,
            cursor: str | None = None,
        ) -> str:
            del part, max_depth, min_confidence, max_nodes, max_edges, include_exits
            return f"slice:{entry_symbol}:{include_source}:{cursor}"

        result = await runner.run_turn(
            request,
            exact_checks=checks_of_answer,
            graph_context=context,
            call_slice=slice_fn,
        )

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_turn_with_specification_work_limit_kind_and_fallback_inventory_ends_satisfied(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = replace(
            request_for("pass"),
            work_limit_kind="specification",
            other_kept_files=("config/application.yaml",),
            other_kept_total=1,
        )

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_turn_that_lists_a_skill_still_ends_satisfied_with_its_result(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        # a skill is a canonical packaged folder; `mage-spec-generation` is MAGE's TLA+ skill
        request = replace(request_for("pass"), skills=("mage-spec-generation",))

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_the_agents_writes_land_in_its_checkout(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        await runner.run_turn(request, exact_checks=checks_of_answer)

        assert (request.checkout / CHECKED_FILE).read_text() == RIGHT

    async def test_a_turn_whose_checks_fail_is_sent_back_until_they_pass(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("retry")
        seen: list[str] = []

        async def checks(checkout: Path) -> str:
            seen.append(await checks_of_answer(checkout))
            return seen[-1]

        result = await runner.run_turn(request, exact_checks=checks)

        assert result.ending == "satisfied"
        assert seen[0] != CLEAN
        assert seen[-1] == CLEAN
        assert (request.checkout / CHECKED_FILE).read_text() == RIGHT

    async def test_a_failure_of_one_of_mages_tools_reaches_the_caller_as_it_was_raised(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        """A tool of MAGE's failing is no fault of the agent's: no retry, no message to the model,
        no ending of the turn's; the run names the tool (`ToolFailed`)."""
        failure = ToolFailed("OpenSysML", "ConnectionError: the helper went away")

        async def checks(_checkout: Path) -> str:
            raise failure

        with pytest.raises(ToolFailed) as raised:
            await runner.run_turn(request_for("retry"), exact_checks=checks)

        assert raised.value is failure

    async def test_the_same_message_id_is_not_run_twice(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")
        calls = 0

        async def checks(checkout: Path) -> str:
            nonlocal calls
            calls += 1
            return await checks_of_answer(checkout)

        first = await runner.run_turn(request, exact_checks=checks)
        calls_after_first = calls
        second = await runner.run_turn(request, exact_checks=checks)

        assert second == first
        assert calls == calls_after_first

    async def test_a_later_turn_on_the_conversation_has_rounds_of_its_own(
        self, runner: AgentRunner, request_for: RequestFor, rounds: int
    ) -> None:
        """A correction round after the gate is a later piece of work on the same conversation:
        its refusals are counted afresh, from none, and its objections are its own."""
        first, later = request_for("never"), request_for("never again")
        seen: list[str] = []

        async def checks(checkout: Path) -> str:
            seen.append(f"1 problem (check {len(seen) + 1})")
            return seen[-1]

        await runner.run_turn(first, exact_checks=checks)
        result = await runner.run_turn(later, exact_checks=checks)

        assert later.thread_id == first.thread_id
        assert result.ending == "unsatisfied"
        assert len(seen) == 2 * rounds
        assert len(result.objections) == rounds
        for n, objection in enumerate(result.objections, start=rounds + 1):
            assert f"(check {n})" in objection

    async def test_a_turn_satisfied_after_a_refusal_carries_that_refusal(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("retry")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert len(result.objections) == 1
        assert "1 problem" in result.objections[0]

    async def test_a_turn_whose_first_result_is_kept_carries_no_objection(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.objections == ()

    async def test_a_piece_of_work_never_run_is_entered_as_not_ended_and_left_as_it_is(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")
        (request.checkout / STRAY_FILE).write_text("as the flow left it")

        ended = await runner.enter(request)

        assert not ended
        assert (request.checkout / STRAY_FILE).read_text() == "as the flow left it"

    async def test_a_finished_piece_of_work_is_entered_as_ended_and_left_as_it_ended(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("pass")
        first = await runner.run_turn(request, exact_checks=checks_of_answer)

        ended = await runner.enter(request)

        assert ended
        assert (request.checkout / CHECKED_FILE).read_text() == RIGHT
        assert await runner.run_turn(request, exact_checks=checks_of_answer) == first

    async def test_a_piece_of_work_cut_off_is_put_back_when_it_is_entered_again(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        """`enter` puts a piece cut off back to its checkout as it was before its first run, so
        that what the caller computes of the checkout for its request is computed on that;
        `run_turn` then starts the piece again on it."""
        reached = asyncio.Event()
        cut = True

        async def quick(_checkout: Path) -> str:
            reached.set()
            return "1 problem"

        async def checks(checkout: Path) -> str:
            if cut:  # the agent is cut off before an answer comes
                await asyncio.Event().wait()
            return await checks_of_answer(checkout)

        request = replace(request_for("cut off"), quick_checks=quick)
        running = asyncio.create_task(runner.run_turn(request, exact_checks=checks))
        await reached.wait()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        assert (request.checkout / STRAY_FILE).exists()  # a cancelled run settles nothing
        cut = False

        ended = await runner.enter(request)

        assert not ended
        assert not (request.checkout / STRAY_FILE).exists()
        assert not (request.checkout / CHECKED_FILE).exists()
        result = await runner.run_turn(request, exact_checks=checks)
        assert result.ending == "satisfied"
        assert (request.checkout / CHECKED_FILE).read_text() == RIGHT

    async def test_a_turn_whose_agent_never_gives_its_result_ends_failed_after_its_last_reply(
        self, runner: AgentRunner, request_for: RequestFor, replies: int
    ) -> None:
        request = request_for("endless")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "failed"
        assert result.result is None
        assert result.usage.prompts == replies


BLOCKED_REASON = "The repository holds no file this part realizes."
REFUSED_REASON = "The answer must be right."


class WorkEndingsContract:
    """What a runner of pieces of work on a session shows, beside `AgentRunnerContract`: the
    ways a piece of work ends that a turn of the old runners does not have.

    - `request_for("blocked")`: the agent says it cannot do the piece of work, giving
      `BLOCKED_REASON`;
    - `request_for("refused once")`: the agent first gives the result `{"answer": "wrong"}` and,
      once told why it is refused, `{"answer": "right"}`.

    `unavailable_runner` is a runner whose agent cannot be used, and `UNAVAILABLE` the reason it
    names: an adapter's test class sets it to the reason its unavailable agent raises.
    """

    UNAVAILABLE = "Sign in to the agent first."

    @pytest.fixture
    def runner(self) -> AgentRunner:
        raise NotImplementedError("override with a runner set up for these scenarios")

    @pytest.fixture
    def request_for(self) -> RequestFor:
        raise NotImplementedError("override with a factory: scenario -> TurnRequest")

    @pytest.fixture
    def unavailable_runner(self) -> AgentRunner:
        raise NotImplementedError("override with a runner whose agent cannot be used")

    async def test_a_piece_of_work_its_agent_blocks_ends_blocked_with_the_reason(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        result = await runner.run_turn(request_for("blocked"), exact_checks=checks_of_answer)

        assert result.ending == "blocked"
        assert result.feedback == BLOCKED_REASON

    async def test_a_result_the_rules_refuse_is_sent_back_with_the_reason(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        seen: list[JsonValue] = []

        async def rules(_checkout: Path, result: JsonValue) -> str | None:
            seen.append(result)
            return None if result == {"answer": RIGHT} else REFUSED_REASON

        request = replace(request_for("refused once"), result_rules=rules)

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert seen == [{"answer": WRONG}, {"answer": RIGHT}]
        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}
        assert result.feedback is None

    async def test_ready_raises_when_the_agent_is_unavailable(
        self, unavailable_runner: AgentRunner
    ) -> None:
        with pytest.raises(AgentUnavailable) as raised:
            await unavailable_runner.ready()

        assert raised.value.reason == self.UNAVAILABLE


OUTSIDE_FILE = "outside.txt"


class PiecesOfWorkContract:
    """What a runner of pieces of work on a coding agent's sessions shows (the design's section
    12), beside `WorkEndingsContract` (where `blocked` is). The agent's scenarios, by
    `request_for`:

    - `"pass"`, as in `AgentRunnerContract`;
    - `"one repair"`: the agent writes `answer.txt` holding `wrong`, submits `{"answer": "right"}`,
      is answered the checks' problem, writes `right` and submits again, in one prompt;
    - `"outside"`: the agent changes `outside.txt`, writes `answer.txt` holding `right` and
      submits `{"answer": "right"}`, and is answered that something was put back;
    - `"after accepted"`: the agent's submission of `right` is accepted, and it then writes
      something else into `answer.txt` before its prompt ends;
    - `"no progress"`: the agent writes `wrong` and submits `{"answer": "wrong"}` twice, and is
      told the second time that no further repair is taken;
    - `"cycle"`: the agent submits `wrong`, then `other`, then `wrong` again (each with the result
      `{"answer": "wrong"}`), and is told the third time that no further repair is taken;
    - `"hangs"`: the agent submits `wrong`, is answered the problem, and then never ends its
      prompt;
    - `"rate limited"`: its first prompt meets the agent's rate limit; its next one passes;
    - `"rate limited always"`: every prompt meets the rate limit;
    - `"asked twice"`: the agent submits `right` and is answered that MAGE is still checking,
      calls `check`, and submits again, which is accepted.

    The fixtures: `sessions_opened()` is how many sessions the runner's agent has opened;
    `stepped` the message ids the runner's steps ran for, in order; `past_the_tool_wait()` lets
    more than the runner's wait of a tool call pass, in the runner's own time. The runner's
    limit of a piece of work and its patience with a rate limit are its own settings.
    """

    @pytest.fixture
    def runner(self) -> AgentRunner:
        raise NotImplementedError("override with a runner set up for these scenarios")

    @pytest.fixture
    def request_for(self) -> RequestFor:
        raise NotImplementedError("override with a factory: scenario -> TurnRequest")

    @pytest.fixture
    def sessions_opened(self) -> Callable[[], int]:
        raise NotImplementedError("override with a count of the sessions the agent opened")

    @pytest.fixture
    def stepped(self) -> Sequence[str]:
        raise NotImplementedError("override with the message ids the runner's steps ran for")

    @pytest.fixture
    def past_the_tool_wait(self) -> Callable[[], Awaitable[None]]:
        raise NotImplementedError("override with a wait past the runner's wait of a tool call")

    async def test_one_repair_in_the_same_prompt_ends_satisfied(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        seen: list[str] = []

        async def checks(checkout: Path) -> str:
            seen.append(await checks_of_answer(checkout))
            return seen[-1]

        result = await runner.run_turn(request_for("one repair"), exact_checks=checks)

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}
        assert seen == ["1 problem", CLEAN]
        assert result.usage.prompts == 1

    async def test_a_write_outside_its_patterns_is_put_back(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = replace(request_for("outside"), writable=(f"/{CHECKED_FILE}",))
        (request.checkout / OUTSIDE_FILE).write_text("as it was")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert (request.checkout / OUTSIDE_FILE).read_text() == "as it was"
        assert (request.checkout / CHECKED_FILE).read_text() == RIGHT

    async def test_an_edit_after_accepted_is_put_back(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("after accepted")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert (request.checkout / CHECKED_FILE).read_text() == RIGHT

    async def test_a_submission_that_makes_no_progress_stops_the_work(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        seen: list[str] = []

        async def checks(checkout: Path) -> str:
            seen.append(await checks_of_answer(checkout))
            return seen[-1]

        result = await runner.run_turn(request_for("no progress"), exact_checks=checks)

        assert result.ending == "unsatisfied"
        assert result.result == {"answer": WRONG}
        assert result.feedback == "1 problem"
        assert len(seen) == 2
        assert result.usage.prompts == 1  # a stopped work is not reminded

    async def test_a_cycle_of_submissions_stops_the_work(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        seen: list[str] = []

        async def checks(checkout: Path) -> str:
            seen.append(f"1 problem: {CHECKED_FILE} holds {(checkout / CHECKED_FILE).read_text()}")
            return seen[-1]

        result = await runner.run_turn(request_for("cycle"), exact_checks=checks)

        assert result.ending == "unsatisfied"
        assert seen == [
            f"1 problem: {CHECKED_FILE} holds {text}" for text in (WRONG, "other", WRONG)
        ]
        assert result.feedback == seen[-1]

    async def test_the_time_limit_cancels_and_a_submission_in_hand_ends_unsatisfied(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        request = request_for("hangs")

        result = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert result.ending == "unsatisfied"
        assert result.result == {"answer": WRONG}
        assert (request.checkout / CHECKED_FILE).read_text() == WRONG

    async def test_a_rate_limit_is_waited_for_and_the_work_goes_on(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        result = await runner.run_turn(request_for("rate limited"), exact_checks=checks_of_answer)

        assert result.ending == "satisfied"
        assert result.result == {"answer": RIGHT}

    async def test_a_rate_limit_past_the_patience_raises(
        self, runner: AgentRunner, request_for: RequestFor
    ) -> None:
        with pytest.raises(AgentRateLimited):
            await runner.run_turn(request_for("rate limited always"), exact_checks=checks_of_answer)

    async def test_the_same_submission_asked_twice_gets_one_answer(
        self,
        runner: AgentRunner,
        request_for: RequestFor,
        past_the_tool_wait: Callable[[], Awaitable[None]],
    ) -> None:
        checked = 0
        release = asyncio.Event()

        async def checks(checkout: Path) -> str:
            nonlocal checked
            checked += 1
            await past_the_tool_wait()
            await release.wait()
            return await checks_of_answer(checkout)

        async def quick(_checkout: Path) -> str:
            release.set()
            return CLEAN

        request = replace(request_for("asked twice"), quick_checks=quick)

        result = await runner.run_turn(request, exact_checks=checks)

        assert result.ending == "satisfied"
        assert checked == 1

    async def test_a_finished_piece_of_work_entered_twice_opens_one_session(
        self, runner: AgentRunner, request_for: RequestFor, sessions_opened: Callable[[], int]
    ) -> None:
        request = request_for("pass")

        first = await runner.run_turn(request, exact_checks=checks_of_answer)
        second = await runner.run_turn(request, exact_checks=checks_of_answer)

        assert second == first
        assert sessions_opened() == 1

    async def test_a_work_left_open_ends_unsatisfied_with_what_was_stated_and_runs_no_step(
        self, runner: AgentRunner, request_for: RequestFor, stepped: Sequence[str]
    ) -> None:
        stated = f"{CHECKED_FILE} does not hold the answer yet"

        async def stating(_checkout: Path, not_kept: tuple[str, ...] = ()) -> Opened:
            del not_kept
            return Opened((stated,), ends=True)

        accepted = request_for("pass")
        left_open = replace(request_for("no progress"), open_obligations=stating)

        await runner.run_turn(accepted, exact_checks=checks_of_answer)
        result = await runner.run_turn(left_open, exact_checks=checks_of_answer)

        assert result.ending == "unsatisfied"
        assert result.result == {"answer": WRONG}
        assert result.feedback is not None
        assert stated in result.feedback
        assert list(stepped) == [accepted.message_id]  # a step runs for the accepted work alone
