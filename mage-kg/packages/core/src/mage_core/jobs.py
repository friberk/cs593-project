"""The job port: durable execution of a run's declared steps, or of a flow (ADR 0012, ADR 0016).
No IO.

DBOS executes; MAGE records. A `JobRunner` runs each step body and reports every transition through
the `RunRecorder`, which keeps the record of the run. The runner's own state (`JobStatus`) is read
only by the start-up reconciler and by callers waiting for a job to settle.

A job is either a fixed list of steps or a root **flow**: a function of durable tasks and child
flows (`FlowContext`), which reports the run's declared steps itself.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import RunCancelled, RunError, RunId, RunStatus


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NOT_RESUMABLE = "not_resumable"
    """Left behind by an engine of another workflow revision, so this engine will not resume it."""
    UNKNOWN = "unknown"
    """The runner has no job for the run."""


@dataclass(frozen=True)
class JobStatus:
    state: JobState
    error: RunError | None


class StepContext:
    """What a step body sees: its run, its step, and a way to report progress.

    Cancellation is cooperative and MAGE's own: `report` raises `RunCancelled` once MAGE no longer
    records the run as running (it was cancelled, or interrupted, or its repository was removed), so
    a long step stops at its next report. Runner adapters must not rely on their engine interrupting
    a step that is running: nothing can stop Python code mid-call, so a body that never reports
    runs to its end, and the runner then stops before the next step.
    """

    def __init__(self, run_id: RunId, step: str, recorder: RunRecorder) -> None:
        self.run_id = run_id
        self.step = step
        self._recorder = recorder

    async def report(self, done: int, total: int | None) -> None:
        """Records progress (throttled by the recorder), then raises `RunCancelled` if the run is
        no longer running."""
        run = await self._recorder.progress(self.run_id, self.step, done, total)
        if run is None or run.status is not RunStatus.RUNNING:
            raise RunCancelled(self.run_id)


type StepBody = Callable[[StepContext, JsonValue], Awaitable[JsonValue]]
"""A step's work. It gets the previous step's output (the first step gets the job's argument) and
returns a small JSON value: ids, not content. It raises `RunFailure` to fail the run with a typed
error."""


@dataclass(frozen=True)
class Step:
    name: str
    body: StepBody


class FlowContext(Protocol):
    """What a flow's body sees: its run, durable tasks, child flows, and the run's steps.

    A flow's body must be deterministic: run again after a restart, it makes the same calls in
    the same order, and everything it does that is not deterministic (IO, a model's answer, the
    clock) happens inside a `task`. A runner checks each call against what it kept by its place
    in the body and its name (a task's key, a call's flow and child ids).
    """

    @property
    def run_id(self) -> RunId: ...

    async def task(self, key: str, body: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
        """Runs `body` as a durable step and returns its result, a small JSON value. Its outcome
        (the result, or the exception it raised) is kept at its place in the body, under `key`:
        after a restart, a task that finished is not run again and gives its kept outcome. A
        task cut off (by a stop, a kill or a cancel) is run again from its start."""
        ...

    async def children(self, flow: str, calls: Sequence[tuple[str, JsonValue]]) -> list[JsonValue]:
        """Starts one child flow `flow` per `(child id, argument)`, all at once, and returns their
        results in the order given.

        A child id is unique within the run (`ValueError` when one repeats in a call). A child
        that already finished gives its kept result and is not started again. Every child's
        context has this run's `run_id`. The first child to end other than with a result (it
        raised `RunFailure`, `RunCancelled` or another exception) stops its siblings still
        running, and this raises `RunFailure` with its error (`internal-error` naming the class
        of an unexpected exception) or `RunCancelled`.
        """
        ...

    async def step_started(self, step: str) -> None:
        """Records a fresh execution of the run's declared `step` (`RunRecorder.step_started`)."""
        ...

    async def step_progress(self, step: str, done: int, total: int | None) -> None:
        """Records progress of the running `step` (`RunRecorder.progress`, throttled)."""
        ...

    async def step_finished(self, step: str) -> None:
        """Records the running `step` succeeded (`RunRecorder.step_finished`)."""
        ...


type FlowBody = Callable[[FlowContext, JsonValue], Awaitable[JsonValue]]
"""A flow's work. It gets its argument (the root flow gets the job's argument) and returns a
small JSON value. It raises `RunFailure` to fail the run with a typed error, or `RunCancelled` to
end it cancelled."""


@dataclass(frozen=True)
class Flow:
    """A named flow, which jobs run as their root and flows start as children."""

    name: str
    body: FlowBody


@dataclass(frozen=True)
class JobDefinition:
    """What a run of `kind` executes: its `steps` in order, whose names are the kind's declared
    steps, or the defined flow named `root`. Exactly one of the two; anything else is a
    `ValueError`."""

    kind: str
    steps: tuple[Step, ...] = ()
    root: str | None = None

    def __post_init__(self) -> None:
        if bool(self.steps) == (self.root is not None):
            raise ValueError(f"the job {self.kind!r} needs steps or a root, and not both")


class JobRunner(Protocol):
    """Runs jobs: one per run, identified by the run's id.

    Runner semantics, the same for every adapter:
    - Before the first step, `recorder.started`. Around each step, `recorder.step_started` and
      `recorder.step_finished`. In a durable runner, `step_started`, the body and `step_finished`
      run inside one durable step, so a step re-executed after a crash starts afresh (its progress
      counts again from zero) and its events are deduplicated.
    - A step's input is the previous step's output; the first gets `argument`.
    - A step body raising `RunFailure` fails the run with its error; `RunCancelled` ends it
      cancelled; any other exception fails it with `internal-error`, whose detail names the
      exception class. So does an exception from the runner's own recording.
    - After the last step, `recorder.succeeded`.
    - A job whose run MAGE no longer records as running stops before its next step, as
      `cancelled`.
    - A job with a `root` runs that flow in place of steps, between `recorder.started` and the
      same ending: its result is dropped, and `RunFailure`, `RunCancelled` and any other
      exception end the run as a step's would. The flow records the run's steps itself, through
      its `FlowContext`, so it must finish every declared step for the run to succeed. Child
      flows run at once, outside the partition and the concurrency: only the job holds them.
    - Jobs with the same `partition_key` never overlap, and at most `runs_concurrency` jobs run at
      once. Jobs of different partitions start in no promised order.
    """

    async def define(self, job: JobDefinition) -> None:
        """Registers the job for its kind. Every job is defined before `start`."""
        ...

    async def define_flow(self, flow: Flow) -> None:
        """Registers the flow under its name, for a job's `root` and for `children`. Every flow
        is defined before `start`."""
        ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def submit(
        self, run_id: RunId, kind: str, *, partition_key: str, argument: JsonValue
    ) -> None:
        """Queues the job for `run_id`. Submitting a run that already has a job does nothing."""
        ...

    async def cancel(self, run_id: RunId) -> None:
        """Cancels a queued job so it never starts. A running job of steps stops cooperatively
        (see `StepContext`), once MAGE has recorded the run cancelled, and holds its partition
        until its step body exits. A running flow job is stopped with all its child flows: their
        running tasks are cut off, nothing more is recorded, and its partition is free.

        Precondition: MAGE has recorded the run cancelled (or interrupted)."""
        ...

    async def cancel_not_resumable(self) -> int:
        """Cancels every `not_resumable` job (one an engine of another application version left
        unfinished) and returns how many it cancelled. Leaves this version's jobs alone.

        Nothing ever resumes such a job, and while it is unfinished it holds its partition, so no
        later job of its repository would start. `cancel` handles the ones MAGE still records a
        run for; this catches the rest, such as a job whose run an upgrade deleted. Start-up
        calls it after reconciling the active runs.
        """
        ...

    async def status(self, run_id: RunId) -> JobStatus:
        """`unknown` for a run without a job."""
        ...

    async def child_states(self, run_id: RunId) -> Mapping[str, JobState]:
        """The state of every child flow the run's job started, at any depth, by child id (`{}`
        for a run without any): `running` (DBOS reads `queued` for a moment while it resumes one
        after a restart), `succeeded`, `failed` (it raised), or `cancelled` (with its job, or
        because a sibling failed)."""
        ...

    async def wait(self, run_id: RunId, *, timeout_s: float) -> JobStatus:
        """The status once the job has finished (`unknown` at once for a run without a job).
        Raises `TimeoutError` when it has not finished within `timeout_s`."""
        ...
