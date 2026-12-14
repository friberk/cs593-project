"""A stand-in for a coding agent's sessions, for the unit tests of the runner of a piece of work
(`mage_infra.agents.runner`): `ScriptedSessions` plays a script of `agent_script` in process, on
the `Work` its token names, and keeps what it was asked for the tests to read; `CONTRACT` is the
script of the runner's contracts; `VirtualTime` is a time that passes only when something sleeps
through it. The toy's replay and the engine's tests go through the scripted ACP process instead."""

import asyncio
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mage_core.agents import AgentUnavailable, Usage
from pydantic import ValidationError

from mage_infra.agents.packet import WRITER_TOOL_NAMES
from mage_infra.agents.profiles import AgentProfile
from mage_infra.agents.reviewing import REVIEWER_TOOL_NAMES
from mage_infra.agents.session_options import check_offered, settings_of
from mage_infra.agents.sessions import (
    Asked,
    ContextUsageSnapshot,
    ObservedToolCall,
    Prompted,
    RateLimit,
    SessionObserver,
    ToolCallServer,
    ToolServer,
    Wanted,
)
from mage_infra.agents.work import WorkRegistry
from mage_infra.mcp.tools import WORK_TOOLS, Caller, refusal
from mage_infra.testing.agent_script import (
    REVIEW_KEY,
    PromptFailed,
    Script,
    Step,
    StepFailed,
    end,
    fail,
    hang,
    play,
    read,
    submit,
    tool,
    write,
)

TOKEN_VARIABLE = "MAGE_WORK_TOKEN"
WRITER_TOOLS = frozenset(WRITER_TOOL_NAMES)
REVIEWER_TOOLS = frozenset(REVIEWER_TOOL_NAMES)
_STOPS: Mapping[str, Any] = {
    "end_turn": "ended",
    "cancelled": "cancelled",
    "refusal": "refused",
    "max_tokens": "limit",
    "max_turn_requests": "limit",
}
_KINDS = {"shell": "execute", "web": "fetch", "agent": "other", "read": "read", "write": "edit"}
_PIECE = re.compile(r"^Piece of work: (.+)$", re.MULTILINE)
_REVIEW = re.compile(r"^Review of the piece of work: (.+)$", re.MULTILINE)
SELF_CANCELLED = "the prompt ends cancelled, by itself"
"""A `fail` step with this message makes `prompt` raise `CancelledError` of its own, as a session
whose prompt was cancelled from somewhere other than its caller."""


class ScriptedSession:
    """One session: the prompts it was sent, in order, whether it was closed, the calls of
    `cancel` and `close` it had, in order (`calls`), and `ended`, set once a prompt has
    ended."""

    def __init__(
        self,
        sessions: ScriptedSessions,
        cwd: Path,
        tools: ToolServer,
        wanted: Wanted,
        permit: Callable[[Asked], bool],
        additional_directories: tuple[Path, ...] = (),
        observer: SessionObserver | None = None,
    ) -> None:
        self.cwd, self.tools, self.wanted, self.permit = cwd, tools, wanted, permit
        self.additional_directories = additional_directories
        self.observer = observer
        self.prompts: list[str] = []
        self.closed = False
        self.calls: list[str] = []
        self.ended = asyncio.Event()
        self._sessions = sessions
        self._playing: asyncio.Task[str] | None = None

    def _emit_tool_call(self, event: ObservedToolCall) -> None:
        if self.observer is None:
            return
        try:
            self.observer.on_tool_call(event)
        except Exception:
            logging.getLogger(__name__).exception("observing a scripted tool call failed")

    def _emit_usage_update(self, snapshot: ContextUsageSnapshot) -> None:
        if self.observer is None:
            return
        try:
            self.observer.on_usage_update(snapshot)
        except Exception:
            logging.getLogger(__name__).exception("observing a scripted usage update failed")

    async def prompt(self, text: str) -> Prompted:
        self.prompts.append(text)
        raw_steps = self._sessions.next_prompt(text)
        steps: list[Step] = []
        for step in raw_steps:
            if step.get("kind") == "usage_update":
                self._emit_usage_update(
                    ContextUsageSnapshot(
                        used=int(step["used"]),
                        size=int(step["size"]),
                        cost_amount=step.get("cost_amount"),
                        cost_currency=step.get("cost_currency"),
                        timestamp=float(step.get("timestamp", time.time())),
                    )
                )
            else:
                steps.append(step)
        calls = 0
        asked_count = 0

        async def call_tool(name: str, arguments: Mapping[str, Any]) -> str:
            nonlocal calls
            calls += 1
            started_at = time.time()
            answer = await self._sessions.call(self.tools.env[TOKEN_VARIABLE], name, arguments)
            self._emit_tool_call(
                ObservedToolCall(
                    call_id=f"tool-{calls}",
                    server="mage",
                    tool_name=name,
                    status="completed",
                    started_at=started_at,
                    total_ms=0.0,
                    locations=(),
                )
            )
            return answer

        async def ask_permission(step: Step) -> bool:
            nonlocal asked_count
            asked_count += 1
            started_at = time.time()
            wanted_kind = step["ask"]
            raw_target = str(step["target"])
            if wanted_kind == "tool":
                server_name, _, tool_name = raw_target.partition("/")
                asked = Asked("execute", (), server_name, tool_name)
                allowed = self.permit(asked)
                server: ToolCallServer = "mage" if server_name == self.tools.name else "unknown"
                observed_name = tool_name if server == "mage" else f"{server_name}:{tool_name}"
                locations: tuple[str, ...] = ()
            else:
                acp_kind = _KINDS[wanted_kind]
                target = (self.cwd / raw_target).resolve()
                paths = (target,) if wanted_kind in ("read", "write") else ()
                allowed = self.permit(Asked(acp_kind, paths, None, None))
                server = "unknown" if acp_kind == "other" else "agent"
                observed_name = acp_kind
                locations = (raw_target,) if wanted_kind in ("read", "write") else ()
            self._emit_tool_call(
                ObservedToolCall(
                    call_id=f"ask-{asked_count}",
                    server=server,
                    tool_name=observed_name,
                    status="completed" if allowed else "failed",
                    started_at=started_at,
                    total_ms=0.0,
                    locations=locations,
                )
            )
            return allowed

        playing = self._playing = asyncio.create_task(
            play(steps, cwd=self.cwd, call_tool=call_tool, ask_permission=ask_permission)
        )
        try:
            stop = await playing
        except asyncio.CancelledError:
            if (current := asyncio.current_task()) is not None and current.cancelling():
                raise  # the prompt's own caller was cancelled, not the prompt
            if self._sessions.cancel_fails is not None:  # as the adapter's, whose process it ended
                raise AgentUnavailable(self._sessions.cancel_fails) from None
            return Prompted("cancelled", Usage(prompts=1, tool_calls=calls))
        except PromptFailed as failed:
            if str(failed) == SELF_CANCELLED:
                raise asyncio.CancelledError from failed
            if any(mark in str(failed) for mark in self._sessions.rate_limit_marks):
                raise RateLimit(str(failed)) from failed
            raise
        finally:
            self.ended.set()
        return Prompted(_STOPS.get(stop, "ended"), Usage(prompts=1, tool_calls=calls))

    async def cancel(self) -> None:
        self.calls.append("cancel")
        await self._stopped()
        if self._sessions.cancel_fails is not None:
            raise AgentUnavailable(self._sessions.cancel_fails)

    async def close(self) -> None:
        self.calls.append("close")
        self.closed = True
        await self._stopped()
        if self._sessions.close_fails is not None:
            raise RuntimeError(self._sessions.close_fails)

    async def _stopped(self) -> None:
        playing = self._playing
        if playing is not None and not playing.done():
            playing.cancel()
            await asyncio.wait((playing,))


class ScriptedSessions:
    """An `AgentSessions` that plays `script` (a message id's prompts, in order, across its
    sessions: a piece of work entered again plays its next prompt; a reviewer's prompts are the
    entry `<id>#review`, `next_prompt`) on the `Work` that the token in
    its tool server's environment names in `registry`. A `fail` step whose message holds one of
    `rate_limit_marks` is a rate limit; `ready` raises `AgentUnavailable(unavailable)` when it is
    given, a session's `close` raises `RuntimeError(close_fails)` once closed, and its `cancel`
    raises `AgentUnavailable(cancel_fails)` once its prompt has settled, with the same error, as
    the ACP adapter's prompt does once a cancel that failed has ended the process. It keeps the
    sessions it opened (`opened`), the most of them open at once (`most_at_once`) and what
    `ready` was asked for (`wanted`)."""

    def __init__(
        self,
        script: Script,
        registry: WorkRegistry,
        *,
        rate_limit_marks: tuple[str, ...] = (),
        unavailable: str | None = None,
        close_fails: str | None = None,
        cancel_fails: str | None = None,
        supports_additional_directories: bool = True,
        config_options: Mapping[str, Sequence[str]] | None = None,
        profile: AgentProfile | None = None,
    ) -> None:
        self.rate_limit_marks = rate_limit_marks
        self.close_fails = close_fails
        self.cancel_fails = cancel_fails
        self.supports_additional_directories = supports_additional_directories
        self.opened: list[ScriptedSession] = []
        self.most_at_once = 0
        self.wanted: tuple[Wanted, ...] = ()
        self._script = script
        self._registry = registry
        self._unavailable = unavailable
        self._config_options = (
            None
            if config_options is None
            else {option: tuple(values) for option, values in config_options.items()}
        )
        self._profile = profile or AgentProfile(
            name="scripted",
            command=(),
            model_option="model",
            effort_option="effort",
            mode_option="mode",
        )
        self._next: dict[str, int] = {}

    async def ready(self, wanted: Sequence[Wanted]) -> None:
        self.wanted = tuple(wanted)
        if self._unavailable is not None:
            raise AgentUnavailable(self._unavailable)
        if self._config_options is not None:
            for one in wanted:
                check_offered(
                    self._profile.name, self._config_options, settings_of(self._profile, one)
                )

    async def open(
        self,
        *,
        cwd: Path,
        tools: ToolServer,
        wanted: Wanted,
        permit: Callable[[Asked], bool],
        additional_directories: Sequence[Path] = (),
        observer: SessionObserver | None = None,
    ) -> ScriptedSession:
        if self._config_options is not None:
            check_offered(
                self._profile.name, self._config_options, settings_of(self._profile, wanted)
            )
        passed = tuple(additional_directories) if self.supports_additional_directories else ()
        session = ScriptedSession(self, cwd, tools, wanted, permit, passed, observer=observer)
        self.opened.append(session)
        self.most_at_once = max(self.most_at_once, sum(not s.closed for s in self.opened))
        return session

    async def close(self) -> None:
        for session in self.opened:
            await session.close()

    def next_prompt(self, text: str) -> Sequence[Step]:
        """The steps of the next prompt of the piece of work the prompt's first line names: a
        review's line (`Review of the piece of work: <id>`) plays the entry `<id>#review`, counted
        apart from the writer's. An entry the script does not have, or has no more prompts of,
        fails the prompt (`StepFailed`), a review's as an unknown id's."""
        if (review := _REVIEW.search(text)) is not None:
            message_id = f"{review.group(1)}{REVIEW_KEY}"
        elif (found := _PIECE.search(text)) is not None:
            message_id = found.group(1)
        else:
            raise StepFailed("the prompt names no piece of work")
        n = self._next.get(message_id, 0)
        prompts = self._script.get(message_id, ())
        if n >= len(prompts):
            raise StepFailed(f"the script has no prompt {n + 1} for {message_id}")
        self._next[message_id] = n + 1
        return prompts[n]

    async def call(self, token: str, name: str, arguments: Mapping[str, Any]) -> str:
        """A work tool, as MAGE's work server answers it for the token's audience."""
        found = self._registry.find(token)
        if found is None:
            raise StepFailed("the session's token names no piece of work")
        work, reviewer = found
        if name not in (REVIEWER_TOOLS if reviewer else WRITER_TOOLS):
            return f"There is no tool `{name}`."
        (chosen,) = (t for t in WORK_TOOLS if t.name == name)
        try:
            given = chosen.arguments.model_validate(arguments)
        except ValidationError as error:
            return refusal(chosen, error)
        answer = await chosen.handler(Caller("review" if reviewer else "work", work), given)
        if not isinstance(answer, str):
            raise TypeError(f"work tool {name} returned structured output unexpectedly")
        return answer


class VirtualTime:
    """A runner's time in a unit test (`clock`, `now`, `sleep`): it passes only when something
    sleeps through `sleep`, which first lets every other task run (`YIELDS` turns of the loop, more
    than a scripted prompt takes), then moves the time to its own end; or when a test moves it
    (`advance`). `now` is the wall time, `clock` plus a fixed start."""

    YIELDS = 50

    def __init__(self, wall: float = 1_800_000_000.0) -> None:
        self._t = 0.0
        self._wall = wall

    def clock(self) -> float:
        return self._t

    def now(self) -> float:
        return self._wall + self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds

    async def sleep(self, seconds: float) -> None:
        until = self._t + seconds
        for _ in range(self.YIELDS):
            await asyncio.sleep(0)
        self._t = max(self._t, until)


ANSWER = "answer.txt"  # `mage_core.testing.agents.CHECKED_FILE`, which this package may not import
RIGHT: Mapping[str, Any] = {"answer": "right"}
WRONG: Mapping[str, Any] = {"answer": "wrong"}
BLOCKED_REASON = "The repository holds no file this part realizes."  # the contract's
RATE_LIMITED = "rate limit reached, try again later"


def _submitted(result: Mapping[str, Any]) -> Step:
    """A submission whose answer the step does not hold to anything."""
    return tool("submit", result=dict(result))


def _right() -> list[Step]:
    return [write(ANSWER, "right"), submit(RIGHT)]


CONTRACT: Script = {
    # AgentRunnerContract, by message id (the scenario, with dashes for spaces)
    "pass": [[*_right(), end()]],
    "retry": [
        [write(ANSWER, "wrong"), _submitted(RIGHT), write(ANSWER, "right"), _submitted(RIGHT)]
    ],
    "never": [[write(ANSWER, "wrong"), _submitted(WRONG), _submitted(WRONG)], [end()]],
    "never-again": [[write(ANSWER, "wrong"), _submitted(WRONG), _submitted(WRONG)], [end()]],
    "endless": [[write(ANSWER, "right"), read(ANSWER)], [read(ANSWER)]],
    # WorkEndingsContract
    "blocked": [[tool("blocked", reason=BLOCKED_REASON, expect="Recorded")]],
    "refused-once": [
        [write(ANSWER, "right"), submit(WRONG, expect="cannot keep"), submit(RIGHT), end()]
    ],
    # PiecesOfWorkContract
    "one-repair": [[write(ANSWER, "wrong"), submit(RIGHT, expect="1 problem"), *_right(), end()]],
    "outside": [
        [write("outside.txt", "changed"), write(ANSWER, "right"), submit(RIGHT, expect="put back")]
    ],
    "after-accepted": [[*_right(), write(ANSWER, "changed after it was accepted"), end()]],
    "no-progress": [
        [
            write(ANSWER, "wrong"),
            submit(WRONG, expect="Repair them"),
            submit(WRONG, expect="No further repair"),
            end(),
        ]
    ],
    "cycle": [
        [
            write(ANSWER, "wrong"),
            submit(WRONG, expect="Repair them"),
            write(ANSWER, "other"),
            submit(WRONG, expect="Repair them"),
            write(ANSWER, "wrong"),
            submit(WRONG, expect="No further repair"),
            end(),
        ]
    ],
    "hangs": [[write(ANSWER, "wrong"), submit(WRONG, expect="Repair them"), hang()]],
    "rate-limited": [[fail(RATE_LIMITED)], [*_right(), end()]],
    "rate-limited-always": [[fail(RATE_LIMITED)]] * 30,
    "asked-twice": [
        [
            write(ANSWER, "right"),
            submit(RIGHT, expect="still checking"),
            tool("check"),
            submit(RIGHT, expect="accepted"),
            end(),
        ]
    ],
    "cut-off": [
        [write(ANSWER, "wrong"), write("stray.txt", "stray"), tool("check"), hang()],
        [*_right(), end()],
    ],
}
"""The script of the runner's contracts (`mage_core.testing.agents`): what the agent does in
each of their scenarios, by the message id the contract's request gives it."""
