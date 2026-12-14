"""Recording run state and events: `RunRecorder` is the only writer of both (ADR 0016). No IO beyond
the ports it is given."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from mage_core.clock import Clock
from mage_core.events import EventType, NewEvent, RunEventLog
from mage_core.index.model import IndexChange, IndexPhase
from mage_core.json import JsonValue
from mage_core.runs import Run, RunError, RunId, RunNotFound, RunStatus, RunStore, StepStatus

logger = logging.getLogger(__name__)

type _Transition = Callable[[Run, datetime], Run]
type _EventFor = Callable[[Run], NewEvent | None]


class ProgressThrottle:
    """Admits at most one progress report per `interval_s` for each step of each run.

    The first report of a step and its final count (`done >= total`) are always admitted.
    """

    def __init__(self, clock: Clock, interval_s: float = 0.25) -> None:
        self._clock = clock
        self._interval_s = interval_s
        self._last: dict[tuple[RunId, str], float] = {}

    def admit(self, run_id: RunId, step: str, done: int, total: int | None) -> bool:
        now = self._clock.monotonic()
        last = self._last.get((run_id, step))
        final = total is not None and done >= total
        if last is not None and not final and now - last < self._interval_s:
            return False
        self._last[(run_id, step)] = now
        return True

    def reset(self, run_id: RunId, step: str) -> None:
        """Forgets the step's last report, so the next one, a fresh execution's first, is
        admitted."""
        self._last.pop((run_id, step), None)


class RunRecorder:
    """The only writer of run state and run events, called from inside idempotent steps.

    A run method loads the run, applies its transition, saves the run if it changed, then appends
    the event that describes the run *as it now is*, under that event's dedupe key. So every method
    is idempotent: a replayed call (a step resumed after a crash) saves nothing new and its event
    is deduplicated, and a crash between the save and the append is repaired by the replay.

    Transitions never change a terminal run, so nothing but its own `run.finished` follows a run's
    end. A run that no longer exists (its repository was removed, even in the middle of the call)
    is a logged no-op: the method returns `None`. Otherwise run methods return the run as recorded.

    Run methods hold one lock from load to append, so a cancel from the API and progress from a
    running step never overwrite each other. Call them on the engine's event loop.
    """

    def __init__(self, runs: RunStore, events: RunEventLog, clock: Clock) -> None:
        self._runs = runs
        self._events = events
        self._clock = clock
        self._throttle = ProgressThrottle(clock)
        self._lock = asyncio.Lock()

    async def repository_added(self, repository_id: str) -> None:
        await self._events.append(_repository_event(EventType.REPOSITORY_ADDED, repository_id))

    async def repository_removed(self, repository_id: str) -> None:
        await self._events.append(_repository_event(EventType.REPOSITORY_REMOVED, repository_id))

    async def index_settled(self, change: IndexChange) -> None:
        """Announces an index attempt's end (the `Indexers`' `IndexAnnouncer`). Deduplicated by the
        attempt id, so announcing an attempt again records nothing."""
        await self._events.append(_index_settled_event(change))

    async def index_progress(self, repository_id: str, attempt_id: str, phase: IndexPhase) -> None:
        """Announces that an index attempt began a phase. Deduplicated by the attempt and the
        phase, so a phase announced again records nothing."""
        await self._events.append(
            NewEvent(
                None,
                repository_id,
                EventType.REPOSITORY_INDEX_PROGRESS,
                {"repository_id": repository_id, "attempt_id": attempt_id, "phase": phase},
                f"{EventType.REPOSITORY_INDEX_PROGRESS}:{attempt_id}:{phase}",
            )
        )

    async def model_changed(self, repository_id: str, version_id: str) -> None:
        """Announces a published model version. Deduplicated by the version id, so a publish
        executed again announces nothing new."""
        await self._events.append(
            NewEvent(
                None,
                repository_id,
                EventType.REPOSITORY_MODEL_CHANGED,
                {"repository_id": repository_id, "version_id": version_id},
                f"{EventType.REPOSITORY_MODEL_CHANGED}:{version_id}",
            )
        )

    async def queued(self, run: Run) -> None:
        """Adds the run, which raises `RunAlreadyActive` naming the repository's active run, then
        appends `run.queued`."""
        async with self._lock:
            if await self._runs.get(run.id) is None:
                await self._runs.add(run)
            await self._events.append(
                _run_event(run, EventType.RUN_QUEUED, {"kind": run.kind}, f"run.queued:{run.id}")
            )

    async def started(self, run_id: RunId) -> Run | None:
        return await self._record(run_id, "started", lambda run, at: run.start(at), _run_started)

    async def step_started(self, run_id: RunId, step: str) -> Run | None:
        """Starts a fresh execution of the step, whose first progress report is never
        throttled."""
        self._throttle.reset(run_id, step)
        return await self._record(
            run_id, "step_started", lambda run, at: run.start_step(step, at), _step_started(step)
        )

    async def progress(self, run_id: RunId, step: str, done: int, total: int | None) -> Run | None:
        """Records throttled progress; a report the throttle drops writes nothing."""
        async with self._lock:
            run = await self._load(run_id, "progress")
            if run is None or not self._throttle.admit(run_id, step, done, total):
                return run
            return await self._apply(
                "progress", run, run.report(step, done, total), _step_progress(step)
            )

    async def step_finished(
        self, run_id: RunId, step: str, *, error: RunError | None = None
    ) -> Run | None:
        return await self._record(
            run_id,
            "step_finished",
            lambda run, at: run.finish_step(step, at, error=error),
            _step_finished(step),
        )

    async def step_inherited(self, run_id: RunId, step: str, *, seed_version: str) -> Run | None:
        """Marks `step` succeeded by inheriting `seed_version`."""
        return await self._record(
            run_id,
            "step_inherited",
            lambda run, at: run.inherit_step(step, at, seed_version=seed_version),
            _step_finished(step),
        )

    async def succeeded(self, run_id: RunId) -> Run | None:
        return await self._record(run_id, "succeeded", lambda run, at: run.succeed(at), _finished)

    async def failed(self, run_id: RunId, error: RunError) -> Run | None:
        return await self._record(run_id, "failed", lambda run, at: run.fail(at, error), _finished)

    async def cancelled(self, run_id: RunId) -> Run | None:
        return await self._record(run_id, "cancelled", lambda run, at: run.cancel(at), _finished)

    async def interrupted(self, run_id: RunId, error: RunError) -> Run | None:
        return await self._record(
            run_id, "interrupted", lambda run, at: run.interrupt(at, error), _finished
        )

    async def _record(
        self, run_id: RunId, what: str, transition: _Transition, event_for: _EventFor
    ) -> Run | None:
        async with self._lock:
            run = await self._load(run_id, what)
            if run is None:
                return None
            return await self._apply(what, run, transition(run, self._clock.now()), event_for)

    async def _load(self, run_id: RunId, what: str) -> Run | None:
        run = await self._runs.get(run_id)
        if run is None:
            _log_gone(run_id, what)
        return run

    async def _apply(self, what: str, before: Run, after: Run, event_for: _EventFor) -> Run | None:
        """Saves and appends; a run removed meanwhile (`RunNotFound` from either) is a no-op."""
        try:
            if after != before:
                await self._runs.save(after)
            event = event_for(after)
            if event is not None:
                await self._events.append(event)
        except RunNotFound:
            _log_gone(after.id, what)
            return None
        return after


def _log_gone(run_id: RunId, what: str) -> None:
    logger.info("run %s no longer exists, so %s was not recorded", run_id, what)


def _repository_event(event_type: EventType, repository_id: str) -> NewEvent:
    return NewEvent(
        None,
        repository_id,
        event_type,
        {"repository_id": repository_id},
        f"{event_type}:{repository_id}",
    )


def _index_settled_event(change: IndexChange) -> NewEvent:
    failure = change.failure
    payload: dict[str, JsonValue] = {
        "repository_id": change.repository_id,
        "attempt_id": change.attempt_id,
        "state": change.state,
        "version_label": change.version_label,
        "error": None if failure is None else {"type": failure.type, "detail": failure.detail},
    }
    return NewEvent(
        None,
        change.repository_id,
        EventType.REPOSITORY_INDEX_CHANGED,
        payload,
        f"{EventType.REPOSITORY_INDEX_CHANGED}:{change.attempt_id}",
    )


def _run_event(
    run: Run, event_type: EventType, payload: dict[str, JsonValue], dedupe_key: str
) -> NewEvent:
    return NewEvent(run.id, run.repository_id, event_type, payload, dedupe_key)


def _error(error: RunError | None) -> JsonValue:
    return None if error is None else {"type": error.type, "detail": error.detail}


def _run_started(run: Run) -> NewEvent | None:
    if run.status is not RunStatus.RUNNING:
        return None
    return _run_event(run, EventType.RUN_STARTED, {}, f"run.started:{run.id}")


def _step_started(step: str) -> _EventFor:
    def event_for(run: Run) -> NewEvent | None:
        if run.status is not RunStatus.RUNNING or run.step(step).status is not StepStatus.RUNNING:
            return None
        return _run_event(
            run, EventType.STEP_STARTED, {"step": step}, f"step.started:{run.id}:{step}"
        )

    return event_for


def _step_progress(step: str) -> _EventFor:
    def event_for(run: Run) -> NewEvent | None:
        current = run.step(step) if run.status is RunStatus.RUNNING else None
        if current is None or current.status is not StepStatus.RUNNING or current.done is None:
            return None
        return _run_event(
            run,
            EventType.STEP_PROGRESS,
            {"step": step, "done": current.done, "total": current.total},
            f"step.progress:{run.id}:{step}:{current.done}",
        )

    return event_for


def _step_finished(step: str) -> _EventFor:
    def event_for(run: Run) -> NewEvent | None:
        current = run.step(step) if run.status is RunStatus.RUNNING else None
        if current is None or current.status not in (StepStatus.SUCCEEDED, StepStatus.FAILED):
            return None
        return _run_event(
            run,
            EventType.STEP_FINISHED,
            {"step": step, "status": current.status.value, "error": _error(current.error)},
            f"step.finished:{run.id}:{step}",
        )

    return event_for


def _finished(run: Run) -> NewEvent | None:
    if not run.is_terminal:
        return None
    return _run_event(
        run,
        EventType.RUN_FINISHED,
        {
            "status": run.status.value,
            "error": _error(run.error),
        },
        f"run.finished:{run.id}",
    )
