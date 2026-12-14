"""One piece of work's prompts and time (design section 6): `Piece` sends a session its prompts
within the piece's limit, waits out the agent's rate limits within their patience, waits for a
check the work still runs, and counts what the prompts used. `RunnerSettings`, which `Pace`
reads, is here, so that `mage_infra.agents.runner`, which runs a piece, imports this module
without a cycle."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from mage_core.agents import (
    AgentRateLimited,
    AgentUnavailable,
    CheckoutText,
    SpecVerdicts,
    TurnRequest,
    Usage,
)
from mage_modeling.stages import STAGES

from mage_infra.agents import packet
from mage_infra.agents import record as records
from mage_infra.agents.record import Record
from mage_infra.agents.sessions import Prompted, RateLimit, Session, Wanted
from mage_infra.agents.work import ANSWERS, Functions, Work
from mage_infra.skills import packaged_skills_root

ReviewSetting = Literal["all", "behavior-specification", "off"]
AcpAdditionalDirsSetting = Literal["off", "packaged"]

FIRST_WAIT_S = 10.0  # the first wait for an agent's rate limit; each next one is twice as long,
LONGEST_WAIT_S = 300.0  # up to this
WRITER_STAGES: frozenset[str] = frozenset(
    name for name, stage in STAGES.items() if stage.before is not None or stage.after is not None
)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunnerSettings:
    writer: Wanted = field(default_factory=Wanted)
    reviewer: Wanted = field(default_factory=Wanted)
    sessions_at_once: int = 4
    tool_wait_s: float = 45.0  # the profile's, given by whoever builds the runner (C4)
    work_limit_s: float = 600.0
    spec_work_limit_s: float = 1200.0
    settle_s: float = 5.0
    reminders: int = 1
    rate_limit_patience_s: float = 1800.0
    review: ReviewSetting = "behavior-specification"
    acp_additional_dirs: AcpAdditionalDirsSetting = "off"
    stage_effort: Mapping[str, str] = field(default_factory=dict[str, str])


def validate_stage_effort(stage_effort: Mapping[str, str]) -> dict[str, str]:
    """Validate and normalize per-stage writer effort overrides against `WRITER_STAGES`."""
    valid_list = ", ".join(sorted(WRITER_STAGES))
    normalized: dict[str, str] = {}
    for raw_stage, raw_effort in stage_effort.items():
        stage = raw_stage.strip()
        effort = raw_effort.strip()
        if not stage:
            raise ValueError("stage name in stage_effort must not be empty")
        if stage in normalized:
            raise ValueError(f"duplicate stage {stage!r} in stage_effort")
        if stage not in STAGES:
            raise ValueError(
                f"unknown stage {stage!r} in stage_effort; valid writer stages are: {valid_list}"
            )
        if stage not in WRITER_STAGES:
            raise ValueError(
                f"stage {stage!r} has no writer session; valid writer stages are: {valid_list}"
            )
        if not effort:
            raise ValueError(f"effort for stage {stage!r} in stage_effort must not be empty")
        normalized[stage] = effort
    return normalized


def writer_wanted_for(request: TurnRequest, settings: RunnerSettings) -> Wanted:
    """`settings.writer` with `settings.stage_effort[request.stage]` applied when configured."""
    override = settings.stage_effort.get(request.stage)
    if override is None:
        return settings.writer
    return replace(settings.writer, effort=override)


def additional_directories_for(request: TurnRequest, settings: RunnerSettings) -> tuple[Path, ...]:
    """The additional directories a session is opened with: the packaged skills folder only when
    `settings.acp_additional_dirs == 'packaged'` and `request.skills` is non-empty; never
    `request.repository`."""
    if settings.acp_additional_dirs == "packaged" and request.skills:
        return (packaged_skills_root().resolve(),)
    return ()


@dataclass(frozen=True)
class Pace:
    """What the prompts of one piece of work are worded and timed by: the runner's settings, the
    agent's own name for each of MAGE's tools, the piece's limit, and the runner's time."""

    settings: RunnerSettings
    named: Callable[[str], str]
    limit_s: float
    clock: Callable[[], float]
    now: Callable[[], float]
    sleep: Callable[[float], Awaitable[None]]


@dataclass
class Piece:
    """One call of the port, as the steps share it."""

    request: TurnRequest
    functions: Functions  # the checks and the evidence of this call
    review_facts: CheckoutText | None  # run_turn's argument
    work: Work
    session: Session
    record: Record
    usage: Usage
    pace: Pace = field(repr=False)
    used_s: float = 0.0  # of the limit: the time its prompts took
    patience_until: float | None = None  # by `clock`, once it has met a rate limit
    writer_usage: Usage = field(default_factory=Usage)
    reviewer_usage: Usage | None = None
    spec_verdicts: SpecVerdicts | None = None

    async def prompt(self, text: str) -> None:
        """Sends `text` to the session. Once a prompt has ended with a submission still checked
        (or checked after it ended, before any call had the answer), waits for the check
        (`_checked`), and tells the session what it found when the work takes a submission
        again; once one has ended in the work's first phase with nothing accepted, reminds it,
        `reminders` times. A prompt the agent's rate limit refused is waited for and sent again
        (`_waited_out`) only while the work is `working`, else it is over; a prompt is cancelled at
        the piece's limit, and the work stopped, or `settle_s` after the work stopped taking
        submissions. Only the time inside the prompts and the waits for a check counts towards
        the limit."""
        await self._sent(text)
        reminded = 0
        while True:
            work = self.work
            answer = await self._checked()
            if answer is not None and _taking(work):
                await self._sent(f"MAGE has checked what you submitted:\n\n{answer}")
            elif answer is None and work.state == "working" and work.phase == "work":
                if reminded == self.pace.settings.reminders:
                    return
                reminded += 1
                await self._sent(_reminder(self.pace.named))
            else:
                return

    async def ask(self, session: Session, text: str, answered: Callable[[], bool]) -> None:
        """Sends `text` to `session`, another session of this piece of work (the reviewer's), as
        `prompt` sends the writer's but under the review's first line (`packet.review_line`),
        within the same limit and patience: a prompt the agent's rate limit refused is waited for
        and sent again until `answered()`, and once it is, the prompt is cancelled `settle_s`
        after. No check is waited for and nothing is reminded."""
        await self._sent(text, session, answered)

    async def _sent(
        self, text: str, session: Session | None = None, answered: Callable[[], bool] | None = None
    ) -> None:
        """`text` sent to `session` (the writer's when None) under its first line; `answered`
        says when that session's answer is in (for the writer's: once the work no longer takes a
        submission). A rate limit met once the answer is in ends the prompt; for the writer's,
        once the work is not `working` (accepted, over, or checked: `prompt` waits for the
        check)."""
        first = packet.piece_line if session is None else packet.review_line
        told = f"{first(self.request.message_id)}\n\n{text}"
        to = self.session if session is None else session
        taken = answered or (lambda: not _taking(self.work))
        given = answered or (lambda: self.work.state != "working")
        wait = FIRST_WAIT_S
        while True:
            if self.used_s >= self.pace.limit_s:
                self.work.stop()
                return
            try:
                prompted = await self._watched(told, to, taken)
            except RateLimit:
                if given():
                    self._record_usage(
                        Prompted("cancelled", Usage()), is_reviewer=session is not None
                    )
                    return
                await self._waited_out(wait)
                wait = min(2 * wait, LONGEST_WAIT_S)
                continue
            if self.record.rate_limited_at is not None:  # the patience starts again
                self.record.rate_limited_at = self.patience_until = None
            self._record_usage(prompted, is_reviewer=session is not None)
            return

    def _record_usage(self, prompted: Prompted, *, is_reviewer: bool) -> None:
        """Accumulate combined and role-split usage on the piece and its record."""
        self.usage = _added(self.usage, prompted)
        if is_reviewer:
            self.reviewer_usage = _added(self.reviewer_usage or Usage(), prompted)
            self.record.reviewer_usage = records.usage_dict(self.reviewer_usage)
        else:
            self.writer_usage = _added(self.writer_usage, prompted)
            self.record.writer_usage = records.usage_dict(self.writer_usage)
        records.save(self.request, self.record)

    async def _checked(self) -> str | None:
        """The answer of the check the work waits on (`Work.checked`), waited for within what is
        left of the piece's limit; at the limit the work is stopped, and there is none."""
        pace = self.pace
        started = pace.clock()
        deadline = started + pace.limit_s - self.used_s
        checking = asyncio.ensure_future(self.work.checked())
        try:
            while not checking.done():
                at = pace.clock()
                if at >= deadline:
                    self.work.stop()
                    return None
                await _until(checking, pace.sleep(deadline - at))
            return checking.result()
        finally:
            await _stopped(checking)
            self.used_s += pace.clock() - started

    async def _watched(self, text: str, session: Session, answered: Callable[[], bool]) -> Prompted:
        """`session`'s answer to `text`, the prompt cancelled at the limit (the work stopped
        first) or once `settle_s` has passed since its answer was in (`answered`)."""
        pace = self.pace
        started = pace.clock()
        deadline = started + pace.limit_s - self.used_s
        prompting = asyncio.ensure_future(session.prompt(text))
        over: float | None = None  # when the answer was first seen to be in
        try:
            while not prompting.done():
                at = pace.clock()
                if over is None and answered():
                    over = at
                if at >= deadline:
                    self.work.stop()
                    return await self._cancelled(session, prompting)
                if over is not None and at - over >= pace.settings.settle_s:
                    return await self._cancelled(session, prompting, answered=True)
                wake = min(deadline, (at if over is None else over) + pace.settings.settle_s)
                await _until(prompting, pace.sleep(wake - at))
            if prompting.cancelled():  # by the session itself, not by the run
                return Prompted("cancelled", Usage())
            return prompting.result()
        except asyncio.CancelledError:  # the run is cancelled: so is its prompt, first
            try:
                await self._cancelled(session, prompting)
            except Exception as error:  # the cancellation goes on, whatever the prompt raised
                _log.warning("the cancelled prompt of %s raised %r", self.request.message_id, error)
            raise
        finally:
            self.used_s += pace.clock() - started

    async def _cancelled(
        self, session: Session, prompting: asyncio.Future[Prompted], *, answered: bool = False
    ) -> Prompted:
        """The prompt's answer once `session` has cancelled it; one that ended cancelled, or
        with a rate limit, answers nothing. When the session's answer was already in
        (`answered`), a cancel the agent could not be brought to (`AgentUnavailable`, its
        prompt settled) is logged by its class, and the piece goes on with what it has: the
        answer stands, whatever became of the prompt. A cancel that raises has the prompt's own
        error read (`_read_once_settled`): the cancel's is the one that goes on."""
        try:
            await session.cancel()
        except Exception as error:
            _read_once_settled(prompting)
            if not (answered and isinstance(error, AgentUnavailable)):
                raise
            _log.warning(
                "the prompt of %s, whose answer was in, was not cancelled: %s",
                self.request.message_id,
                type(error).__name__,
            )
            await asyncio.wait((prompting,))
            if prompting.cancelled() or prompting.exception() is not None:
                return Prompted("cancelled", Usage())
            return prompting.result()
        await asyncio.wait((prompting,))
        if prompting.cancelled() or isinstance(prompting.exception(), RateLimit):
            return Prompted("cancelled", Usage())
        return prompting.result()

    async def _waited_out(self, wait: float) -> None:
        """Waits `wait` for the agent's rate limit, within the patience that runs from the first
        rate limit since a prompt was last answered (kept in the record as wall time until one
        is, so that an engine started again goes on with it); past it, `AgentRateLimited`."""
        pace, record = self.pace, self.record
        if record.rate_limited_at is None:
            record.rate_limited_at = pace.now()
            records.save(self.request, record)
        patience = pace.settings.rate_limit_patience_s
        if self.patience_until is None:
            spent = max(0.0, pace.now() - record.rate_limited_at)
            self.patience_until = pace.clock() + patience - spent
        left = self.patience_until - pace.clock()
        if left <= 0:
            raise AgentRateLimited(patience - left)
        await pace.sleep(min(wait, left))


async def _until(task: asyncio.Future[Any], sleep: Awaitable[None]) -> None:
    """Until `task` ends or `sleep` has slept, whichever comes first; the sleep is stopped."""
    sleeping = asyncio.ensure_future(sleep)
    try:
        await asyncio.wait((task, sleeping), return_when=asyncio.FIRST_COMPLETED)
    finally:
        await _stopped(sleeping)


def _read_once_settled(task: asyncio.Future[Any]) -> None:
    """Reads `task`'s error once it has settled, now or later, so that asyncio does not log it as
    never retrieved when the task is gone."""
    task.add_done_callback(lambda done: done.cancelled() or done.exception())


async def _stopped(task: asyncio.Future[Any]) -> None:
    """`task` cancelled, unless it has ended, and ended."""
    if not task.done():
        task.cancel()
        await asyncio.wait((task,))


def _taking(work: Work) -> bool:
    """Whether the work still takes a submission."""
    return "submit" in ANSWERS[work.state]


def _reminder(named: Callable[[str], str]) -> str:
    return (
        "Nothing you submitted in this piece of work has been accepted, and the work is not "
        f"over. Finish it, then call `{named('submit')}` with your result; if you cannot do it, "
        f"call `{named('blocked')}` and say why."
    )


def _plus(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else a + b


def _added(usage: Usage, prompted: Prompted) -> Usage:
    """`usage` with one more prompt the agent answered, and what it reported of it; a prompt that
    reported nothing is counted, so that the sums are known to fall short."""
    more = prompted.usage
    silent = (
        more.tokens is None
        and more.cached_tokens is None
        and more.output_tokens is None
        and more.fresh_input_tokens is None
    )
    return Usage(
        usage.prompts + 1,
        usage.tool_calls + more.tool_calls,
        _plus(usage.tokens, more.tokens),
        _plus(usage.cached_tokens, more.cached_tokens),
        _plus(usage.output_tokens, more.output_tokens),
        usage.unreported_prompts + more.unreported_prompts + silent,
        fresh_input_tokens=_plus(usage.fresh_input_tokens, more.fresh_input_tokens),
    )
