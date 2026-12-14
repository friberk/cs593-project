"""The runner of a piece of work (`SessionRunner`) over `ScriptedSessions`, in virtual time
(`VirtualTime`): its slots, its limit, its waits for a rate limit, its reminders, its packet, and
what it closes whatever happens. The contracts it meets are in
`test_session_runner_contract.py`."""

import asyncio
import gc
import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from mage_core.agents import (
    AgentRateLimited,
    AgentUnavailable,
    CallSliceQuery,
    CheckoutText,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    OwedItemsQuery,
    TurnRequest,
    TurnResult,
    Usage,
)
from mage_core.errors import ToolFailed
from mage_core.json import JsonValue
from mage_core.testing.agents import a_request, checks_of_answer
from mage_infra.agents import image
from mage_infra.agents import record as records
from mage_infra.agents.packet import assemble
from mage_infra.agents.piece import (
    FIRST_WAIT_S,
    AcpAdditionalDirsSetting,
    Piece,
    RunnerSettings,
    additional_directories_for,
)
from mage_infra.agents.review import line
from mage_infra.agents.runner import SessionRunner, Step, steps_for
from mage_infra.agents.sessions import Asked, Prompted, ToolServer, Wanted
from mage_infra.agents.work import OVER, ReadSlice, WorkRegistry
from mage_infra.mcp.tools import READ_FAILED
from mage_infra.skills import packaged_skills_root
from mage_infra.testing.agent_script import Script, ask, end, fail, hang, submit, tool, write
from mage_infra.testing.agent_script import Step as ScriptStep
from mage_infra.testing.sessions import (
    SELF_CANCELLED,
    TOKEN_VARIABLE,
    ScriptedSession,
    ScriptedSessions,
    VirtualTime,
)
from pydantic import BaseModel, TypeAdapter

SERVER = "mage-work"
CODEX_NAMES = "mcp__{server}__{tool}"  # the codex profile's `tool_name`
RATE_LIMITED = "rate limit reached"
RIGHT: dict[str, JsonValue] = {"answer": "right"}
ANSWER = "answer.txt"
WITHIN = 5.0  # a test's own bound on real time, so that a runner that never ends fails


class Answer(BaseModel):
    answer: str


def a_server(token: str) -> ToolServer:
    return ToolServer(SERVER, ("mage", "mcp"), {TOKEN_VARIABLE: token})


def anything(
    request: TurnRequest, tools: ToolServer, *, edits: bool = True
) -> Callable[[Asked], bool]:
    """The permits of a test whose agent asks for nothing."""
    del request, tools, edits
    return lambda _asked: True


@dataclass
class Bench:
    runner: SessionRunner
    sessions: ScriptedSessions
    registry: WorkRegistry
    time: VirtualTime


def a_bench(
    script: Script,
    *,
    settings: RunnerSettings | None = None,
    steps: Sequence[Step] = (),
    tool_name: str = "{tool}",
    permits: Callable[..., Callable[[Asked], bool]] = anything,
    close_fails: str | None = None,
    cancel_fails: str | None = None,
) -> Bench:
    registry, time = WorkRegistry(), VirtualTime()
    sessions = ScriptedSessions(
        script,
        registry,
        rate_limit_marks=("rate limit",),
        close_fails=close_fails,
        cancel_fails=cancel_fails,
    )
    runner = SessionRunner(
        sessions,
        registry,
        settings or RunnerSettings(),
        tools=a_server,
        permits=permits,
        steps=steps,
        tool_name=tool_name,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )
    return Bench(runner, sessions, registry, time)


def a_piece(root: Path, message_id: str) -> TurnRequest:
    root.mkdir(parents=True, exist_ok=True)
    return replace(a_request(root, message_id=message_id), result_type=Answer)


def passes() -> list[ScriptStep]:
    """A prompt in which the agent writes the right answer, submits it and ends."""
    return [write(ANSWER, "right"), submit(RIGHT), end()]


async def run(
    bench: Bench,
    request: TurnRequest,
    *,
    exact_checks: ExactChecks = checks_of_answer,
    graph_evidence: CheckoutText | EvidenceQuery | None = None,
    owed_items: OwedItemsQuery | None = None,
    graph_context: GraphContextQuery | None = None,
    call_slice: CallSliceQuery | None = None,
) -> TurnResult:
    """The bench's runner on `request`, within `WITHIN` seconds of real time."""
    async with asyncio.timeout(WITHIN):
        return await bench.runner.run_turn(
            request,
            exact_checks=exact_checks,
            graph_evidence=graph_evidence,
            owed_items=owed_items,
            graph_context=graph_context,
            call_slice=call_slice,
        )


# --- slots and time ----------------------------------------------------------------------------


async def test_no_more_than_the_setting_run_at_once(tmp_path: Path) -> None:
    bench = a_bench(
        {f"piece-{n}": [[hang()]] for n in range(3)},
        settings=RunnerSettings(sessions_at_once=2),
    )
    pieces = [a_piece(tmp_path / str(n), f"piece-{n}") for n in range(3)]

    async with asyncio.timeout(WITHIN):
        results = await asyncio.gather(
            *(bench.runner.run_turn(p, exact_checks=checks_of_answer) for p in pieces)
        )

    assert [r.ending for r in results] == ["failed"] * 3  # each cut at its limit
    assert len(bench.sessions.opened) == 3
    assert bench.sessions.most_at_once == 2


async def test_waiting_for_a_slot_is_not_in_the_limit(tmp_path: Path) -> None:
    bench = a_bench(
        {"first": [[hang()]], "second": [passes()]},
        settings=RunnerSettings(sessions_at_once=1),
    )

    async with asyncio.timeout(WITHIN):
        first, second = await asyncio.gather(
            bench.runner.run_turn(a_piece(tmp_path / "1", "first"), exact_checks=checks_of_answer),
            bench.runner.run_turn(a_piece(tmp_path / "2", "second"), exact_checks=checks_of_answer),
        )

    assert bench.sessions.most_at_once == 1  # the second waited for the first's whole limit
    assert first.ending == "failed"
    assert second.ending == "satisfied"


async def test_waiting_for_a_rate_limit_is_not_in_the_limit(tmp_path: Path) -> None:
    # 10 + 20 + 40 + 80 + 160 + 300 + 300 s of waits, longer than the limit of 600 s
    bench = a_bench({"limited": [*[[fail(RATE_LIMITED)]] * 7, passes()]})

    result = await run(bench, a_piece(tmp_path, "limited"))

    assert bench.time.clock() > RunnerSettings().work_limit_s
    assert result.ending == "satisfied"


async def test_the_first_rate_limit_is_kept_in_the_record_at_once(tmp_path: Path) -> None:
    bench = a_bench({"limited": [[fail(RATE_LIMITED)]] * 30})
    request = a_piece(tmp_path, "limited")
    first = bench.time.now()

    with pytest.raises(AgentRateLimited):  # the piece of work records no ending
        await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert saved.rate_limited_at == first


async def test_a_rate_limit_after_accepted_ends_the_prompt_and_waits_for_nothing(
    tmp_path: Path,
) -> None:
    accepted = [write(ANSWER, "right"), submit(RIGHT), fail(RATE_LIMITED)]
    bench = a_bench({"late": [accepted, *[[fail(RATE_LIMITED)]] * 30]})

    result = await run(bench, a_piece(tmp_path, "late"))

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened[0].prompts) == 1
    assert result.usage.prompts == 1  # the prompt the rate limit cut short
    assert bench.time.clock() < FIRST_WAIT_S  # no wait


async def test_a_rate_limit_while_a_check_runs_waits_for_the_check_and_sends_nothing_again(
    tmp_path: Path,
) -> None:
    checking = [write(ANSWER, "right"), submit(RIGHT, expect="still checking"), fail(RATE_LIMITED)]
    bench = a_bench({"busy": [checking, passes()]})

    result = await run(bench, a_piece(tmp_path, "busy"), exact_checks=held_past_the_prompt(bench))

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened[0].prompts) == 1  # the packet is not sent again


async def test_the_patience_starts_again_once_a_prompt_is_answered(tmp_path: Path) -> None:
    patience = RunnerSettings().rate_limit_patience_s

    async def much_later(piece: Piece) -> None:
        bench.time.advance(patience + 100)
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")
        await piece.work.settle()

    script = [[fail(RATE_LIMITED)], passes(), [fail(RATE_LIMITED)], passes()]
    bench = a_bench({"twice": script}, steps=(much_later,))
    request = a_piece(tmp_path, "twice")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened[0].prompts) == 4
    assert bench.time.clock() >= patience + 100 + 2 * FIRST_WAIT_S  # it waited both times
    saved = records.read(request)
    assert saved is not None
    assert saved.rate_limited_at is None  # cleared once the prompt after the wait was answered


async def test_the_patience_goes_on_after_a_restart(tmp_path: Path) -> None:
    bench = a_bench({"limited": [[fail(RATE_LIMITED)]] * 30})
    request = a_piece(tmp_path, "limited")
    patience = RunnerSettings().rate_limit_patience_s
    earlier = records.Record(
        request.message_id, request.thread_id, rate_limited_at=bench.time.now() - patience + 100
    )
    records.save(request, earlier)  # an engine stopped while it waited for the rate limit

    with pytest.raises(AgentRateLimited) as raised:
        await run(bench, request)

    assert bench.time.clock() == 100  # 10 + 20 + 40 + 30 s: what was left of the patience
    assert raised.value.waited_s >= patience


async def test_a_piece_entered_again_with_a_half_written_record_starts_as_one_with_none(
    tmp_path: Path,
) -> None:
    bench = a_bench({"cut": [passes()]})
    request = a_piece(tmp_path, "cut")
    path = request.run_dir / records.name_of(request.message_id)
    path.parent.mkdir(parents=True)
    path.write_text('{"message_id": "cut", "thread_')  # an engine killed while it saved

    result = await run(bench, request)

    assert result.ending == "satisfied"
    assert records.read(request) is not None


async def test_a_prompt_that_goes_on_after_accepted_is_cancelled_once_settled(
    tmp_path: Path,
) -> None:
    bench = a_bench({"lingers": [[write(ANSWER, "right"), submit(RIGHT), hang()]]})

    result = await run(bench, a_piece(tmp_path, "lingers"))

    assert result.ending == "satisfied"
    settings = RunnerSettings()
    assert settings.settle_s <= bench.time.clock() <= 2 * settings.settle_s


CANCEL_FAILED = "the agent's own words, as the cancel failed"


async def test_an_accepted_piece_whose_cancel_fails_ends_satisfied(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The answer was in: the receipt stands, whatever became of the prompt it was cancelled in."""
    bench = a_bench(
        {"lingers": [[write(ANSWER, "right"), submit(RIGHT), hang()]]}, cancel_fails=CANCEL_FAILED
    )

    with caplog.at_level(logging.WARNING, logger="mage_infra.agents.piece"):
        result = await run(bench, a_piece(tmp_path, "lingers"))

    assert result.ending == "satisfied"
    assert bench.sessions.opened[0].calls == ["cancel", "close"]
    assert "AgentUnavailable" in caplog.text
    assert "own words" not in caplog.text


async def test_a_piece_at_its_limit_whose_cancel_fails_raises(tmp_path: Path) -> None:
    bench = a_bench({"stuck": [[hang()]]}, cancel_fails=CANCEL_FAILED)

    with pytest.raises(AgentUnavailable):
        await run(bench, a_piece(tmp_path, "stuck"))

    assert bench.sessions.opened[0].calls == ["cancel", "close"]


async def test_a_record_keeps_when_its_piece_started_and_ended_in_wall_clock_seconds(
    tmp_path: Path,
) -> None:
    bench = a_bench({"limited": [[fail(RATE_LIMITED)], passes()]})  # a wait of 10 s between
    request = a_piece(tmp_path, "limited")
    started = bench.time.now()

    await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert (saved.started_at, saved.ended_at) == (started, bench.time.now())
    assert saved.ended_at is not None
    assert saved.ended_at > started


async def test_a_piece_an_error_ended_keeps_when_it_ended(tmp_path: Path) -> None:
    bench = a_bench({"failing": [[fail("ConnectionError: the agent's own words")]]})
    request = a_piece(tmp_path, "failing")

    with pytest.raises(Exception, match="own words"):
        await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert saved.ended_at == bench.time.now()


async def test_a_piece_the_agent_cannot_do_keeps_why_in_its_record(tmp_path: Path) -> None:
    bench = a_bench({"stuck": [[hang()]]}, cancel_fails=CANCEL_FAILED)
    request = a_piece(tmp_path, "stuck")

    with pytest.raises(AgentUnavailable):
        await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert saved.result is None
    assert saved.error == f"AgentUnavailable: {CANCEL_FAILED}"


async def test_any_other_error_that_ends_a_piece_is_kept_by_its_class_alone(
    tmp_path: Path,
) -> None:
    """A prompt's own error may quote the agent, so only its class is kept."""
    bench = a_bench({"failing": [[fail("ConnectionError: the agent's own words")]]})
    request = a_piece(tmp_path, "failing")

    with pytest.raises(Exception, match="own words"):
        await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert saved.error == "PromptFailed"


async def test_a_cancel_that_fails_leaves_no_error_of_its_prompt_unread(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The prompt fails with the cancel: its error is read, so that asyncio does not log it as
    lost once its task is gone."""
    bench = a_bench({"stuck": [[hang()]]}, cancel_fails=CANCEL_FAILED)

    with caplog.at_level(logging.ERROR, logger="asyncio"):
        with pytest.raises(AgentUnavailable):
            await run(bench, a_piece(tmp_path, "stuck"))
        gc.collect()

    assert "never retrieved" not in caplog.text


async def test_work_limit_kind_specification_uses_spec_work_limit(
    tmp_path: Path,
) -> None:
    from mage_core.agents import CheckedVerdict

    async def verdicts(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return (CheckedVerdict("InvoiceOnce", "Billing.cfg", "holds"),)

    bench = a_bench({"spec": [[hang()]]})
    request = replace(a_piece(tmp_path, "spec"), work_limit_kind="specification")

    result = await bench.runner.run_turn(
        request, exact_checks=checks_of_answer, spec_verdicts=verdicts
    )

    assert result.ending == "failed"
    settings = RunnerSettings()
    assert settings.spec_work_limit_s <= bench.time.clock() < settings.spec_work_limit_s + 1
    assert bench.sessions.opened[0].calls == ["cancel", "close"]


async def test_work_limit_kind_standard_uses_standard_work_limit_s(tmp_path: Path) -> None:
    bench = a_bench({"std": [[hang()]]})
    request = replace(a_piece(tmp_path, "std"), work_limit_kind="standard")

    result = await bench.runner.run_turn(request, exact_checks=checks_of_answer)

    assert result.ending == "failed"
    settings = RunnerSettings()
    assert settings.work_limit_s <= bench.time.clock() < settings.work_limit_s + 1
    assert settings.work_limit_s < settings.spec_work_limit_s
    assert bench.sessions.opened[0].calls == ["cancel", "close"]


# --- prompts -----------------------------------------------------------------------------------


async def test_a_prompt_that_ends_with_nothing_is_reminded_once(tmp_path: Path) -> None:
    bench = a_bench({"idle": [[write(ANSWER, "right"), end()], [end()]]}, tool_name=CODEX_NAMES)

    result = await run(bench, a_piece(tmp_path, "idle"))

    assert result.ending == "failed"
    (session,) = bench.sessions.opened
    _packet, reminder = session.prompts
    assert reminder.startswith("Piece of work: idle\n")
    assert "call `mcp__mage-work__submit` with your result" in reminder
    assert "call `mcp__mage-work__blocked`" in reminder
    assert result.usage.prompts == 2


def held_past_the_prompt(bench: Bench, *, for_s: float = 1.0) -> ExactChecks:
    """Exact checks whose first run outlasts the wait of `submit`, holds until the session's
    prompt has ended, and then goes on for `for_s` more of the bench's time (a sleep, which lets
    every other task run first: the check still runs when the runner looks at the work); every
    later run answers at once."""
    runs = 0

    async def checks(checkout: Path) -> str:
        nonlocal runs
        runs += 1
        if runs == 1:
            bench.time.advance(RunnerSettings().tool_wait_s + 1)
            await bench.sessions.opened[0].ended.wait()
            if for_s:
                await bench.time.sleep(for_s)
        return await checks_of_answer(checkout)

    return checks


async def test_a_check_that_ends_clean_after_the_prompt_is_waited_for_with_no_reminder(
    tmp_path: Path,
) -> None:
    bench = a_bench(
        {
            "waited": [
                [write(ANSWER, "right"), submit(RIGHT, expect="still checking"), end()],
                [end()],
            ]
        }
    )

    result = await run(bench, a_piece(tmp_path, "waited"), exact_checks=held_past_the_prompt(bench))

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened[0].prompts) == 1
    assert result.usage.prompts == 1


async def test_a_check_that_finds_problems_after_the_prompt_is_told_to_the_agent(
    tmp_path: Path,
) -> None:
    bench = a_bench(
        {
            "told": [
                [write(ANSWER, "wrong"), submit(RIGHT, expect="still checking"), end()],
                passes(),
            ]
        }
    )

    result = await run(bench, a_piece(tmp_path, "told"), exact_checks=held_past_the_prompt(bench))

    assert result.ending == "satisfied"
    _packet, told = bench.sessions.opened[0].prompts
    assert told.startswith("Piece of work: told\n\nMAGE has checked what you submitted:\n\n")
    assert "1 problem" in told
    assert result.usage.prompts == 2


async def test_a_check_that_ended_before_the_runner_looked_is_told_all_the_same(
    tmp_path: Path,
) -> None:
    bench = a_bench(
        {
            "late": [
                [write(ANSWER, "wrong"), submit(RIGHT, expect="still checking"), end()],
                passes(),
            ]
        }
    )

    result = await run(
        bench, a_piece(tmp_path, "late"), exact_checks=held_past_the_prompt(bench, for_s=0.0)
    )

    assert result.ending == "satisfied"
    _packet, told = bench.sessions.opened[0].prompts
    assert told.startswith("Piece of work: late\n\nMAGE has checked what you submitted:\n\n")


async def test_the_limit_passing_while_the_runner_waits_for_a_check_stops_the_work(
    tmp_path: Path,
) -> None:
    async def never(_checkout: Path) -> str:
        bench.time.advance(RunnerSettings().tool_wait_s + 1)
        await asyncio.Event().wait()
        return "0 problems"

    bench = a_bench(
        {
            "outlasted": [
                [write(ANSWER, "right"), submit(RIGHT, expect="still checking"), end()],
                [end()],
            ]
        }
    )

    result = await run(bench, a_piece(tmp_path, "outlasted"), exact_checks=never)

    assert result.ending == "unsatisfied"
    assert len(bench.sessions.opened[0].prompts) == 1
    limit = RunnerSettings().work_limit_s
    assert limit <= bench.time.clock() < limit + 1


async def test_the_wait_for_a_check_counts_towards_the_limit(tmp_path: Path) -> None:
    bench = a_bench(
        {
            "slow": [
                [write(ANSWER, "wrong"), submit(RIGHT, expect="still checking"), end()],
                [hang()],
            ]
        }
    )

    result = await run(
        bench, a_piece(tmp_path, "slow"), exact_checks=held_past_the_prompt(bench, for_s=500.0)
    )

    assert result.ending == "unsatisfied"
    assert len(bench.sessions.opened[0].prompts) == 2  # the problems found were told
    limit = RunnerSettings().work_limit_s
    assert limit <= bench.time.clock() < limit + 1


async def test_a_steps_prompt_that_ends_working_in_a_later_phase_is_not_reminded(
    tmp_path: Path,
) -> None:
    async def revising(piece: Piece) -> None:
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")
        await piece.work.settle()

    bench = a_bench({"unrevised": [passes(), [end()], [end()]]}, steps=(revising,))

    result = await run(bench, a_piece(tmp_path, "unrevised"))

    assert result.ending == "satisfied"
    assert len(bench.sessions.opened[0].prompts) == 2


async def test_a_prompt_is_not_sent_once_the_limit_is_used(tmp_path: Path) -> None:
    async def revising_twice(piece: Piece) -> None:
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")  # it hangs until the limit
        await piece.prompt("Revise it again.")
        await piece.work.settle()

    bench = a_bench({"used": [passes(), [hang()], passes()]}, steps=(revising_twice,))

    result = await run(bench, a_piece(tmp_path, "used"))

    assert result.ending == "satisfied"  # the receipt stands
    assert len(bench.sessions.opened[0].prompts) == 2


async def test_a_prompt_cancelled_on_its_own_is_not_the_runs_cancellation(
    tmp_path: Path,
) -> None:
    bench = a_bench({"cut": [[write(ANSWER, "right"), submit(RIGHT), fail(SELF_CANCELLED)]]})

    result = await run(bench, a_piece(tmp_path, "cut"))

    assert result.ending == "satisfied"
    assert result.usage.prompts == 1


async def test_the_header_names_the_tools_as_the_agent_does(tmp_path: Path) -> None:
    bench = a_bench({"named": [passes()]}, tool_name=CODEX_NAMES)
    request = a_piece(tmp_path, "named")

    await run(bench, request)

    first = bench.sessions.opened[0].prompts[0]
    assert first.startswith("Piece of work: named\n")
    for name in ("check", "evidence", "read", "notes", "submit", "blocked"):
        assert f"`mcp__mage-work__{name}`" in first
    assert (
        "`mcp__mage-work__submit` runs the checks; you need not call `mcp__mage-work__check` first."
    ) in first
    assert str(request.checkout) in first
    assert str(request.repository) in first
    assert json.dumps(TypeAdapter(Answer).json_schema()) in first


async def test_the_packet_holds_what_assemble_built(tmp_path: Path) -> None:
    async def evidence(_checkout: Path) -> str:
        return "What crosses the part's boundary: Stock::Stock, 2 relations (calls)."

    request = replace(
        a_piece(tmp_path, "packed"), message="Model the shop.", instructions="You write SysML."
    )
    (request.checkout / "Shop.sysml").write_text("part def Shop;\n")
    bench = a_bench({"packed": [passes()]})
    context = await assemble(request, evidence)  # the checkout as the run finds it

    await run(bench, request, graph_evidence=evidence)

    first = bench.sessions.opened[0].prompts[0]
    assert first.index("## Where things are") < first.index(context.human)  # the header first
    assert first.index(context.human) < first.index(context.system)
    saved = records.read(request)
    assert saved is not None
    assert saved.context_characters == context.characters


async def test_a_step_prompts_the_same_session_and_its_prompts_are_counted(
    tmp_path: Path,
) -> None:
    async def revising(piece: Piece) -> None:
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")
        await piece.work.settle()

    bench = a_bench({"revised": [passes(), passes()]}, steps=(revising,))

    result = await run(bench, a_piece(tmp_path, "revised"))

    assert result.ending == "satisfied"
    (session,) = bench.sessions.opened
    assert session.prompts[1] == "Piece of work: revised\n\nRevise what you wrote."
    assert result.usage == Usage(prompts=2, tool_calls=2, unreported_prompts=2)
    assert result.usage.prompts == 2


async def test_a_prompt_that_reported_nothing_makes_the_pieces_usage_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first prompt gives its tokens; the step's prompt (a cancelled or rate-limited one
    looks the same) gives none: the sum of tokens is the piece's, short of what it used."""
    reported = iter((Usage(prompts=1, tokens=100, cached_tokens=60, output_tokens=10), Usage()))
    original = ScriptedSession.prompt

    async def prompt(self: ScriptedSession, text: str) -> Prompted:
        answered = await original(self, text)
        return replace(answered, usage=replace(next(reported), tool_calls=1))

    monkeypatch.setattr(ScriptedSession, "prompt", prompt)

    async def revising(piece: Piece) -> None:
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")
        await piece.work.settle()

    bench = a_bench({"partial": [passes(), passes()]}, steps=(revising,))

    result = await run(bench, a_piece(tmp_path, "partial"))

    assert result.usage == Usage(
        prompts=2,
        tool_calls=2,
        tokens=100,
        cached_tokens=60,
        output_tokens=10,
        unreported_prompts=1,
    )


async def test_what_a_step_kept_of_the_review_is_among_the_objections(tmp_path: Path) -> None:
    objection: dict[str, JsonValue] = {
        "kind": "missing",
        "file": "/Shop.sysml",
        "element": "Shop::Till",
        "observed": "The till's drawer is not modelled.",
        "proposed": "",
        "path": "",
        "quote": "",
        "outcome": "open",
    }

    async def reviewing(piece: Piece) -> None:
        piece.record.reviewed = {"verdict": "needs_revision", "objections": []}
        piece.record.objections.append(objection)

    bench = a_bench({"reviewed": [passes()]}, steps=(reviewing,))

    result = await run(bench, a_piece(tmp_path, "reviewed"))

    assert result.objections == (line(objection),)


async def test_the_session_is_opened_in_the_checkout_with_the_writers_wants_and_permits(
    tmp_path: Path,
) -> None:
    given: list[tuple[TurnRequest, ToolServer, bool]] = []
    asked: list[Asked] = []

    def permits(
        request: TurnRequest, tools: ToolServer, *, edits: bool = True
    ) -> Callable[[Asked], bool]:
        given.append((request, tools, edits))

        def permit(request_: Asked) -> bool:
            asked.append(request_)
            return request_.kind != "execute"

        return permit

    writer = Wanted(model="large", effort="high")
    bench = a_bench(
        {"asks": [[ask("shell", "ls", expect="refused"), *passes()]]},
        settings=RunnerSettings(writer=writer),
        permits=permits,
    )
    request = a_piece(tmp_path, "asks")

    await run(bench, request)

    (session,) = bench.sessions.opened
    assert (session.cwd, session.wanted) == (request.checkout, writer)
    assert given == [(request, session.tools, True)]
    assert [a.kind for a in asked] == ["execute"]


async def test_the_writer_is_told_that_a_reviewers_tool_does_not_exist(tmp_path: Path) -> None:
    told = tool("objections", verdict="pass", objections=[], expect="There is no tool")
    bench = a_bench({"strays": [[told, *passes()]]})

    result = await run(bench, a_piece(tmp_path, "strays"))

    assert result.ending == "satisfied"


async def test_ready_asks_the_agent_for_the_writer_and_the_reviewer() -> None:
    writer, reviewer = Wanted(model="large"), Wanted(model="small", mode="read-only")
    bench = a_bench({}, settings=RunnerSettings(writer=writer, reviewer=reviewer))

    await bench.runner.ready()

    assert bench.sessions.wanted == (writer, reviewer)


# --- what is closed whatever happens -------------------------------------------------------------


async def test_the_session_and_the_token_are_closed_when_a_step_raises(tmp_path: Path) -> None:
    async def breaking(_piece: Piece) -> None:
        raise RuntimeError("the step broke")

    bench = a_bench({"broken": [passes()]}, steps=(breaking,))
    request = a_piece(tmp_path, "broken")

    with pytest.raises(RuntimeError, match="the step broke"):
        await run(bench, request)

    (session,) = bench.sessions.opened
    assert session.closed
    found = bench.registry.find(session.tools.env[TOKEN_VARIABLE])
    assert found is not None
    assert await found[0].read([ReadSlice(ANSWER)]) == OVER
    saved = records.read(request)
    assert saved is not None
    assert saved.result is None


async def test_the_token_is_closed_when_its_session_cannot_be_opened(tmp_path: Path) -> None:
    registry, time = WorkRegistry(), VirtualTime()
    tokens: list[str] = []

    def failing(token: str) -> ToolServer:
        tokens.append(token)
        raise RuntimeError("no tool server")

    runner = SessionRunner(
        ScriptedSessions({}, registry),
        registry,
        RunnerSettings(),
        tools=failing,
        permits=anything,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )

    with pytest.raises(RuntimeError, match="no tool server"):
        await runner.run_turn(a_piece(tmp_path, "unserved"), exact_checks=checks_of_answer)

    (token,) = tokens
    found = registry.find(token)
    assert found is not None
    assert await found[0].read([ReadSlice(ANSWER)]) == OVER


async def test_an_ending_is_kept_when_the_session_fails_to_close(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bench = a_bench({"kept": [passes()]}, close_fails="the agent's process is gone")
    request = a_piece(tmp_path, "kept")

    with caplog.at_level(logging.WARNING, logger="mage_infra.agents.runner"):
        result = await run(bench, request)

    assert result.ending == "satisfied"
    saved = records.read(request)
    assert saved is not None
    assert saved.result is not None
    assert bench.sessions.opened[0].closed
    assert "the agent's process is gone" in caplog.text


UNREADABLE = "unreadable.txt"


async def test_a_piece_failed_by_its_submit_keeps_the_reason_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    take = image.take

    def taking(checkout: Path) -> image.Image:
        if (checkout / UNREADABLE).exists():  # as the file system answers a file it may not read
            raise PermissionError(13, "Permission denied")
        return take(checkout)

    monkeypatch.setattr(image, "take", taking)
    bench = a_bench({"failing": [[write(UNREADABLE, "x"), submit(RIGHT, expect=READ_FAILED)]]})
    request = a_piece(tmp_path, "failing")

    with pytest.raises(ToolFailed):
        await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert saved.error is not None
    assert saved.error.startswith("ToolFailed: ")
    assert "errno 13" in saved.error


async def test_a_cancelled_run_closes_its_session_and_records_no_ending(tmp_path: Path) -> None:
    reached = asyncio.Event()

    async def quick(_checkout: Path) -> str:
        reached.set()
        return "0 problems"

    bench = a_bench({"cut": [[write(ANSWER, "right"), tool("check"), hang()]]})
    request = replace(a_piece(tmp_path, "cut"), quick_checks=quick)

    cut = asyncio.create_task(run(bench, request))
    await reached.wait()
    cut.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cut

    (session,) = bench.sessions.opened
    assert session.calls == ["cancel", "close"]  # its prompt cancelled first
    found = bench.registry.find(session.tools.env[TOKEN_VARIABLE])
    assert found is not None
    assert await found[0].read([ReadSlice(ANSWER)]) == OVER
    saved = records.read(request)
    assert saved is not None
    assert saved.result is None
    assert (request.checkout / ANSWER).read_text() == "right"  # nothing was settled


async def test_runner_records_tool_calls_caps_hit_presented_and_seen_files(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, "piece")
    (request.repository / "services").mkdir(parents=True, exist_ok=True)
    big_py = request.repository / "services" / "big.py"
    small_py = request.repository / "services" / "small.py"
    native_py = request.repository / "services" / "native.py"
    big_py.write_text("def big():\n    return 0\n")
    small_py.write_text("def ok():\n    return 1\n")
    native_py.write_text("def nat():\n    return 2\n")
    request.graph_file.parent.mkdir(parents=True, exist_ok=True)
    request.graph_file.with_name("digests.json").write_text(
        json.dumps(
            {
                "services/big.py": hashlib.sha256(big_py.read_bytes()).hexdigest(),
                "services/small.py": hashlib.sha256(small_py.read_bytes()).hexdigest(),
                "services/native.py": hashlib.sha256(native_py.read_bytes()).hexdigest(),
            }
        ),
        encoding="utf-8",
    )
    bench = a_bench(
        {
            "piece": [
                [
                    tool("check"),
                    tool("evidence"),
                    tool("read", requests=[{"path": "services/small.py"}]),
                    ask("read", str(native_py), expect="allowed"),
                    tool("notes", text="Notes."),
                    write(ANSWER, "right"),
                    submit(RIGHT),
                    end(),
                ]
            ]
        }
    )
    request = replace(
        request,
        kept=frozenset({"services/big.py", "services/small.py", "services/native.py"}),
        code_files=("services/big.py", "services/small.py", "services/native.py"),
        evidence_caps=(("MAX_FOLDER_PAIRS", 1),),
    )

    result = await run(bench, request)

    assert result.ending == "satisfied"
    saved = records.read(request)
    assert saved is not None
    assert saved.tool_calls == {
        "check": 1,
        "evidence": 1,
        "read": 1,
        "notes": 1,
        "submit": 1,
    }
    assert saved.caps_hit == {"MAX_FOLDER_PAIRS": 1}
    assert saved.presented_files == ["services/big.py", "services/small.py", "services/native.py"]
    assert saved.seen_files == ["services/small.py", "services/native.py"]
    raw_json = json.loads(
        (request.run_dir / records.name_of(request.message_id)).read_text("utf-8")
    )
    for removed in ("omitted", "left_out", "code_dropped"):
        assert removed not in raw_json


async def test_runner_forwards_wave2_work_queries_and_records_tool_calls(tmp_path: Path) -> None:
    seen: list[tuple[str, object]] = []

    async def evidence(_checkout: Path, *, section: str | None = None) -> str:
        seen.append(("evidence", section))
        return f"ev:{section}"

    async def owed(
        _checkout: Path,
        *,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        example_offset: int = 0,
        example_limit: int | None = None,
    ) -> str:
        seen.append(("owed_items", (category, limit, cursor, example_offset, example_limit)))
        return '{"status":"ok"}'

    async def context(target: str, **_kwargs: object) -> str:
        seen.append(("graph_context", target))
        return f"ctx:{target}"

    async def slc(entry_symbol: str, **_kwargs: object) -> str:
        seen.append(("call_slice", entry_symbol))
        return f"slice:{entry_symbol}"

    bench = a_bench(
        {
            "wave2": [
                [
                    tool("evidence", section="boundary", expect="ev:boundary"),
                    tool("owed_items", category="spec", limit=5, expect='"status":"ok"'),
                    tool("graph_context", target="services/a.py", expect="ctx:services/a.py"),
                    tool("call_slice", entry_symbol="run", expect="slice:run"),
                    write(ANSWER, "right"),
                    submit(RIGHT),
                    end(),
                ]
            ]
        }
    )
    request = a_piece(tmp_path, "wave2")

    result = await run(
        bench,
        request,
        graph_evidence=evidence,
        owed_items=owed,
        graph_context=context,
        call_slice=slc,
    )

    assert result.ending == "satisfied"
    assert seen == [
        ("evidence", None),  # packet assemble
        ("evidence", "boundary"),
        ("owed_items", ("spec", 5, None, 0, None)),
        ("graph_context", "services/a.py"),
        ("call_slice", "run"),
    ]
    saved = records.read(request)
    assert saved is not None
    assert saved.tool_calls == {
        "evidence": 1,
        "owed_items": 1,
        "graph_context": 1,
        "call_slice": 1,
        "submit": 1,
    }


def _reviewed_bench(
    script: Script,
    *,
    settings: RunnerSettings,
    supports_additional_directories: bool = True,
) -> Bench:
    registry, time = WorkRegistry(), VirtualTime()
    sessions = ScriptedSessions(
        script,
        registry,
        rate_limit_marks=("rate limit",),
        supports_additional_directories=supports_additional_directories,
    )
    runner = SessionRunner(
        sessions,
        registry,
        settings,
        tools=a_server,
        permits=anything,
        steps=steps_for(settings, sessions, registry, a_server, anything, "read-only"),
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )
    return Bench(runner, sessions, registry, time)


@pytest.mark.parametrize(
    ("acp_additional_dirs", "supports", "skills", "expected_skills"),
    [
        ("off", True, ("mage-spec-generation",), False),
        ("packaged", False, ("mage-spec-generation",), False),
        ("packaged", True, (), False),
        ("packaged", True, ("mage-spec-generation", "mage-code-analysis"), True),
    ],
    ids=[
        "off-default-never-forwards",
        "packaged-unsupported-never-forwards",
        "packaged-supported-empty-skills-never-forwards",
        "packaged-supported-with-skills-forwards-packaged-only",
    ],
)
async def test_acp_additional_dirs_writer_and_reviewer_gating(
    tmp_path: Path,
    acp_additional_dirs: AcpAdditionalDirsSetting,
    supports: bool,
    skills: tuple[str, ...],
    expected_skills: bool,
) -> None:
    review_ok = [tool("objections", verdict="satisfied", objections=[], expect="Recorded"), end()]
    assert RunnerSettings().review == "behavior-specification"
    assert "second_look" not in RunnerSettings.__dataclass_fields__
    settings = RunnerSettings(
        review="all",
        acp_additional_dirs=acp_additional_dirs,
    )
    bench = _reviewed_bench(
        {"piece": [passes()], "piece#review": [review_ok]},
        settings=settings,
        supports_additional_directories=supports,
    )
    request = replace(a_piece(tmp_path, "piece"), skills=skills)

    await bench.runner.ready()
    assert bench.sessions.opened == []

    await run(bench, request)

    writer, reviewer = bench.sessions.opened
    expected = (packaged_skills_root().resolve(),) if expected_skills else ()
    assert writer.additional_directories == expected
    assert reviewer.additional_directories == expected
    for session in (writer, reviewer):
        assert request.repository not in session.additional_directories
        assert request.repository.resolve() not in session.additional_directories


def test_additional_directories_for_defaults_off_and_never_includes_repository(
    tmp_path: Path,
) -> None:
    assert RunnerSettings().acp_additional_dirs == "off"
    request = replace(a_piece(tmp_path, "p"), skills=("mage-spec-generation",))
    assert additional_directories_for(request, RunnerSettings()) == ()
    packaged = RunnerSettings(acp_additional_dirs="packaged")
    assert additional_directories_for(request, packaged) == (packaged_skills_root().resolve(),)
    assert additional_directories_for(replace(request, skills=()), packaged) == ()


@pytest.mark.parametrize(
    ("first", "second", "expected_fresh", "expected_unreported"),
    [
        (Usage(prompts=1), Usage(prompts=1), None, 2),
        (Usage(prompts=1), Usage(prompts=1, fresh_input_tokens=0), 0, 1),
        (Usage(prompts=1, fresh_input_tokens=0), Usage(prompts=1), 0, 1),
        (Usage(prompts=1, fresh_input_tokens=5), Usage(prompts=1, fresh_input_tokens=0), 5, 0),
        (Usage(prompts=1, fresh_input_tokens=5), Usage(prompts=1, fresh_input_tokens=3), 8, 0),
    ],
)
async def test_piece_usage_accumulates_fresh_input_tokens_preserving_none_vs_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    first: Usage,
    second: Usage,
    expected_fresh: int | None,
    expected_unreported: int,
) -> None:
    reported = iter((first, second))
    original = ScriptedSession.prompt

    async def prompt(self: ScriptedSession, text: str) -> Prompted:
        answered = await original(self, text)
        return replace(answered, usage=replace(next(reported), tool_calls=1))

    monkeypatch.setattr(ScriptedSession, "prompt", prompt)

    async def revising(piece: Piece) -> None:
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")
        await piece.work.settle()

    bench = a_bench({"accum": [passes(), passes()]}, steps=(revising,))
    request = a_piece(tmp_path, "accum")

    result = await run(bench, request)

    assert result.usage.fresh_input_tokens == expected_fresh
    if expected_fresh is None:
        assert result.usage.fresh_input_tokens is None
    else:
        assert result.usage.fresh_input_tokens is not None
    assert result.usage.unreported_prompts == expected_unreported


async def test_runner_records_writer_usage_with_none_reviewer_usage_when_no_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported = iter(
        (
            Usage(prompts=1, tokens=100, cached_tokens=60, output_tokens=10, fresh_input_tokens=0),
            Usage(
                prompts=1,
                tokens=50,
                cached_tokens=None,
                output_tokens=5,
                fresh_input_tokens=None,
            ),
        )
    )
    original = ScriptedSession.prompt

    async def prompt(self: ScriptedSession, text: str) -> Prompted:
        answered = await original(self, text)
        return replace(answered, usage=replace(next(reported), tool_calls=1))

    monkeypatch.setattr(ScriptedSession, "prompt", prompt)

    async def revising(piece: Piece) -> None:
        piece.work.begin("revision")
        await piece.prompt("Revise what you wrote.")
        await piece.work.settle()

    bench = a_bench({"writer_only": [passes(), passes()]}, steps=(revising,))
    request = a_piece(tmp_path, "writer_only")

    result = await run(bench, request)

    assert result.usage == Usage(
        prompts=2,
        tool_calls=2,
        tokens=150,
        cached_tokens=60,
        output_tokens=15,
        unreported_prompts=0,
        fresh_input_tokens=0,
    )
    saved = records.read(request)
    assert saved is not None
    assert saved.reviewer_usage is None
    assert saved.writer_usage == {
        "prompts": 2,
        "tool_calls": 2,
        "tokens": 150,
        "cached_tokens": 60,
        "output_tokens": 15,
        "unreported_prompts": 0,
        "fresh_input_tokens": 0,
    }


async def test_runner_records_queue_wait_ms_when_waiting_for_slot(tmp_path: Path) -> None:
    bench = a_bench(
        {"first": [[hang()]], "second": [passes()]},
        settings=RunnerSettings(sessions_at_once=1),
    )
    first_req = a_piece(tmp_path / "1", "first")
    second_req = a_piece(tmp_path / "2", "second")

    async with asyncio.timeout(WITHIN):
        await asyncio.gather(
            bench.runner.run_turn(first_req, exact_checks=checks_of_answer),
            bench.runner.run_turn(second_req, exact_checks=checks_of_answer),
        )

    first_saved = records.read(first_req)
    second_saved = records.read(second_req)
    assert first_saved is not None
    assert second_saved is not None
    assert first_saved.queue_wait_ms == 0.0
    assert second_saved.queue_wait_ms is not None
    assert second_saved.queue_wait_ms >= RunnerSettings().work_limit_s * 1000.0


async def test_runner_wires_writer_observer_sanitizes_paths_and_counts_native_calls(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path, "observed")
    repo_file = request.repository / "services" / "billing.py"
    repo_file.parent.mkdir(parents=True, exist_ok=True)
    repo_file.write_text("def issue(): pass\n", encoding="utf-8")
    checkout_file = request.checkout / "Bookshop.sysml"
    checkout_file.write_text("package Bookshop;\n", encoding="utf-8")
    outside_dir = tmp_path / "host_secret_dir"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("secret\n", encoding="utf-8")

    bench = a_bench(
        {
            "observed": [
                [
                    {
                        "kind": "usage_update",
                        "used": 320,
                        "size": 2000,
                        "cost_amount": 0.01,
                        "cost_currency": "USD",
                        "timestamp": 1234.5,
                    },
                    tool("check"),
                    ask("read", str(repo_file), expect="allowed"),
                    ask("read", str(checkout_file), expect="allowed"),
                    ask("read", str(outside_file), expect="allowed"),
                    ask("shell", "ls", expect="allowed"),
                    ask("agent", "helper", expect="allowed"),
                    write(ANSWER, "right"),
                    submit(RIGHT),
                    end(),
                ]
            ]
        }
    )

    result = await run(bench, request)

    assert result.ending == "satisfied"
    saved = records.read(request)
    assert saved is not None
    # 5 non-MAGE calls (3 read, 1 shell/execute, 1 agent/other); MAGE `check` and `submit` excluded
    assert saved.native_tool_calls == 5
    assert saved.explicit_checks == 1
    assert saved.context_snapshots == [
        {
            "role": "writer",
            "used": 320,
            "size": 2000,
            "cost_amount": 0.01,
            "cost_currency": "USD",
            "timestamp": 1234.5,
        }
    ]
    assert [
        (c["role"], c["server"], c["tool_name"], c["relative_path"]) for c in saved.acp_tool_calls
    ] == [
        ("writer", "mage", "check", None),
        ("writer", "agent", "read", "services/billing.py"),
        ("writer", "agent", "read", "checkout:Bookshop.sysml"),
        ("writer", "agent", "read", "<outside>"),
        ("writer", "agent", "execute", None),
        ("writer", "unknown", "other", None),
        ("writer", "mage", "submit", None),
    ]
    expected_keys = {
        "call_id",
        "role",
        "server",
        "tool_name",
        "status",
        "started_at",
        "total_ms",
        "relative_path",
    }
    assert all(set(c.keys()) == expected_keys for c in saved.acp_tool_calls)
    raw_json = (request.run_dir / records.name_of(request.message_id)).read_text("utf-8")
    assert str(tmp_path) not in raw_json
    assert str(outside_dir) not in raw_json
    assert "host_secret_dir" not in raw_json


async def test_runner_mage_mcp_calls_alone_leave_native_tool_calls_zero(tmp_path: Path) -> None:
    bench = a_bench({"mage_only": [[tool("check"), *passes()]]})
    request = a_piece(tmp_path, "mage_only")

    await run(bench, request)

    saved = records.read(request)
    assert saved is not None
    assert saved.native_tool_calls == 0
    assert saved.explicit_checks == 1
    assert [c["server"] for c in saved.acp_tool_calls] == ["mage", "mage"]


# --- per-stage writer effort -------------------------------------------------------------------


async def test_stage_effort_routes_only_to_writer_and_records_effective_effort(
    tmp_path: Path,
) -> None:
    review_ok = [tool("objections", verdict="satisfied", objections=[], expect="Recorded"), end()]
    writer = Wanted(model="large", effort="medium")
    reviewer = Wanted(model="small", effort="low", mode="read-only")
    settings = RunnerSettings(
        writer=writer,
        reviewer=reviewer,
        review="all",
        stage_effort={"system": "low", "behavior": "high"},
    )
    registry, time = WorkRegistry(), VirtualTime()
    script: Script = {
        "sys": [passes()],
        "sys#review": [review_ok],
        "beh": [passes()],
        "beh#review": [review_ok],
        "str": [passes()],
        "str#review": [review_ok],
    }
    sessions = ScriptedSessions(
        script,
        registry,
        config_options={
            "model": ("small", "large"),
            "effort": ("low", "medium", "high"),
            "mode": ("read-only", "workspace-write"),
        },
    )
    runner = SessionRunner(
        sessions,
        registry,
        settings,
        tools=a_server,
        permits=anything,
        steps=steps_for(settings, sessions, registry, a_server, anything, "read-only"),
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )

    await runner.ready()
    assert sessions.opened == []  # readiness probe opened no work session
    assert sessions.wanted == (
        writer,
        reviewer,
        replace(writer, effort="low"),
        replace(writer, effort="high"),
    )

    sys_req = replace(a_piece(tmp_path / "sys", "sys"), stage="system")
    beh_req = replace(a_piece(tmp_path / "beh", "beh"), stage="behavior")
    str_req = replace(a_piece(tmp_path / "str", "str"), stage="structure")

    async with asyncio.timeout(WITHIN):
        assert (await runner.run_turn(sys_req, exact_checks=checks_of_answer)).ending == "satisfied"
        assert (await runner.run_turn(beh_req, exact_checks=checks_of_answer)).ending == "satisfied"
        assert (await runner.run_turn(str_req, exact_checks=checks_of_answer)).ending == "satisfied"

    sys_w, sys_r, beh_w, beh_r, str_w, str_r = sessions.opened
    assert sys_w.wanted == Wanted(model="large", effort="low")
    assert beh_w.wanted == Wanted(model="large", effort="high")
    assert str_w.wanted == Wanted(model="large", effort="medium")
    for rev_session in (sys_r, beh_r, str_r):
        assert rev_session.wanted == reviewer

    assert records.read(sys_req) is not None
    assert records.read(sys_req).effective_effort == "low"  # type: ignore[union-attr]
    assert records.read(beh_req) is not None
    assert records.read(beh_req).effective_effort == "high"  # type: ignore[union-attr]
    assert records.read(str_req) is not None
    assert records.read(str_req).effective_effort == "medium"  # type: ignore[union-attr]


async def test_record_effective_effort_is_none_when_no_effort_configured(tmp_path: Path) -> None:
    bench = a_bench({"plain": [passes()]})
    request = replace(a_piece(tmp_path, "plain"), stage="system")

    result = await run(bench, request)

    assert result.ending == "satisfied"
    saved = records.read(request)
    assert saved is not None
    assert saved.effective_effort is None


@pytest.mark.parametrize("bad_stage", ["unknown", "behavor", "views", "verdicts", ""])
async def test_ready_rejects_unknown_or_non_writer_stage_in_stage_effort(bad_stage: str) -> None:
    bench = a_bench({}, settings=RunnerSettings(stage_effort={bad_stage: "low"}))

    with pytest.raises(AgentUnavailable):
        await bench.runner.ready()

    assert bench.sessions.wanted == ()


async def test_ready_rejects_unsupported_stage_effort_against_config_options() -> None:
    registry, time = WorkRegistry(), VirtualTime()
    sessions = ScriptedSessions(
        {},
        registry,
        config_options={
            "effort": ("low", "medium", "high"),
            "mode": ("read-only", "workspace-write"),
        },
    )
    runner = SessionRunner(
        sessions,
        registry,
        RunnerSettings(stage_effort={"system": "turbo"}),
        tools=a_server,
        permits=anything,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )

    with pytest.raises(AgentUnavailable, match="turbo"):
        await runner.ready()


async def test_ready_rejects_empty_stage_effort_value() -> None:
    bench = a_bench({}, settings=RunnerSettings(stage_effort={"system": "  "}))

    with pytest.raises(AgentUnavailable, match="empty"):
        await bench.runner.ready()


async def test_ready_rejects_stage_effort_when_agent_has_no_effort_option() -> None:
    from mage_infra.agents.profiles import AgentProfile

    registry, time = WorkRegistry(), VirtualTime()
    sessions = ScriptedSessions(
        {},
        registry,
        config_options={"mode": ("read-only", "workspace-write")},
        profile=AgentProfile(name="minimal", command=(), effort_option=None),
    )
    runner = SessionRunner(
        sessions,
        registry,
        RunnerSettings(stage_effort={"system": "low"}),
        tools=a_server,
        permits=anything,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )

    with pytest.raises(AgentUnavailable, match="no setting for the effort"):
        await runner.ready()


async def test_end_to_end_checks_gate_asker_runner_work_route_with_line_shifts_and_dedup(
    tmp_path: Path,
) -> None:
    """Exercise the real production route:
    `checks.py` -> `Gate.check_turn` -> `asking.py` -> `SessionRunner.run_turn` -> `Work._again`.
    Verifies MCP `check` (including quick-check fallback) stays textual without incrementing repeat
    counts, while `submit` receives textual responses and `Work._again` enforces
    `NORMALIZED_REPEAT_LIMIT = 3` and multiset `[p, p] -> [p]` sensitivity over `CheckReport`.
    """
    from datetime import UTC, datetime

    from mage_core.repositories import Repository
    from mage_core.testing.clock import FakeClock
    from mage_core.testing.disk import FakeDisk
    from mage_core.testing.index.excerpt import FakeFileReader
    from mage_core.testing.modelstore import FakeModelStore
    from mage_core.testing.repositories import FakeRepositoryStore
    from mage_core.testing.runfiles import FakeRunFiles
    from mage_core.testing.specs import FakeSpecChecker
    from mage_core.testing.sysml import FakeSysmlTool
    from mage_modeling.derivation.asking import Asker
    from mage_modeling.derivation.checking import Checks
    from mage_modeling.derivation.gating import Gate
    from mage_modeling.derivation.plan import Plan
    from mage_modeling.derivation.spec_readings import SpecChecks
    from mage_modeling.derivation.turn_evidence import Evidence
    from mage_modeling.derivation.writing import Writable
    from mage_modeling.library import MAGE_FILE, MAGE_SYSML
    from mage_modeling.recipe import Pass, Recipe
    from mage_modeling.specs.checked import FULL
    from mage_modeling.stages import STAGES
    from mage_modeling.stages.results import SystemResult

    clock = FakeClock(datetime(2026, 12, 6, 9, 0, tzinfo=UTC))
    disk = FakeDisk(clock)
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    repos = FakeRepositoryStore()
    await repos.add(Repository("repo_1", "bookshop", str(repo_dir), clock.now()))
    files = FakeRunFiles(tmp_path / "runfiles", kept=frozenset(), code=frozenset(), digests={})
    models = FakeModelStore(tmp_path / "models", clock=clock)
    sysml = FakeSysmlTool()
    reader = FakeFileReader(disk)
    spec_checks = SpecChecks(FakeSpecChecker(), files, reader, FULL)
    writable = Writable(files, sysml, spec_checks)
    one = Pass("system", ("system",), "root")
    plan = Plan(STAGES, Recipe((one,)), frozenset())
    checks = Checks(models, files, sysml, repos, reader, plan, spec_checks, writable)
    evidence = Evidence(files, reader, sysml, spec_checks)
    gate = Gate(models, files, sysml, repos, checks, writable, evidence)

    from mage_core.sysml import SysmlDocument
    from mage_modeling.derivation.names import PartCall

    await files.freeze("repo_1", "run_1")
    await models.begin_run("repo_1", "run_1", seed=[SysmlDocument(MAGE_FILE, MAGE_SYSML)])

    # Explicit `check` twice (with quick_checks=None fallback!) then 3 line-moving submits.
    doc_v1 = (
        "package Bookshop {\n"
        "    part def Bookshop {\n"
        "        doc /* Bookshop. */\n"
        "    }\n"
        "    part dup : Missing;\n"
        "    part dup : Missing;\n"
        "}\n"
    )
    doc_v2 = "\n" + doc_v1
    doc_v3 = "\n\n" + doc_v1

    registry = WorkRegistry()
    script: Script = {
        "system/root/system.before.0": [
            [
                write("Bookshop.sysml", doc_v1),
                tool("check", expect="Bookshop.sysml:6:"),
                tool("check", expect="Bookshop.sysml:6:"),
                submit({"summary": "Try 1."}, expect="Repair them"),
                write("Bookshop.sysml", doc_v2),
                submit({"summary": "Try 2."}, expect="Repair them"),
                write("Bookshop.sysml", doc_v3),
                submit({"summary": "Try 3."}, expect="No further repair is taken"),
                end(),
            ]
        ]
    }
    sessions = ScriptedSessions(script, registry)
    time = VirtualTime()
    runner = SessionRunner(
        sessions,
        registry,
        RunnerSettings(review="off"),
        tools=a_server,
        permits=anything,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )

    # Intercept `Asker` wiring so `quick_checks` is None on request (exercising fallback!)
    # while `exact_checks` uses `Gate.check_turn` via `Asker`.
    class NoQuickChecksRunner:
        def __init__(self, inner: SessionRunner) -> None:
            self._inner = inner
            self.last_request: TurnRequest | None = None

        async def ready(self) -> None:
            await self._inner.ready()

        async def enter(self, request: TurnRequest) -> bool:
            return await self._inner.enter(request)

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
            self.last_request = request
            return await self._inner.run_turn(
                replace(request, quick_checks=None),
                exact_checks=exact_checks,
                graph_evidence=graph_evidence,
                review_facts=review_facts,
                spec_verdicts=spec_verdicts,
                owed_items=owed_items,
                graph_context=graph_context,
                call_slice=call_slice,
            )

    from mage_core.agents import SpecVerdicts
    from mage_modeling.recipe import PartRef

    proxy = NoQuickChecksRunner(runner)
    asker = Asker(proxy, models, files, sysml, repos, spec_checks, writable, evidence, gate)
    turn = STAGES["system"].before
    assert turn is not None
    assert turn.result_type is SystemResult
    part = PartRef("", "", is_root=True)

    asked = await asker.ask(
        call=PartCall("repo_1", "system", "system/root", None, "", "0"),
        run_id="run_1",
        one=one,
        turn=turn,
        part=part,
        pieces=(),
        name="system/root/system.before.0",
        message_id="system/root/system.before.0",
        message=lambda _facts: "Model the bookshop.",
        stage="system",
        kind="before",
    )

    assert proxy.last_request is not None
    saved = records.read(proxy.last_request)
    assert saved is not None
    assert saved.explicit_checks == 2
    assert len(saved.submissions) == 3
    assert str(saved.submissions[2]["answer"]).startswith("No further repair is taken")
    assert isinstance(asked, dict)
    assert asked["result"] == {"summary": "Try 3."}

    # Run 2: [p, p] -> [p] (line-shifted) -> [p] (line-shifted) -> clean via CheckReport.
    dup_v1 = (
        "package Bookshop {\n"
        "    import ScalarValues::*;\n"
        "    import ScalarValues::*;\n"
        "    part def Bookshop {\n"
        "        doc /* Bookshop. */\n"
        "    }\n"
        "}\n"
    )
    single_v2 = (
        "\npackage Bookshop {\n"
        "    import ScalarValues::*;\n"
        "    part def Bookshop {\n"
        "        doc /* Bookshop. */\n"
        "    }\n"
        "}\n"
    )
    single_v3 = "\n" + single_v2
    clean_doc = (
        "package Bookshop {\n    part def Bookshop {\n        doc /* Bookshop. */\n    }\n}\n"
    )
    await models.begin_run("repo_1", "run_2", seed=[SysmlDocument(MAGE_FILE, MAGE_SYSML)])
    await files.freeze("repo_1", "run_2")
    script2: Script = {
        "system/root/system.before.0": [
            [
                write("Bookshop.sysml", dup_v1),
                submit({"summary": "Dup."}, expect="Repair them"),
                write("Bookshop.sysml", single_v2),
                submit({"summary": "One left."}, expect="Repair them"),
                write("Bookshop.sysml", single_v3),
                submit({"summary": "Shifted one left."}, expect="Repair them"),
                write("Bookshop.sysml", clean_doc),
                submit({"summary": "Clean."}, expect="accepted"),
                end(),
            ]
        ]
    }
    reg2 = WorkRegistry()
    runner2 = SessionRunner(
        ScriptedSessions(script2, reg2),
        reg2,
        RunnerSettings(review="off"),
        tools=a_server,
        permits=anything,
        clock=time.clock,
        now=time.now,
        sleep=time.sleep,
    )
    asker2 = Asker(runner2, models, files, sysml, repos, spec_checks, writable, evidence, gate)
    asked2 = await asker2.ask(
        call=PartCall("repo_1", "system", "system/root", None, "", "0"),
        run_id="run_2",
        one=one,
        turn=turn,
        part=part,
        pieces=(),
        name="system/root/system.before.0",
        message_id="system/root/system.before.0",
        message=lambda _facts: "Model the bookshop.",
        stage="system",
        kind="before",
    )
    assert isinstance(asked2, dict)
    assert asked2["result"] == {"summary": "Clean."}
