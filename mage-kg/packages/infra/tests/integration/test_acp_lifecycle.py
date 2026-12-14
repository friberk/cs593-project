"""The life of the agent's process under `AcpSessions`, with the scripted ACP agent as a real
process: its process group, the engine's death, the start and the restart, cancelling, the errors
of a prompt, and the deadlines of each wait. Every test ends what it started and checks, by
process id, that nothing of the agents' groups is left (`sessions_of`)."""

import asyncio
import logging
import os
import signal
import sys
from collections.abc import Awaitable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mage_infra.agents import acp, acp_process, acp_running
from mage_infra.agents.acp_process import Deadlines
from mage_infra.agents.acp_running import Running
from mage_infra.agents.profiles import PROFILES, AgentProfile
from mage_infra.agents.sessions import AgentUnavailable, RateLimit, Session, Wanted
from mage_infra.agents.work import WorkRegistry
from mage_infra.testing.acp_harness import (
    ENGINE_MESSAGE,
    Piece,
    a_prompt,
    agents_of,
    calls_of,
    end_all,
    homes_in,
    is_running,
    left_after,
    left_of,
    opened,
    pids_of,
    piece,
    served,
    sessions_of,
    text_of,
    the_profile,
    unavailable,
    until,
    within,
)
from mage_infra.testing.agent_script import Script, deaf, die, end, fail, hang, hold, tool

AT_ONCE = 6  # sessions opened at once (up to 16 pieces of work do so)
QUICK = Deadlines(cancel_s=0.5, ending_s=0.5, terminating_s=0.5)
"""Deadlines short enough for a test that waits one out; a start keeps its own, since the
scripted agent takes a while to start when many tests run at once."""
UNANSWERED = replace(QUICK, start_s=2.0)
"""For an agent that never answers `initialize`."""
HUNG = replace(QUICK, answer_s=2.0)
"""For an agent that never answers a request after `initialize`."""
BIG = "x" * 4_000_000  # far more than a pipe's buffer, and than a reader takes in a few reads
BEYOND_S = 10.0  # a test that waits a deadline out ends well before this
CLOSE_S = 1.0  # what the engine's stop gives the sessions' close (`services.py`)


def pieces(root: Path, registry: WorkRegistry, count: int) -> list[Piece]:
    return [piece(root, registry, f"behavior/Part{n}/behavior.after.0") for n in range(count)]


def with_codex_marks(profile: AgentProfile) -> AgentProfile:
    """The scripted agent with the marks of a rate limit that Codex's record holds."""
    return replace(
        profile,
        rate_limit_marks=PROFILES["codex"].rate_limit_marks,
        quota_marks=PROFILES["codex"].quota_marks,
    )


SILENT = """\
import json, os, signal, sys
if sys.argv[2] == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
with open(sys.argv[1], "a") as calls:
    calls.write(json.dumps({"method": "initialize", "pid": os.getpid()}) + "\\n")
sys.stdin.buffer.read()
if sys.argv[2] == "stubborn":
    signal.pause()
"""
"""An agent that records its start as the scripted agent does and never answers: it ends at the
end of its input, or, `stubborn`, only when it is killed (it ignores SIGTERM too)."""


def silent(root: Path, *, stubborn: bool = False) -> tuple[str, ...]:
    calls = str(root / "calls.jsonl")
    return (sys.executable, "-c", SILENT, calls, "stubborn" if stubborn else "quiet")


HOLDS_ITS_OUTPUT = """\
import signal, subprocess, sys
signal.signal(signal.SIGTERM, signal.SIG_IGN)
holder = subprocess.Popen(
    [sys.executable, "-c", "import signal; signal.pause()"],
    stdin=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    start_new_session=True,
)
print(holder.pid, flush=True)
signal.pause()
"""
"""A process that ignores SIGTERM and leaves a holder, in a session of its own, that keeps its
output; it writes the holder's process id on that output."""


async def test_close_ends_the_agents_process_group_and_waits_for_it(tmp_path: Path) -> None:
    """The scripted agent leaves a process in its group that outlives it: `close` ends it too."""
    async with sessions_of(tmp_path, the_profile(tmp_path, {}, "--leaves-a-child")) as s:
        await within(s.ready([Wanted()]))
        (agent,) = agents_of(tmp_path)
        (child,) = [c["child"] for c in calls_of(tmp_path, "child")]
        groups = (os.getpgid(agent), os.getpgid(child))
        await within(s.close())
        left = left_of([agent, child])

    assert groups == (agent, agent)  # a group of its own, which its children share
    assert left == []


async def test_close_kills_a_held_agent_deaf_to_sigterm_within_one_second(tmp_path: Path) -> None:
    """At the engine's stop the jobs have stopped and nothing is owed to the agent: `close` kills
    its group at once, mid-prompt, though it ignores SIGTERM and a child of its group holds its
    pipes, and the prompt is cut."""
    registry = WorkRegistry()
    given = piece(tmp_path, registry, ENGINE_MESSAGE)
    marker = tmp_path / "held"
    script: Script = {given.message_id: [a_prompt(hold(str(marker)))]}
    profile = the_profile(tmp_path, script, "--deaf-to-sigterm")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await until(marker.exists)  # the agent is mid-prompt
        took = await _timed(s.close())
        prompted = await unavailable(prompting)
        left = left_of(pids_of(tmp_path))

    assert [c["child"] for c in calls_of(tmp_path, "child")] != []
    assert took < CLOSE_S
    assert "stopped answering" in prompted
    assert left == []


async def test_close_kills_an_agent_whose_ending_is_under_way_within_one_second(
    tmp_path: Path,
) -> None:
    """A process MAGE is already ending (a cancel it ignored), which outlives its input and
    ignores SIGTERM, is killed at once by `close`, which does not wait for that ending."""
    registry = WorkRegistry()
    given = piece(tmp_path, registry, ENGINE_MESSAGE)
    script: Script = {given.message_id: [a_prompt(hang())]}
    profile = the_profile(
        tmp_path, script, "--ignores-cancel", "--outlives-its-input", "--deaf-to-sigterm"
    )
    slow = replace(QUICK, ending_s=BEYOND_S, terminating_s=BEYOND_S)

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=slow) as s:
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await until(lambda: calls_of(tmp_path, "session/prompt"))
        cancelling = asyncio.ensure_future(session.cancel())
        await until(lambda: calls_of(tmp_path, "input-ended"))  # its ending is under way
        took = await _timed(s.close())
        await asyncio.gather(within(cancelling), within(prompting), return_exceptions=True)
        left = left_of(pids_of(tmp_path))

    assert took < CLOSE_S
    assert left == []


LEAVES_A_CHILD = """\
import signal, subprocess, sys
subprocess.Popen([sys.executable, "-c", "import signal; signal.pause()"])
print("started", flush=True)
signal.pause()
"""
"""A process that leaves a child in its group: once both are killed, the child is init's to reap,
and until it is, macOS answers a signal to the group with `PermissionError`."""
TWICE = 10  # groups killed twice: the second kill meets an unreaped group in some of them


async def test_a_group_killed_twice_at_once_is_gone_and_no_error() -> None:
    """The reviewer's mechanism: a kill of a group right after a kill of the same group, whose
    killed members are not yet reaped, is the group being gone, and raises nothing."""
    for _ in range(TWICE):
        process = await acp_process.spawn(
            [sys.executable, "-c", LEAVES_A_CHILD], {"PATH": os.environ["PATH"]}
        )
        try:
            assert process.stdout is not None
            await within(process.stdout.readline())
            acp_process.kill_group(process)
            acp_process.kill_group(process)  # at once: its members are killed, maybe not reaped
            async with asyncio.timeout(BEYOND_S):
                await process.wait()
        finally:
            end_all([process.pid])
        assert await left_after([process.pid]) == []


async def test_close_kills_every_agent_whatever_one_kill_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A kill that raises (after its signal went) never keeps `close` from the rest: it is
    logged, `close` returns, and a second `close` is safe."""
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp")

    def raising(running: Running, deadlines: Deadlines) -> asyncio.Task[None]:
        acp_running.kill(running, deadlines)
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(acp, "kill", raising)
    async with sessions_of(tmp_path, the_profile(tmp_path, {}, "--deaf-to-sigterm")) as s:
        await within(s.ready([Wanted()]))
        took = await _timed(s.close())
        await within(s.close())  # twice is safe
        left = await left_after(pids_of(tmp_path))

    assert took < CLOSE_S
    assert "PermissionError" in caplog.text
    assert left == []


async def _timed(awaitable: Awaitable[Any]) -> float:
    """How long `awaitable` took, in seconds; within `BEYOND_S`."""
    loop = asyncio.get_running_loop()
    began = loop.time()
    async with asyncio.timeout(BEYOND_S):
        await awaitable
    return loop.time() - began


async def test_the_agents_process_ends_by_itself_when_the_engine_is_killed(tmp_path: Path) -> None:
    """A killed engine closes nothing: the agent sees its input end, mid-prompt, and ends."""
    script: Script = {ENGINE_MESSAGE: [a_prompt(hang())]}
    the_profile(tmp_path, script)
    engine = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "mage_infra.testing.acp_harness",
        str(tmp_path),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
    )
    try:
        await until(lambda: calls_of(tmp_path, "session/prompt"))  # the agent is under way
        (agent,) = agents_of(tmp_path)
        engine.kill()
        await within(engine.wait())
        left = await left_after([agent])
    finally:
        with suppress(ProcessLookupError):
            engine.kill()
        await within(engine.wait())
        end_all(left_of(pids_of(tmp_path)))

    assert left == []


async def test_sessions_opened_at_once_on_a_new_adapter_share_one_process(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = pieces(tmp_path, registry, AT_ONCE)
    script: Script = {p.message_id: [a_prompt(end())] for p in given}

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        await within(asyncio.gather(*(opened(s, url, p) for p in given)))

    assert len(agents_of(tmp_path)) == 1


async def test_an_agent_that_dies_mid_prompt_is_unavailable_and_the_next_opens_share_a_new_one(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    dying, *given = pieces(tmp_path, registry, AT_ONCE + 1)
    script: Script = {dying.message_id: [a_prompt(die(3))]}

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        session = await opened(s, url, dying)
        reason = await unavailable(session.prompt(text_of(dying)))
        await within(asyncio.gather(*(opened(s, url, p) for p in given)))

    assert "piece of work" in reason
    assert len(agents_of(tmp_path)) == 2


@pytest.mark.parametrize(
    ("message", "data"),
    [
        ("rate limit reached", None),
        ("Usage Limit reached, try again in 5 minutes", None),
        ("the agent's own words", {"status": 429}),
        ("Rate limit reached. Visit the billing page to raise it.", None),
    ],
    ids=["in the message", "in another case", "in the data", "beside the word billing"],
)
async def test_a_rate_limit_is_raised_as_one(tmp_path: Path, message: str, data: Any) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(fail(message, data=data))]}
    profile = with_codex_marks(the_profile(tmp_path, script))

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        with pytest.raises(RateLimit) as raised:
            await within(session.prompt(text_of(given)))

    assert "reached" not in str(raised.value)
    assert "own words" not in str(raised.value)


async def test_an_account_out_of_quota_is_said_plainly_and_kept_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    data = {
        "message": "Quota exceeded. Check your plan and billing details.",
        "codexErrorInfo": "usageLimitExceeded",
    }
    script: Script = {given.message_id: [a_prompt(fail("Internal error", data=data))]}
    profile = with_codex_marks(the_profile(tmp_path, script))
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        reason = await unavailable(session.prompt(text_of(given)))

    assert reason == (
        f"The agent {profile.name}'s account is out of quota, so it took no work. Check the plan "
        "and billing of the account the agent is signed in with, then start again."
    )
    assert "-32603" in caplog.text
    assert "usageLimitExceeded" in caplog.text


async def test_a_quota_mark_alone_in_the_data_is_out_of_quota(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {
        given.message_id: [
            a_prompt(fail("Internal error", data={"codexErrorInfo": "usageLimitExceeded"}))
        ]
    }
    profile = with_codex_marks(the_profile(tmp_path, script))

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        reason = await unavailable(session.prompt(text_of(given)))

    assert "out of quota" in reason


async def test_a_session_that_met_a_rate_limit_answers_its_next_prompt(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(fail("rate limit reached")), a_prompt(end())]}
    profile = with_codex_marks(the_profile(tmp_path, script))

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        with pytest.raises(RateLimit):
            await within(session.prompt(text_of(given)))
        answered = await within(session.prompt(text_of(given)))

    assert answered.stop == "ended"
    assert len(agents_of(tmp_path)) == 1


async def test_a_process_found_dead_while_idle_is_started_again_on_the_next_open(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(end())]}

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        await within(s.ready([Wanted()]))
        (agent,) = agents_of(tmp_path)
        os.kill(agent, signal.SIGKILL)
        await until(lambda: not is_running(agent))  # gone, and reaped
        session = await opened(s, url, given)
        answered = await within(session.prompt(text_of(given)))

    assert answered.stop == "ended"
    assert len(agents_of(tmp_path)) == 2


async def test_another_error_is_unavailable_and_does_not_quote_the_agent(tmp_path: Path) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(fail("the agent's own words"))]}
    profile = with_codex_marks(the_profile(tmp_path, script))

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        reason = await unavailable(session.prompt(text_of(given)))

    assert "own words" not in reason
    assert "piece of work" in reason


async def test_an_error_the_agent_answers_is_kept_in_the_log_with_its_code_and_words(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    data = {"detail": "the quota\nof the plan", "status": 503}
    script: Script = {given.message_id: [a_prompt(fail("the agent's own words", data=data))]}
    profile = with_codex_marks(the_profile(tmp_path, script))
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        reason = await unavailable(session.prompt(text_of(given)))

    (line,) = [r.getMessage() for r in caplog.records if "failed" in r.getMessage()]
    assert "-32603" in line
    assert "the agent's own words" in line
    assert "the quota of the plan" in line
    assert "503" in line
    assert "\n" not in line
    assert "(code -32603)" in reason
    assert "engine's log" in reason
    assert "own words" not in reason


async def test_an_error_message_longer_than_the_cut_is_cut_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(fail("a" * 500 + "bc"))]}
    profile = with_codex_marks(the_profile(tmp_path, script))
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        await unavailable(session.prompt(text_of(given)))

    assert "a" * 500 in caplog.text
    assert "a" * 500 + "b" not in caplog.text


async def test_a_rate_limit_is_kept_in_the_log_with_its_code_and_words(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(fail("rate limit reached", data={"try": "5 m"}))]}
    profile = with_codex_marks(the_profile(tmp_path, script))
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        session = await opened(s, url, given)
        with pytest.raises(RateLimit):
            await within(session.prompt(text_of(given)))

    assert "-32603" in caplog.text
    assert "rate limit reached" in caplog.text
    assert "5 m" in caplog.text


async def test_an_answer_that_cannot_be_read_fails_its_prompt_and_leaves_the_process(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A stop reason ACP does not have is no broken connection: that prompt is unavailable, in
    plain words, and the process and its other sessions go on."""
    registry = WorkRegistry()
    garbled, other = pieces(tmp_path, registry, 2)
    script: Script = {
        garbled.message_id: [a_prompt(end("unheard_of"))],
        other.message_id: [a_prompt(end())],
    }
    caplog.set_level(logging.DEBUG, logger="mage_infra")

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        first = await opened(s, url, garbled)
        second = await opened(s, url, other)
        reason = await unavailable(first.prompt(text_of(garbled)))
        answered = await within(second.prompt(text_of(other)))

    assert "piece of work" in reason
    assert "unheard_of" not in reason + caplog.text
    assert answered.stop == "ended"
    assert len(agents_of(tmp_path)) == 1


async def test_cancel_returns_once_the_prompt_has_settled(tmp_path: Path) -> None:
    registry = WorkRegistry()
    checked = asyncio.Event()

    async def checks(_checkout: Path) -> str:
        checked.set()
        return "0 problems"

    given = piece(tmp_path, registry, "structure/Shop/structure.before.0", checks)
    script: Script = {given.message_id: [a_prompt(tool("check"), hang())]}

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, script)) as s:
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await within(checked.wait())  # the prompt is under way
        await within(session.cancel())
        settled = prompting.done()
        answered = await within(prompting)

    assert settled
    assert answered.stop == "cancelled"


async def test_a_prompt_that_ignores_its_cancel_ends_with_the_process_by_the_deadline(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    checked = asyncio.Event()

    async def checks(_checkout: Path) -> str:
        checked.set()
        return "0 problems"

    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0", checks)
    script: Script = {given.message_id: [a_prompt(tool("check"), hang())]}
    profile = the_profile(tmp_path, script, "--ignores-cancel")

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await within(checked.wait())
        async with asyncio.timeout(BEYOND_S):
            reason = await unavailable(session.cancel())
        settled = prompting.done()
        prompted = await unavailable(prompting)
        (agent,) = agents_of(tmp_path)
        left = left_of([agent])

    assert calls_of(tmp_path, "session/cancel") != []  # it was asked
    assert f"within {QUICK.cancel_s:g} s" in reason
    assert settled
    assert "piece of work" in prompted
    assert left == []  # its process was ended


async def ended_by_mage(root: Path, session: Session, given: Piece, prompted: int) -> None:
    """Sends `given`'s next prompt, the `prompted`th the agent gets, which hangs and ignores its
    cancel; cancels it, and waits until MAGE has ended the process for it."""
    prompting = asyncio.ensure_future(session.prompt(text_of(given)))
    await until(lambda: len(calls_of(root, "session/prompt")) == prompted)
    await unavailable(session.cancel())
    await unavailable(prompting)


async def test_a_process_ended_after_a_prompt_was_answered_is_started_again(tmp_path: Path) -> None:
    """Only starts in a row with no prompt answered between them are counted: two processes
    ended by MAGE, with an answered prompt between them, and a third open starts the agent."""
    registry = WorkRegistry()
    first, second, third = pieces(tmp_path, registry, 3)
    script: Script = {
        first.message_id: [a_prompt(hang())],
        second.message_id: [a_prompt(end()), a_prompt(hang())],
        third.message_id: [a_prompt(end())],
    }
    profile = the_profile(tmp_path, script, "--ignores-cancel")

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
        await ended_by_mage(tmp_path, await opened(s, url, first), first, prompted=1)
        again = await opened(s, url, second)
        answered = await within(again.prompt(text_of(second)))
        await ended_by_mage(tmp_path, again, second, prompted=3)
        last = await opened(s, url, third)
        answered_last = await within(last.prompt(text_of(third)))

    assert (answered.stop, answered_last.stop) == ("ended", "ended")
    assert len(agents_of(tmp_path)) == 3


async def test_a_cancel_that_lands_while_the_process_is_ended_leaves_nothing_behind(
    tmp_path: Path, temp_folder: Path
) -> None:
    """The run's own cancel lands while an ignored cancel is ending the process: the ending goes
    on to its end, the process's group and its dev home with it, before the cancel is raised."""
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(hang())]}
    flags = ("--ignores-cancel", "--leaves-a-child", "--outlives-its-input")
    profile = the_profile(tmp_path, script, *flags)
    slow = replace(QUICK, ending_s=2.0)  # the ending is still waiting when the cancel lands

    async with (
        served(registry) as url,
        sessions_of(tmp_path, profile, dev_home=True, deadlines=slow) as s,
    ):
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await until(lambda: calls_of(tmp_path, "session/prompt"))
        cancelling = asyncio.ensure_future(session.cancel())
        await until(lambda: calls_of(tmp_path, "input-ended"))  # the ending is under way
        cancelling.cancel()
        await within(asyncio.wait({cancelling}))
        await unavailable(prompting)
        await within(s.close())
        left = left_of(pids_of(tmp_path))
        homes = homes_in(temp_folder)

    assert cancelling.cancelled()
    assert len(pids_of(tmp_path)) == 2  # the agent and its child
    assert left == []
    assert homes == []


async def test_a_cancel_behind_a_prompt_the_hung_agent_does_not_read_is_unavailable_by_its_deadline(
    tmp_path: Path,
) -> None:
    """A hung agent reads nothing more: a prompt larger than the pipe's buffer holds the
    connection's one sender, and a cancel waits behind it. Past `cancel_s` the process is ended,
    which frees them both."""
    registry = WorkRegistry()
    hanging, blocked = pieces(tmp_path, registry, 2)
    script: Script = {p.message_id: [a_prompt(end())] for p in (hanging, blocked)}
    profile = the_profile(tmp_path, script, "--hangs-at", "session/prompt")

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
        first = await opened(s, url, hanging)
        second = await opened(s, url, blocked)
        hung = asyncio.ensure_future(first.prompt(text_of(hanging)))  # sent first, and read
        sending = asyncio.ensure_future(second.prompt(text_of(blocked) + BIG))
        await until(lambda: calls_of(tmp_path, "hung"))
        async with asyncio.timeout(BEYOND_S):
            reason = await unavailable(second.cancel())
        settled = hung.done() and sending.done()
        prompted = [await unavailable(hung), await unavailable(sending)]
        (agent,) = agents_of(tmp_path)
        left = left_of([agent])

    assert f"within {QUICK.cancel_s:g} s" in reason
    assert settled
    assert all("piece of work" in p for p in prompted)
    assert left == []


async def test_a_cancel_behind_a_send_no_ending_frees_returns_by_its_deadline(
    tmp_path: Path,
) -> None:
    """A process outside the agent's group holds the agent's input, so ending the agent does not
    break the pipe a prompt larger than its buffer is blocked in: once the process is ended, the
    blocked send is cancelled, and the cancel returns by its deadline with both prompts settled."""
    registry = WorkRegistry()
    hanging, blocked = pieces(tmp_path, registry, 2)
    script: Script = {p.message_id: [a_prompt(end())] for p in (hanging, blocked)}
    profile = the_profile(tmp_path, script, "--hangs-at", "session/prompt", "--leaves-a-holder")
    holders: list[int] = []
    try:
        async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
            first = await opened(s, url, hanging)
            second = await opened(s, url, blocked)
            holders = [c["holder"] for c in calls_of(tmp_path, "holder")]
            hung = asyncio.ensure_future(first.prompt(text_of(hanging)))  # sent first, and read
            sending = asyncio.ensure_future(second.prompt(text_of(blocked) + BIG))
            await until(lambda: calls_of(tmp_path, "hung"))
            async with asyncio.timeout(BEYOND_S):
                reason = await unavailable(second.cancel())
            settled = hung.done() and sending.done()
            prompted = await asyncio.gather(hung, sending, return_exceptions=True)
    finally:
        end_all(holders)
    left = await left_after(holders)

    assert f"within {QUICK.cancel_s:g} s" in reason
    assert settled
    assert [type(p) for p in prompted] == [AgentUnavailable, AgentUnavailable]
    assert all("piece of work" in p.reason for p in prompted if isinstance(p, AgentUnavailable))
    assert len(holders) == 1
    assert left == []


async def test_a_prompt_its_caller_cancels_is_cancelled(tmp_path: Path) -> None:
    """The caller's own cancel goes on as a cancel, not as an agent that is unavailable."""
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    profile = the_profile(
        tmp_path, {given.message_id: [a_prompt(end())]}, "--hangs-at", "session/prompt"
    )

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await until(lambda: calls_of(tmp_path, "hung"))
        prompting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await within(prompting)


@pytest.mark.parametrize(
    ("method", "opening"),
    [("session/new", False), ("session/new", True), ("session/set_config_option", True)],
    ids=["ready", "open", "open, setting an option"],
)
async def test_a_request_the_hung_agent_does_not_answer_is_unavailable_by_its_deadline(
    tmp_path: Path, method: str, opening: bool
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    profile = the_profile(tmp_path, {}, "--hangs-at", method)

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=HUNG) as s:
        asked = opened(s, url, given) if opening else s.ready([Wanted()])
        async with asyncio.timeout(BEYOND_S):
            reason = await unavailable(asked)
        (agent,) = agents_of(tmp_path)
        left = left_of([agent])

    assert calls_of(tmp_path, "hung") != []
    assert f"within {HUNG.answer_s:g} s" in reason
    assert "own log" in reason
    assert left == []


async def test_a_close_the_hung_agent_does_not_answer_ends_its_process_by_the_deadline(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    profile = the_profile(tmp_path, {}, "--hangs-at", "session/close")
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp")

    async with sessions_of(tmp_path, profile, deadlines=HUNG) as s:
        async with asyncio.timeout(BEYOND_S):
            await s.ready([Wanted()])  # what it checks holds; the close is the agent's to answer
        (agent,) = agents_of(tmp_path)
        left = left_of([agent])

    assert calls_of(tmp_path, "hung") != []
    assert f"within {HUNG.answer_s:g} s" in caplog.text
    assert left == []


async def test_cancel_on_a_broken_connection_is_unavailable_and_quotes_nothing(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    script: Script = {given.message_id: [a_prompt(deaf())]}

    async with (
        served(registry) as url,
        sessions_of(tmp_path, the_profile(tmp_path, script), deadlines=QUICK) as s,
    ):
        session = await opened(s, url, given)
        prompting = asyncio.ensure_future(session.prompt(text_of(given)))
        await until(lambda: calls_of(tmp_path, "deaf"))  # it reads no more
        async with asyncio.timeout(BEYOND_S):
            reason = await unavailable(session.cancel())
        settled = prompting.done()
        prompted = await unavailable(prompting)
        (agent,) = agents_of(tmp_path)
        left = left_of([agent])

    assert "piece of work" in reason
    assert "pipe" not in reason.casefold()
    assert settled
    assert "piece of work" in prompted
    assert left == []


async def test_a_broken_connection_ends_the_process_and_the_next_open_starts_a_new_one(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    deafening, other, later = pieces(tmp_path, registry, 3)
    script: Script = {
        deafening.message_id: [a_prompt(deaf())],
        other.message_id: [a_prompt(end())],
        later.message_id: [a_prompt(end())],
    }

    async with (
        served(registry) as url,
        sessions_of(tmp_path, the_profile(tmp_path, script), deadlines=QUICK) as s,
    ):
        first = await opened(s, url, deafening)
        second = await opened(s, url, other)
        prompting = asyncio.ensure_future(first.prompt(text_of(deafening)))
        await until(lambda: calls_of(tmp_path, "deaf"))
        reason = await unavailable(second.prompt(text_of(other)))
        await unavailable(prompting)
        third = await opened(s, url, later)
        answered = await within(third.prompt(text_of(later)))

    assert "piece of work" in reason
    assert answered.stop == "ended"
    assert len(agents_of(tmp_path)) == 2


async def test_a_broken_connection_at_open_ends_the_process_and_the_next_open_starts_a_new_one(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    deafening, failing, later = pieces(tmp_path, registry, 3)
    script: Script = {deafening.message_id: [a_prompt(deaf())]}

    async with (
        served(registry) as url,
        sessions_of(tmp_path, the_profile(tmp_path, script), deadlines=QUICK) as s,
    ):
        first = await opened(s, url, deafening)
        prompting = asyncio.ensure_future(first.prompt(text_of(deafening)))
        await until(lambda: calls_of(tmp_path, "deaf"))
        reason = await unavailable(opened(s, url, failing))
        await opened(s, url, later)
        prompted = await unavailable(prompting)  # settled when the process was ended

    assert "could not open a session" in reason
    assert "piece of work" in prompted
    assert len(agents_of(tmp_path)) == 2


async def test_a_broken_connection_while_an_option_is_set_ends_the_process(tmp_path: Path) -> None:
    """The agent answers the model's setting and then reads no more: the mode's cannot be sent,
    and the next open starts a new process."""
    registry = WorkRegistry()
    failing, later = pieces(tmp_path, registry, 2)
    profile = the_profile(tmp_path, {}, "--deaf-after", "session/set_config_option")

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
        await unavailable(opened(s, url, failing, Wanted(model="large")))
        await opened(s, url, later)  # its one setting, the mode, is answered

    assert [c["config_id"] for c in calls_of(tmp_path, "session/set_config_option")] == [
        "model",
        "mode",
    ]
    assert len(agents_of(tmp_path)) == 2


async def test_a_broken_connection_at_close_ends_the_process_and_the_next_open_works(
    tmp_path: Path,
) -> None:
    """The agent answers the session's one setting and then reads no more, but lives on: the
    session's close finds the connection broken and ends the process, so the next open starts a
    new one at once and does not fail first."""
    registry = WorkRegistry()
    first, later = pieces(tmp_path, registry, 2)
    profile = the_profile(
        tmp_path, {}, "--deaf-after", "session/set_config_option", "--outlives-its-input"
    )

    async with served(registry) as url, sessions_of(tmp_path, profile, deadlines=QUICK) as s:
        session = await opened(s, url, first)  # its one setting, the mode, is answered
        await within(session.close())
        await opened(s, url, later)

    assert len(agents_of(tmp_path)) == 2


async def test_opens_just_after_the_idle_agent_was_killed_and_the_next_ones_open(
    tmp_path: Path,
) -> None:
    """Opens at once, just after the idle agent was killed, each open a session or are
    unavailable; the next ones all open, on one new process."""
    registry = WorkRegistry()
    given = pieces(tmp_path, registry, AT_ONCE)

    async with served(registry) as url, sessions_of(tmp_path, the_profile(tmp_path, {})) as s:
        await within(s.ready([Wanted()]))
        (agent,) = agents_of(tmp_path)
        os.kill(agent, signal.SIGKILL)
        first = await within(
            asyncio.gather(*(opened(s, url, p) for p in given), return_exceptions=True)
        )
        second = await within(asyncio.gather(*(opened(s, url, p) for p in given)))

    assert [
        r for r in first if isinstance(r, BaseException) and not isinstance(r, AgentUnavailable)
    ] == []
    assert len(second) == AT_ONCE
    assert len(agents_of(tmp_path)) == 2


async def test_an_agent_that_does_not_answer_initialize_is_unavailable_by_the_deadline(
    tmp_path: Path,
) -> None:
    profile = replace(the_profile(tmp_path, {}), command=silent(tmp_path))

    async with sessions_of(tmp_path, profile, deadlines=UNANSWERED) as s:
        async with asyncio.timeout(BEYOND_S):
            reason = await unavailable(s.ready([Wanted()]))

    assert f"did not answer within {UNANSWERED.start_s:g} s" in reason


async def test_an_agent_that_ignores_the_end_of_its_input_and_sigterm_is_killed(
    tmp_path: Path,
) -> None:
    profile = replace(the_profile(tmp_path, {}), command=silent(tmp_path, stubborn=True))

    async with sessions_of(tmp_path, profile, deadlines=UNANSWERED) as s:
        async with asyncio.timeout(BEYOND_S):
            await unavailable(s.ready([Wanted()]))
        (agent,) = agents_of(tmp_path)
        left = left_of([agent])

    assert left == []


async def test_an_error_setting_a_config_option_is_unavailable_and_quotes_nothing(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    given = piece(tmp_path, registry, "behavior/Shop/behavior.after.0")
    profile = the_profile(tmp_path, {}, "--refuses-options")

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        reason = await unavailable(opened(s, url, given, Wanted(model="large")))

    assert "own words" not in reason
    assert "model" in reason


async def test_an_ending_that_is_cancelled_kills_the_group_before_the_cancel_goes_on() -> None:
    """The ending of a process that outlives its input is cancelled while it waits (as at the
    loop's shutdown): the group is killed first, so no agent is left behind."""
    process = await acp_process.spawn(
        [sys.executable, "-c", "import signal; signal.pause()"], {"PATH": os.environ["PATH"]}
    )
    try:
        ending = asyncio.ensure_future(acp_process.end(process, replace(QUICK, ending_s=BEYOND_S)))
        await until(lambda: process.stdin is not None and process.stdin.is_closing())
        ending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await within(ending)
        async with asyncio.timeout(BEYOND_S):
            code = await process.wait()
    finally:
        end_all([process.pid])
    left = await left_after([process.pid])

    assert code == -signal.SIGKILL
    assert left == []


async def test_an_ending_returns_within_its_bounds_while_a_process_outside_keeps_the_output(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """asyncio sees a process end only once every one of its pipes is closed: an ending past
    SIGTERM waits for that within `terminating_s`, and says so when it is not met."""
    caplog.set_level(logging.WARNING, logger="mage_infra.agents.acp_process")
    process = await acp_process.spawn(
        [sys.executable, "-c", HOLDS_ITS_OUTPUT], {"PATH": os.environ["PATH"]}
    )
    holders: list[int] = []
    try:
        assert process.stdout is not None
        holders = [int(await within(process.stdout.readline()))]
        async with asyncio.timeout(BEYOND_S):
            await acp_process.end(process, QUICK)
        code = process.returncode
    finally:
        end_all([*holders, process.pid])
    await within(process.wait())  # once the holder is gone, its output closes
    left = await left_after([*holders, process.pid])

    assert code == -signal.SIGKILL
    assert f"{process.pid} had not ended" in caplog.text
    assert left == []


async def test_a_start_that_is_cancelled_leaves_no_process(tmp_path: Path) -> None:
    profile = replace(the_profile(tmp_path, {}), command=silent(tmp_path))

    async with sessions_of(tmp_path, profile) as s:
        starting = asyncio.ensure_future(s.ready([Wanted()]))
        (agent,) = await until(lambda: agents_of(tmp_path))  # started, and not answering
        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await within(starting)
        left = left_of([agent])

    assert left == []


@pytest.mark.parametrize(
    "command",
    [("mage-no-such-agent",), (sys.executable, "-c", "print('hi')")],
    ids=["not on the path", "no ACP agent"],
)
async def test_the_dev_home_of_a_start_that_failed_is_removed(
    tmp_path: Path, temp_folder: Path, command: tuple[str, ...]
) -> None:
    profile = replace(the_profile(tmp_path, {}), command=command)

    async with sessions_of(tmp_path, profile, dev_home=True) as s:
        await unavailable(s.ready([Wanted()]))
        homes = homes_in(temp_folder)

    assert homes == []


async def test_the_dev_home_of_a_start_that_is_cancelled_is_removed(
    tmp_path: Path, temp_folder: Path
) -> None:
    profile = replace(the_profile(tmp_path, {}), command=silent(tmp_path))

    async with sessions_of(tmp_path, profile, dev_home=True) as s:
        starting = asyncio.ensure_future(s.ready([Wanted()]))
        await until(lambda: agents_of(tmp_path))  # started, and not answering
        made = homes_in(temp_folder)
        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await within(starting)
        homes = homes_in(temp_folder)

    assert len(made) == 1
    assert homes == []


FIRST_THEN_WITHOUT_DIRS = """\
import os, sys
from pathlib import Path

marker = Path(sys.argv[1])
flags = ["--no-additional-directories"] if marker.exists() else []
marker.touch()
os.execv(sys.executable, [sys.executable, *sys.argv[2:], *flags])
"""


async def test_a_restarted_agent_that_drops_additional_directories_omits_them_on_next_open(
    tmp_path: Path,
) -> None:
    registry = WorkRegistry()
    dying, later = pieces(tmp_path, registry, 2)
    extra = tmp_path / "extra"
    script: Script = {
        dying.message_id: [a_prompt(die(3))],
        later.message_id: [a_prompt(end())],
    }
    base = the_profile(tmp_path, script)
    profile = replace(
        base,
        command=(
            sys.executable,
            "-c",
            FIRST_THEN_WITHOUT_DIRS,
            str(tmp_path / "restarted"),
            *base.command[1:],
        ),
    )

    async with served(registry) as url, sessions_of(tmp_path, profile) as s:
        first = await opened(s, url, dying, additional_directories=(extra,))
        await unavailable(first.prompt(text_of(dying)))
        second = await opened(s, url, later, additional_directories=(extra,))
        answered = await within(second.prompt(text_of(later)))

    assert answered.stop == "ended"
    assert len(agents_of(tmp_path)) == 2
    first_new, second_new = calls_of(tmp_path, "session/new")
    assert first_new["additional_directories"] == [str(extra)]
    assert second_new["additional_directories"] is None
