"""The runner of a piece of work (design section 6): one call of the agent port is one session of
a coding agent, reached through the protocols of `mage_infra.agents.sessions`, and one `Work`
(`mage_infra.agents.work`) that the session's tools move from inside and the runner from outside.

`enter` says whether a piece of work's record keeps its result, and else puts the checkout back
to the image saved for the message id (a piece of work entered again): before the flow computes
anything of the request. `run_turn` returns the result a finished record keeps, with no session.
Else it takes the image and saves it, registers the work, opens the session and prompts it with
the packet. A prompt
that ends while a submission is checked waits for the check, and the session is told what it
found when the work takes a submission again; one that ends in the work's first phase with
nothing accepted is reminded, `reminders` times. It then settles the work, runs its steps when
the work was accepted, maps the outcome to the ending, which the record keeps, ends the work and
closes the session. One piece's prompts and time are `mage_infra.agents.piece`'s."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from functools import partial

from mage_core.agents import (
    AgentUnavailable,
    CallSliceQuery,
    CheckoutText,
    EvidenceQuery,
    ExactChecks,
    GraphContextQuery,
    OwedItemsQuery,
    SpecVerdicts,
    TurnRequest,
    TurnResult,
    Usage,
)

from mage_infra.agents import image, packet
from mage_infra.agents import record as records
from mage_infra.agents.piece import (
    Pace,
    Piece,
    RunnerSettings,
    additional_directories_for,
    validate_stage_effort,
    writer_wanted_for,
)
from mage_infra.agents.record import Record
from mage_infra.agents.review import objected, said
from mage_infra.agents.reviewing import Permits, RecordObserver, review
from mage_infra.agents.sessions import AgentSessions, Session, ToolServer, Wanted
from mage_infra.agents.work import ACCEPTED, Functions, Outcome, Work, WorkRegistry

BEFORE = "before"  # among a piece of work's images: its checkout as the flow left it

_log = logging.getLogger(__name__)


Step = Callable[[Piece], Awaitable[None]]


def steps_for(
    settings: RunnerSettings,
    sessions: AgentSessions,
    registry: WorkRegistry,
    tools: Callable[[str], ToolServer],
    permits: Permits,
    review_mode: str | None,
) -> tuple[Step, ...]:
    """The steps after an accepted piece of work, as `settings` has them: the review unless
    `review` is `off` (`review_mode` is the agent's mode for a reviewer, from its profile)."""
    if settings.review == "off":
        return ()
    return (
        partial(
            review,
            sessions=sessions,
            registry=registry,
            settings=settings,
            tools=tools,
            permits=permits,
            review_mode=review_mode,
        ),
    )


class SessionRunner:
    """An `AgentRunner` over a coding agent's sessions (see the module's docstring). `tools(token)`
    is the tool server of one token, `permits` what the session may be allowed, `steps` what runs
    after an accepted work, and `tool_name` how the agent names a tool of a server."""

    def __init__(
        self,
        sessions: AgentSessions,
        registry: WorkRegistry,
        settings: RunnerSettings,
        *,
        tools: Callable[[str], ToolServer],
        permits: Permits,
        steps: Sequence[Step] = (),
        tool_name: str = "{tool}",
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._sessions = sessions
        self._registry = registry
        self._settings = settings
        self._tools = tools
        self._permits = permits
        self._steps = tuple(steps)
        self._tool_name = tool_name
        self._clock = clock
        self._now = now
        self._sleep = sleep
        self._slots = asyncio.Semaphore(settings.sessions_at_once)

    async def ready(self) -> None:
        try:
            validated = validate_stage_effort(self._settings.stage_effort)
        except ValueError as error:
            raise AgentUnavailable(str(error)) from None
        writer = self._settings.writer
        wanted: list[Wanted] = [writer, self._settings.reviewer]
        seen_efforts: set[str | None] = {writer.effort}
        for effort in validated.values():
            if effort not in seen_efforts:
                seen_efforts.add(effort)
                wanted.append(replace(writer, effort=effort))
        await self._sessions.ready(tuple(wanted))

    async def enter(self, request: TurnRequest) -> bool:
        saved = records.read(request)
        if saved is not None and saved.result is not None:
            return True
        kept = image.load(image.saved_in(request) / BEFORE)
        if kept is not None:
            image.put_back(request.checkout, kept)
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
        saved = records.read(request)
        if saved is not None and saved.result is not None:
            return records.turn_result(saved.result)
        queued_at = self._clock()
        async with self._slots:
            queue_wait_ms = max(0.0, (self._clock() - queued_at) * 1000.0)
            return await self._run(
                request,
                Functions(
                    exact_checks,
                    request.quick_checks,
                    graph_evidence,
                    owed_items=owed_items,
                    graph_context=graph_context,
                    call_slice=call_slice,
                ),
                None if saved is None else saved.rate_limited_at,
                review_facts,
                spec_verdicts=spec_verdicts,
                queue_wait_ms=queue_wait_ms,
            )

    async def _run(
        self,
        request: TurnRequest,
        functions: Functions,
        rate_limited_at: float | None,
        review_facts: CheckoutText | None,
        *,
        spec_verdicts: SpecVerdicts | None = None,
        queue_wait_ms: float | None = None,
    ) -> TurnResult:
        """The piece of work, once it has its slot (see the module's docstring)."""
        wanted = writer_wanted_for(request, self._settings)
        folder = image.saved_in(request) / BEFORE
        before = image.take(request.checkout)
        image.save(folder, before)
        context = await packet.assemble(request, functions.graph_evidence)
        record = Record(
            request.message_id,
            request.thread_id,
            context.characters,
            caps_hit=dict(context.caps_hit),
            presented_files=list(context.presented_files),
            effective_effort=wanted.effort,
            started_at=self._now(),
            rate_limited_at=rate_limited_at,
            queue_wait_ms=queue_wait_ms,
        )
        records.save(request, record)
        work = Work(
            request,
            functions,
            record,
            before=before,
            tool_wait_s=self._settings.tool_wait_s,
            clock=self._clock,
        )
        token = self._registry.register(work)
        session: Session | None = None
        try:
            tools = self._tools(token)
            session = await self._sessions.open(
                cwd=request.checkout,
                tools=tools,
                wanted=wanted,
                permit=self._permits(request, tools),
                additional_directories=additional_directories_for(request, self._settings),
                observer=RecordObserver(request, record, "writer", work=work),
            )
            limit_s = (
                self._settings.spec_work_limit_s
                if request.work_limit_kind == "specification"
                else self._settings.work_limit_s
            )
            named = self._named(tools)
            pace = Pace(self._settings, named, limit_s, self._clock, self._now, self._sleep)
            piece = Piece(
                request,
                functions,
                review_facts,
                work,
                session,
                record,
                Usage(),
                pace,
                spec_verdicts=spec_verdicts,
            )
            await piece.prompt(
                f"{packet.header(request, named)}\n\n{context.human}\n\n{context.system}"
            )
            await work.settle()
            if work.outcome().kind == "accepted":
                for step in self._steps:
                    await step(piece)
            record.ended_at = self._now()
            ended = records.end(request, record, _ending(work.outcome(), piece.usage, record))
        except Exception as error:
            record.ended_at = self._now()
            if record.error is None:  # the reason `Work.fail` recorded stays
                record.error = _why(error)
            records.save(request, record)
            raise
        finally:
            self._registry.close(work)
            if session is not None:
                await _closed(session, request)
        return ended

    def _named(self, tools: ToolServer) -> Callable[[str], str]:
        def named(tool: str) -> str:
            return self._tool_name.format(server=tools.name, tool=tool)

        return named


async def _closed(session: Session, request: TurnRequest) -> None:
    """`session` closed; an error of its `close` is logged, since the ending stands."""
    try:
        await session.close()
    except Exception as error:
        _log.warning("the session of %s did not close: %r", request.message_id, error)


def _why(error: Exception) -> str:
    """What the record keeps of the error that ended a piece of work: an `AgentUnavailable` with
    its reason, which is written for a person; any other by its class alone, since a prompt's own
    error may quote the agent."""
    if isinstance(error, AgentUnavailable):
        return f"{type(error).__name__}: {error.reason}"
    return type(error).__name__


def _ending(outcome: Outcome, usage: Usage, record: Record) -> TurnResult:
    """The ending of the outcome. Its objections are every answer that refused a submission, in
    order, then what the review said (`review.said`: each of its objections with what became of
    it). An accepted work whose review left an objection open (`review.objected`, whatever its
    verdict's word) ends `unsatisfied`, with the last of them as its feedback and the accepted
    result."""
    refused = (
        str(given["answer"])
        for given in record.submissions
        if not str(given["answer"]).startswith(ACCEPTED)
    )
    told, still_open = said(record)
    objections = (*refused, *told)
    match outcome.kind:
        case "accepted" if objected(record.objections):
            return TurnResult("unsatisfied", outcome.result, still_open[-1], usage, objections)
        case "accepted":
            return TurnResult("satisfied", outcome.result, None, usage, objections)
        case "opened" | "stuck":
            return TurnResult("unsatisfied", outcome.result, outcome.feedback, usage, objections)
        case "nothing":
            return TurnResult("failed", None, None, usage, objections)
        case "blocked":
            return TurnResult("blocked", None, outcome.feedback, usage, objections)
