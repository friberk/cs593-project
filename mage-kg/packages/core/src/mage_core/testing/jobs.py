"""Test support for the `JobRunner` port: an in-process fake and the contract every runner meets.

Each adapter's tests subclass `JobRunnerContract` as `Test<Adapter>Contract` and override the
`make_runner` and `leave_not_resumable_job` fixtures. The contract records through a real
`RunRecorder` over the fake stores, and creates every run it submits through `recorder.queued`, as
the use cases do.
"""

import asyncio
import contextlib
import copy
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import pytest

from mage_core.events import EventType
from mage_core.jobs import (
    Flow,
    FlowBody,
    FlowContext,
    JobDefinition,
    JobRunner,
    JobState,
    JobStatus,
    Step,
    StepBody,
    StepContext,
)
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import (
    DECLARED_STEPS,
    DeriveRequest,
    Run,
    RunCancelled,
    RunError,
    RunFailure,
    RunStatus,
    StepStatus,
    planned_steps_for,
)
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.runs import FakeRunStore

logger = logging.getLogger(__name__)

_T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
_WAIT_S = 10.0
"""The deadline for anything that must happen: generous, since a passing test never waits it out."""


class MakeRunner(Protocol):
    def __call__(self, recorder: RunRecorder, *, runs_concurrency: int) -> JobRunner: ...


class StartRunner(Protocol):
    async def __call__(
        self, job: JobDefinition, *, flows: Sequence[Flow] = (), runs_concurrency: int = 2
    ) -> JobRunner: ...


@dataclass(frozen=True)
class LeftJob:
    """A job an engine of another application version left unfinished, in the middle of a step."""

    run_id: str
    partition_key: str


class LeaveNotResumableJob(Protocol):
    async def __call__(self) -> LeftJob: ...


async def _pass(context: StepContext, value: JsonValue) -> JsonValue:
    return value


def _job(
    system_step: StepBody = _pass,
    structure_step: StepBody = _pass,
    behavior_step: StepBody = _pass,
    verification_step: StepBody = _pass,
    requirements_step: StepBody = _pass,
    specification_step: StepBody = _pass,
    verdicts_step: StepBody = _pass,
    views_step: StepBody = _pass,
) -> JobDefinition:
    """A `derive` job: its steps must be the ones `derive` runs declare."""
    return JobDefinition(
        "derive",
        (
            Step("system", system_step),
            Step("structure", structure_step),
            Step("behavior", behavior_step),
            Step("verification", verification_step),
            Step("requirements", requirements_step),
            Step("specification", specification_step),
            Step("verdicts", verdicts_step),
            Step("views", views_step),
        ),
    )


async def _submit(
    runner: JobRunner,
    recorder: RunRecorder,
    run_id: str,
    repository_id: str,
    *,
    argument: JsonValue = None,
) -> None:
    await recorder.queued(Run.new(run_id, repository_id, "derive", _T0, trigger="manual"))
    await runner.submit(run_id, "derive", partition_key=repository_id, argument=argument)


ROOT_FLOW = "root"
PART_FLOW = "part"


def flow_job(root: str = ROOT_FLOW) -> JobDefinition:
    """A `derive` job run by the flow `root`."""
    return JobDefinition("derive", root=root)


def root_flow(body: FlowBody) -> Flow:
    """The root flow of a `derive` job: `body` inside the run's first declared step, then the
    other declared steps, so a run whose body returns succeeds."""

    async def run(context: FlowContext, argument: JsonValue) -> JsonValue:
        steps = DECLARED_STEPS["derive"]
        if isinstance(argument, dict) and isinstance(raw := argument.get("request"), dict):
            until = raw.get("until", "views")
            include_views = raw.get("include_views", True)
            no_resume = raw.get("no_resume", False)
            no_cache = raw.get("no_cache", False)
            if (
                isinstance(until, str)
                and isinstance(include_views, bool)
                and isinstance(no_resume, bool)
                and isinstance(no_cache, bool)
            ):
                steps = planned_steps_for(
                    "derive",
                    DeriveRequest(
                        until=until,
                        include_views=include_views,
                        no_resume=no_resume,
                        no_cache=no_cache,
                    ),
                )
        first, *rest = steps
        await context.step_started(first)
        result = await body(context, argument)
        await context.step_finished(first)
        for step in rest:
            await context.step_started(step)
            await context.step_finished(step)
        return result

    return Flow(ROOT_FLOW, run)


async def _submit_flow_job(
    runner: JobRunner, recorder: RunRecorder, run_id: str = "run_1", repository_id: str = "repo_a"
) -> None:
    await _submit(runner, recorder, run_id, repository_id)


async def _wait_for(event: asyncio.Event) -> None:
    await asyncio.wait_for(event.wait(), _WAIT_S)


async def _happens(event: asyncio.Event, *, within_s: float) -> bool:
    try:
        await asyncio.wait_for(event.wait(), within_s)
    except TimeoutError:
        return False
    return True


async def _eventually[T](read: Callable[[], Awaitable[T]], expected: T) -> T:
    """Polls `read` until it gives `expected`, within the deadline; returns the last reading."""
    reading = await read()
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_WAIT_S):
            while reading != expected:
                await asyncio.sleep(0.01)  # a polling interval, with a deadline
                reading = await read()
    return reading


class _Gates:
    """A step body that announces each run entering it, then holds the run until its gate opens.
    It counts how many runs are inside at once. `hold` does the same for any key (a flow's
    task), and marks the key `stopped` when it is cut off instead."""

    def __init__(self) -> None:
        self._entered: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)
        self._opened: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)
        self._stopped: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)
        self.inside = 0
        self.most_inside = 0

    def entered(self, run_id: str) -> asyncio.Event:
        return self._entered[run_id]

    def stopped(self, key: str) -> asyncio.Event:
        return self._stopped[key]

    def open(self, run_id: str) -> None:
        self._opened[run_id].set()

    async def hold(self, key: str) -> None:
        self.inside += 1
        self.most_inside = max(self.most_inside, self.inside)
        self._entered[key].set()
        try:
            await self._opened[key].wait()
        except asyncio.CancelledError:
            self._stopped[key].set()
            raise
        finally:
            self.inside -= 1

    async def first_to_enter(self, run_ids: tuple[str, ...], *, count: int) -> list[str]:
        """The first `count` of `run_ids` to enter, whichever they are."""
        waits = {asyncio.ensure_future(self._entered[run_id].wait()): run_id for run_id in run_ids}
        entered: list[str] = []
        try:
            async with asyncio.timeout(_WAIT_S):
                pending = set(waits)
                while len(entered) < count:
                    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    entered.extend(waits[wait] for wait in done)
        finally:
            for wait in waits:
                wait.cancel()
        return entered[:count]

    async def body(self, context: StepContext, value: JsonValue) -> JsonValue:
        await self.hold(context.run_id)
        return value


_NOT_RUNNING = frozenset({JobState.QUEUED, JobState.NOT_RESUMABLE})
"""The states in which `cancel` ends a job: nothing runs it."""


def _internal_error(error: Exception) -> RunError:
    """The class, never the message: a message may carry a secret."""
    return RunError("internal-error", type(error).__name__)


@dataclass(frozen=True)
class _Ending:
    """How a flow ended: `succeeded` with its result, `failed` with its error, or `cancelled`."""

    state: JobState
    error: RunError | None = None
    result: JsonValue = None


class FlowNotDeterministic(Exception):
    """A flow run again made another call than the one it kept at that place (DBOS raises
    `DBOSUnexpectedStepError` there): its body is not deterministic. It fails the run."""


@dataclass(eq=False)
class _Operation:
    """One durable call of a flow (a task, a start of children, a step's record), at its place
    in the body. A finished one keeps its outcome: its result, or the exception it raised."""

    name: str
    done: bool = False
    result: JsonValue = None
    error: Exception | None = None


@dataclass(eq=False)
class _Flow:
    """One flow of a flow job: its root, or one child."""

    name: str
    argument: JsonValue
    ending: _Ending | None = None
    task: asyncio.Task[_Ending] | None = None
    children: list[str] = field(default_factory=list)
    """The ids of the children it started, in order."""
    operations: list[_Operation] = field(default_factory=list)
    """Its durable calls, by place in the body."""
    place: int = 0
    """The place of its next call in this execution of the body."""

    @property
    def state(self) -> JobState:
        return JobState.RUNNING if self.ending is None else self.ending.state

    def operation(self, name: str) -> _Operation:
        """The call at the next place: the kept one when it finished (and has this name), else a
        new one. A call cut off before it finished is made again, as DBOS does."""
        place = self.place
        self.place += 1
        if place < len(self.operations) and self.operations[place].done:
            kept = self.operations[place]
            if kept.name != name:
                raise FlowNotDeterministic(
                    f"flow {self.name} made {name!r} where it made {kept.name!r} before"
                )
            return kept
        operation = _Operation(name)
        if place < len(self.operations):
            self.operations[place] = operation
        else:
            self.operations.append(operation)
        return operation


class _FlowJob:
    """The flows of one flow job (its root, and every child by child id) and how they run."""

    def __init__(
        self,
        run_id: str,
        root: str,
        argument: JsonValue,
        *,
        flows: Mapping[str, Flow],
        recorder: RunRecorder,
    ) -> None:
        self.run_id = run_id
        self.recorder = recorder
        self.root = _Flow(root, copy.deepcopy(argument))
        self.children: dict[str, _Flow] = {}
        self._flows = flows
        self._restarted = asyncio.Event()

    def tasks(self) -> list[asyncio.Task[_Ending]]:
        """The flows' tasks still running."""
        flows = [self.root, *self.children.values()]
        return [flow.task for flow in flows if flow.task is not None and not flow.task.done()]

    def states(self) -> dict[str, JobState]:
        return {child_id: child.state for child_id, child in self.children.items()}

    def start_root(self) -> asyncio.Task[_Ending]:
        """Runs the root flow, again after a kill: against what its flows kept."""
        return self._start(self.root, self.run_id)

    async def kill(self) -> None:
        """Cuts off every flow where it is, as a killed engine would: nothing is recorded, and
        what finished stays kept."""
        tasks = self.tasks()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def restart(self) -> None:
        self._restarted.set()

    async def restarted(self) -> None:
        """Returns once `restart` (or `cancel`) is called."""
        await self._restarted.wait()
        self._restarted.clear()

    def cancel(self) -> None:
        """Cancels every flow still running, the root first."""
        self.cancel_tree(self.root)
        self._restarted.set()  # a killed job waiting for its restart ends now

    def cancel_tree(self, flow: _Flow) -> None:
        """Ends `flow` and its children cancelled, and cuts off their tasks."""
        if flow.ending is None:
            flow.ending = _Ending(JobState.CANCELLED)
        if flow.task is not None:
            flow.task.cancel()
        for child_id in flow.children:
            self.cancel_tree(self.children[child_id])

    def child(self, parent: _Flow, child_id: str, name: str, argument: JsonValue) -> _Flow:
        """The child `child_id`, started unless it has already finished or is running."""
        child = self.children.get(child_id)
        if child is None:
            child = self.children[child_id] = _Flow(name, copy.deepcopy(argument))
            parent.children.append(child_id)
        if child.ending is None and (child.task is None or child.task.done()):
            self._start(child, f"{self.run_id}/{child_id}")
        return child

    async def results(self, flows: Sequence[_Flow]) -> list[JsonValue]:
        """The flows' results in order, once each has ended. The first to end other than with a
        result stops the others and raises its failure."""
        pending = [flow for flow in flows if flow.ending is None]
        try:
            for flow in flows:
                if flow.ending is not None:
                    self._raise_unless_succeeded(flow.ending)
            while pending:
                await asyncio.wait(
                    {_task_of(flow) for flow in pending}, return_when=asyncio.FIRST_COMPLETED
                )
                for flow in [flow for flow in pending if _task_of(flow).done()]:
                    pending.remove(flow)
                    assert flow.ending is not None, "a child cut off while its parent waits"
                    self._raise_unless_succeeded(flow.ending)
        except RunFailure, RunCancelled:
            for flow in pending:
                self.cancel_tree(flow)
            raise
        except asyncio.CancelledError:  # the parent was cut off: so are its children
            for flow in pending:
                _task_of(flow).cancel()
            raise
        return [_ending_of(flow).result for flow in flows]

    def _raise_unless_succeeded(self, ending: _Ending) -> None:
        match ending.state:
            case JobState.FAILED:
                assert ending.error is not None, "a failed flow carries its error"
                raise RunFailure(ending.error)
            case JobState.CANCELLED:
                raise RunCancelled(self.run_id)
            case _:
                pass

    def _start(self, flow: _Flow, workflow_id: str) -> asyncio.Task[_Ending]:
        flow.task = asyncio.create_task(self._run(flow), name=f"flow {workflow_id}")
        return flow.task

    async def _run(self, flow: _Flow) -> _Ending:
        flow.place = 0
        context = _FakeFlowContext(self, flow)
        try:
            result = await self._flows[flow.name].body(context, flow.argument)
        except RunCancelled:
            ending = _Ending(JobState.CANCELLED)
        except RunFailure as failure:
            ending = _Ending(JobState.FAILED, failure.error)
        except Exception as error:
            logger.exception("flow %s of run %s raised", flow.name, self.run_id)
            ending = _Ending(JobState.FAILED, _internal_error(error))
        else:
            ending = _Ending(JobState.SUCCEEDED, result=result)
        if flow.ending is None:  # else it was cancelled meanwhile, and stays so
            flow.ending = ending
        return flow.ending


def _task_of(flow: _Flow) -> asyncio.Task[_Ending]:
    assert flow.task is not None, "an unfinished flow has a task"
    return flow.task


def _ending_of(flow: _Flow) -> _Ending:
    assert flow.ending is not None, "the flow has ended"
    return flow.ending


class _FakeFlowContext:
    """A `FlowContext` over one flow of a `_FlowJob`. Every call is durable, as in DBOS: kept by
    its place in the body and checked by its name when the flow runs again."""

    def __init__(self, job: _FlowJob, flow: _Flow) -> None:
        self._job = job
        self._flow = flow

    @property
    def run_id(self) -> str:
        return self._job.run_id

    async def task(self, key: str, body: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
        return await self._durable(f"task {key}", body)

    async def children(self, flow: str, calls: Sequence[tuple[str, JsonValue]]) -> list[JsonValue]:
        ids = [child_id for child_id, _ in calls]
        if len(set(ids)) != len(ids):
            raise ValueError(f"child ids repeat in one call of {flow!r}: {ids}")
        # Starting them is the durable call; their results are kept by the children themselves.
        self._flow.operation(f"children {flow} {ids}").done = True
        flows = [
            self._job.child(self._flow, child_id, flow, argument) for child_id, argument in calls
        ]
        return await self._job.results(flows)

    async def step_started(self, step: str) -> None:
        async def record() -> None:
            await self._job.recorder.step_started(self.run_id, step)

        await self._durable(f"step_started {step}", record)

    async def step_progress(self, step: str, done: int, total: int | None) -> None:
        async def record() -> None:
            await self._job.recorder.progress(self.run_id, step, done, total)

        await self._durable(f"step_progress {step}", record)

    async def step_finished(self, step: str) -> None:
        async def record() -> None:
            await self._job.recorder.step_finished(self.run_id, step)

        await self._durable(f"step_finished {step}", record)

    async def _durable(self, name: str, call: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
        operation = self._flow.operation(name)
        if operation.done:
            if operation.error is not None:
                raise operation.error
            return copy.deepcopy(operation.result)  # as DBOS gives back what it stored
        try:
            result = await call()
        except Exception as error:
            operation.error, operation.done = error, True
            raise
        operation.result, operation.done = copy.deepcopy(result), True
        return result


@dataclass(eq=False)
class _Job:
    run_id: str
    definition: JobDefinition | None
    """`None` for a job an engine of another version left."""
    argument: JsonValue
    state: JobState = JobState.QUEUED
    error: RunError | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    flows: _FlowJob | None = None
    """A flow job's flows, once it runs."""

    def tasks(self) -> list[asyncio.Task[Any]]:
        own: list[asyncio.Task[Any]] = [] if self.task is None else [self.task]
        return own + ([] if self.flows is None else list(self.flows.tasks()))


class FakeJobRunner:
    """A `JobRunner` that runs each job as an asyncio task in this process, with the runner
    semantics every adapter shares. Nothing is durable: `stop` cancels what is left.

    A flow job's flows each run as an asyncio task of their own, so children really run at once.

    `leave_not_resumable` stands in for a job an engine of another version left behind."""

    def __init__(self, recorder: RunRecorder, *, runs_concurrency: int = 2) -> None:
        self._recorder = recorder
        self._slots = asyncio.Semaphore(runs_concurrency)
        self._partitions: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._definitions: dict[str, JobDefinition] = {}
        self._flows: dict[str, Flow] = {}
        self._jobs: dict[str, _Job] = {}

    async def define(self, job: JobDefinition) -> None:
        self._definitions[job.kind] = job

    async def define_flow(self, flow: Flow) -> None:
        self._flows[flow.name] = flow

    async def start(self) -> None:
        """Nothing to launch: jobs run as soon as they are submitted."""

    async def stop(self) -> None:
        tasks = [task for job in self._jobs.values() for task in job.tasks()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def submit(
        self, run_id: str, kind: str, *, partition_key: str, argument: JsonValue
    ) -> None:
        if run_id in self._jobs:
            return
        job = _Job(run_id, self._definitions[kind], argument)
        self._jobs[run_id] = job
        job.task = asyncio.create_task(self._execute(job, partition_key), name=f"job {run_id}")

    def leave_not_resumable(self, run_id: str, *, partition_key: str) -> None:
        """Adds a job as an engine of another version would leave it, killed mid-step: it is
        `not_resumable`, never runs, and holds its partition until it is cancelled. Call it before
        any job of that partition is submitted."""
        job = _Job(run_id, None, None, JobState.NOT_RESUMABLE)
        self._jobs[run_id] = job
        job.task = asyncio.create_task(self._hold(job, partition_key), name=f"left job {run_id}")

    async def _hold(self, job: _Job, partition_key: str) -> None:
        async with self._partitions[partition_key]:
            await job.finished.wait()

    async def cancel(self, run_id: str) -> None:
        job = self._jobs.get(run_id)
        if job is None or job.task is None:
            return
        if job.state in _NOT_RUNNING:
            job.task.cancel()
        elif job.state is JobState.RUNNING and job.flows is not None:
            job.flows.cancel()  # its flows stop now; MAGE recorded the run cancelled already
        else:
            return  # a job of steps stops at its next report
        job.state = JobState.CANCELLED
        job.finished.set()

    async def child_states(self, run_id: str) -> Mapping[str, JobState]:
        job = self._jobs.get(run_id)
        return {} if job is None or job.flows is None else job.flows.states()

    async def kill(self, run_id: str) -> None:
        """Stops a flow job part-way, as a killed engine would: each of its flows is cut off
        where it is (a task body gets `CancelledError`), nothing is recorded, and what finished
        (tasks, children) stays kept. The job is still `running` and holds its partition until
        `restart`. Raises `ValueError` unless `run_id` has a flow job."""
        flows = self._flow_job(run_id).flows
        if flows is not None:
            await flows.kill()

    async def restart(self, run_id: str) -> None:
        """Resumes a flow job as DBOS does after a restart, killing it first if it still runs: its
        root flow runs again against what its flows kept. A task that finished is not run again
        and gives its kept outcome; a child that finished gives its kept result; a child cut off
        runs again, against its own kept tasks. Does nothing for a job that has finished or not
        started. Returns at once; `wait` for the job. Raises `ValueError` unless `run_id` has a
        flow job."""
        job = self._flow_job(run_id)
        if job.flows is None or job.finished.is_set():
            return
        await job.flows.kill()
        job.flows.restart()

    def _flow_job(self, run_id: str) -> _Job:
        job = self._jobs.get(run_id)
        if job is None or job.definition is None or job.definition.root is None:
            raise ValueError(f"run {run_id} has no flow job")
        return job

    async def cancel_not_resumable(self) -> int:
        left = [job for job in self._jobs.values() if job.state is JobState.NOT_RESUMABLE]
        for job in left:
            await self.cancel(job.run_id)
        return len(left)

    async def status(self, run_id: str) -> JobStatus:
        job = self._jobs.get(run_id)
        if job is None:
            return JobStatus(JobState.UNKNOWN, None)
        return JobStatus(job.state, job.error)

    async def wait(self, run_id: str, *, timeout_s: float) -> JobStatus:
        job = self._jobs.get(run_id)
        if job is not None:
            async with asyncio.timeout(timeout_s):
                await job.finished.wait()
        return await self.status(run_id)

    async def _execute(self, job: _Job, partition_key: str) -> None:
        assert job.definition is not None, "only this version's jobs run"
        try:
            async with self._partitions[partition_key], self._slots:
                job.state = JobState.RUNNING
                if job.definition.root is None:
                    job.state, job.error = await self._run(job)
                else:
                    job.state, job.error = await self._run_flows(job, job.definition.root)
        except Exception as error:  # the runner's own recording failed: the job still ends
            job.state, job.error = await self._fail_outside_steps(job.run_id, error)
        finally:
            job.finished.set()

    async def _run_flows(self, job: _Job, root: str) -> tuple[JobState, RunError | None]:
        recorder, run_id = self._recorder, job.run_id
        await recorder.started(run_id)  # DBOS keeps it as a step: not again after a restart
        flows = job.flows = _FlowJob(
            run_id, root, job.argument, flows=self._flows, recorder=recorder
        )
        while True:
            task = flows.start_root()
            await asyncio.wait({task})
            if not task.cancelled() or _cancelled(job):
                break
            await flows.restarted()  # killed: it holds its partition and slot until then
            if _cancelled(job):
                break
        if _cancelled(job):  # by `cancel`: nothing more is recorded
            return JobState.CANCELLED, None
        ending = task.result()
        match ending.state:
            case JobState.SUCCEEDED:
                if not _succeeded(await recorder.succeeded(run_id)):
                    return JobState.CANCELLED, None  # cancelled while the flow ran to its end
                return JobState.SUCCEEDED, None
            case JobState.FAILED:
                assert ending.error is not None, "a failed flow carries its error"
                await recorder.failed(run_id, ending.error)
                return JobState.FAILED, ending.error
            case _:
                await recorder.cancelled(run_id)
                return JobState.CANCELLED, None

    async def _fail_outside_steps(self, run_id: str, error: Exception) -> tuple[JobState, RunError]:
        logger.exception("the job for run %s failed outside its step bodies", run_id)
        failure = RunError("internal-error", type(error).__name__)
        try:
            await self._recorder.failed(run_id, failure)
        except Exception:
            logger.exception("run %s could not be recorded as failed", run_id)
        return JobState.FAILED, failure

    async def _run(self, job: _Job) -> tuple[JobState, RunError | None]:
        assert job.definition is not None, "only this version's jobs run"
        recorder, run_id = self._recorder, job.run_id
        await recorder.started(run_id)
        value = job.argument
        for step in job.definition.steps:
            if not _running(await recorder.step_started(run_id, step.name)):
                return JobState.CANCELLED, None  # the run ended, or went, outside the job
            try:
                value = await step.body(StepContext(run_id, step.name, recorder), value)
            except RunCancelled:
                await recorder.cancelled(run_id)
                return JobState.CANCELLED, None
            except RunFailure as failure:
                return await self._fail(run_id, step.name, failure.error)
            except Exception as error:
                logger.exception("step %s of run %s raised", step.name, run_id)
                return await self._fail(run_id, step.name, _internal_error(error))
            await recorder.step_finished(run_id, step.name)
        if not _succeeded(await recorder.succeeded(run_id)):
            return JobState.CANCELLED, None  # cancelled while the last step ran to its end
        return JobState.SUCCEEDED, None

    async def _fail(self, run_id: str, step: str, error: RunError) -> tuple[JobState, RunError]:
        await self._recorder.step_finished(run_id, step, error=error)
        await self._recorder.failed(run_id, error)
        return JobState.FAILED, error


def _cancelled(job: _Job) -> bool:
    """Whether `cancel` ended the job (read anew: it changes while the job awaits)."""
    return job.state is JobState.CANCELLED


def _running(run: Run | None) -> bool:
    return run is not None and run.status is RunStatus.RUNNING


def _succeeded(run: Run | None) -> bool:
    return run is not None and run.status is RunStatus.SUCCEEDED


def _step_statuses(run: Run | None) -> list[StepStatus]:
    assert run is not None
    return [step.status for step in run.steps]


class JobRunnerContract:
    """Behaviour every `JobRunner` must show (see the runner semantics on `JobRunner`)."""

    quiet_period_s: float = 0.2
    """How long a test watches for something that must not happen. A runner that polls its queue
    raises it above its polling interval."""

    @pytest.fixture
    def make_runner(self) -> MakeRunner:
        raise NotImplementedError(
            "override with a function that makes a runner recording through `recorder`"
        )

    @pytest.fixture
    def leave_not_resumable_job(self) -> LeaveNotResumableJob:
        raise NotImplementedError(
            "override with a function that, before the next runner starts, leaves a job an"
            " engine of another application version left unfinished mid-step, with no run"
            " recorded for it (as an upgrade that deletes the run leaves it)"
        )

    @pytest.fixture
    def runs(self) -> FakeRunStore:
        return FakeRunStore()

    @pytest.fixture
    def events(self) -> FakeRunEventLog:
        return FakeRunEventLog(FakeEventFeed())

    @pytest.fixture
    def recorder(self, runs: FakeRunStore, events: FakeRunEventLog) -> RunRecorder:
        return RunRecorder(runs, events, FakeClock(_T0))

    @pytest.fixture
    async def start_runner(
        self, make_runner: MakeRunner, recorder: RunRecorder
    ) -> AsyncIterator[StartRunner]:
        started: list[JobRunner] = []

        async def start(
            job: JobDefinition, *, flows: Sequence[Flow] = (), runs_concurrency: int = 2
        ) -> JobRunner:
            runner = make_runner(recorder, runs_concurrency=runs_concurrency)
            for flow in flows:
                await runner.define_flow(flow)
            await runner.define(job)
            await runner.start()
            started.append(runner)
            return runner

        yield start
        for runner in reversed(started):
            await runner.stop()

    async def test_runs_declared_steps_in_order_and_records_success(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        runs: FakeRunStore,
        events: FakeRunEventLog,
    ) -> None:
        calls: list[tuple[str, str]] = []

        async def record(context: StepContext, value: JsonValue) -> JsonValue:
            calls.append((context.run_id, context.step))
            return value

        runner = await start_runner(
            _job(record, record, record, record, record, record, record, record)
        )
        await _submit(runner, recorder, "run_1", "repo_a")

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert calls == [("run_1", step) for step in DECLARED_STEPS["derive"]]
        run = await runs.get("run_1")
        assert run is not None
        assert run.status is RunStatus.SUCCEEDED
        assert _step_statuses(run) == [StepStatus.SUCCEEDED] * 8
        assert [event.type for event in await events.after(0)] == [
            EventType.RUN_QUEUED,
            EventType.RUN_STARTED,
            *[EventType.STEP_STARTED, EventType.STEP_FINISHED] * 8,
            EventType.RUN_FINISHED,
        ]

    async def test_each_step_receives_the_previous_steps_output(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        inputs: list[JsonValue] = []

        async def system_body(context: StepContext, value: JsonValue) -> JsonValue:
            inputs.append(value)
            return {"files": 3}

        async def structure_body(context: StepContext, value: JsonValue) -> JsonValue:
            inputs.append(value)
            return {"hashed": 3}

        runner = await start_runner(_job(system_body, structure_body))
        argument: JsonValue = {"run_id": "run_1", "repository_id": "repo_a"}
        await _submit(runner, recorder, "run_1", "repo_a", argument=argument)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert inputs == [argument, {"files": 3}]

    async def test_a_run_failure_fails_the_run_with_its_error_type(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        error = RunError("folder-missing", "the folder is missing")
        hashed: list[str] = []

        async def system_body(context: StepContext, value: JsonValue) -> JsonValue:
            raise RunFailure(error)

        async def structure_body(context: StepContext, value: JsonValue) -> JsonValue:
            hashed.append(context.run_id)
            return value

        runner = await start_runner(_job(system_body, structure_body))
        await _submit(runner, recorder, "run_1", "repo_a")

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.FAILED, error)
        assert hashed == []
        run = await runs.get("run_1")
        assert run is not None
        assert (run.status, run.error) == (RunStatus.FAILED, error)
        assert _step_statuses(run) == [StepStatus.FAILED, *[StepStatus.SKIPPED] * 7]
        assert run.step("system").error == error

    async def test_an_unexpected_exception_fails_the_run_as_internal_error(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        async def system_body(context: StepContext, value: JsonValue) -> JsonValue:
            raise KeyError("token=hunter2")

        runner = await start_runner(_job(system_body))
        await _submit(runner, recorder, "run_1", "repo_a")

        expected = RunError("internal-error", "KeyError")  # the class, never the message
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.FAILED, expected)
        run = await runs.get("run_1")
        assert run is not None
        assert (run.status, run.error) == (RunStatus.FAILED, expected)

    async def test_an_error_outside_the_step_bodies_fails_the_run_as_internal_error(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        # `derive` runs declare no `undeclared` step, so recording its start raises in the runner.
        runner = await start_runner(JobDefinition("derive", (Step("undeclared", _pass),)))
        await _submit(runner, recorder, "run_1", "repo_a")

        expected = RunError("internal-error", "ValueError")
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.FAILED, expected)
        run = await runs.get("run_1")
        assert run is not None
        assert (run.status, run.error) == (RunStatus.FAILED, expected)

    async def test_submitting_the_same_run_twice_runs_it_once(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        listed: list[str] = []

        async def system_body(context: StepContext, value: JsonValue) -> JsonValue:
            listed.append(context.run_id)
            return value

        runner = await start_runner(_job(system_body))
        await _submit(runner, recorder, "run_1", "repo_a")
        await runner.submit("run_1", "derive", partition_key="repo_a", argument=None)
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        # A second execution of run_1 would sit in the partition ahead of run_2.
        await _submit(runner, recorder, "run_2", "repo_a")
        assert await runner.wait("run_2", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)

        assert listed == ["run_1", "run_2"]

    async def test_runs_of_one_repository_never_overlap(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        gates = _Gates()
        runner = await start_runner(_job(gates.body))
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(gates.entered("run_1"))

        # Cancel and re-run at once: run_1's step has not reached a report, so it is still inside.
        await recorder.cancelled("run_1")
        await runner.cancel("run_1")
        await _submit(runner, recorder, "run_2", "repo_a")

        assert not await _happens(gates.entered("run_2"), within_s=self.quiet_period_s)
        gates.open("run_1")
        await _wait_for(gates.entered("run_2"))
        gates.open("run_2")
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        assert await runner.wait("run_2", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert gates.most_inside == 1

    async def test_a_cancelled_run_holds_its_repository_until_its_body_exits(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        # The same hold as above, read from the job states rather than timed: a runner that ends a
        # running job early (in DBOS, by cancelling its workflow) frees the repository while the
        # body that never reports is still inside it.
        gates = _Gates()
        runner = await start_runner(_job(gates.body))
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(gates.entered("run_1"))

        await recorder.cancelled("run_1")
        await runner.cancel("run_1")
        await _submit(runner, recorder, "run_2", "repo_a")

        assert await runner.status("run_1") == JobStatus(JobState.RUNNING, None)
        assert not await _happens(gates.entered("run_2"), within_s=self.quiet_period_s)
        assert await runner.status("run_2") == JobStatus(JobState.QUEUED, None)
        gates.open("run_1")
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        await _wait_for(gates.entered("run_2"))
        gates.open("run_2")
        assert await runner.wait("run_2", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)

    async def test_runs_of_different_repositories_overlap_up_to_the_concurrency(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        gates = _Gates()
        runner = await start_runner(_job(gates.body), runs_concurrency=2)
        run_ids = ("run_1", "run_2", "run_3")
        for run_id, repository_id in zip(run_ids, ("repo_a", "repo_b", "repo_c"), strict=True):
            await _submit(runner, recorder, run_id, repository_id)

        # Runs of different repositories start in no promised order (DBOS picks partitions at
        # random), so whichever two start first hold the slots.
        first, second = await gates.first_to_enter(run_ids, count=2)
        (third,) = set(run_ids) - {first, second}
        assert not await _happens(gates.entered(third), within_s=self.quiet_period_s)
        gates.open(first)
        await _wait_for(gates.entered(third))
        gates.open(second)
        gates.open(third)

        for run_id in run_ids:
            assert await runner.wait(run_id, timeout_s=_WAIT_S) == JobStatus(
                JobState.SUCCEEDED, None
            )
        assert gates.most_inside == 2

    async def test_cancelling_a_queued_run_never_starts_it(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        runs: FakeRunStore,
        events: FakeRunEventLog,
    ) -> None:
        gates = _Gates()
        runner = await start_runner(_job(gates.body), runs_concurrency=1)
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(gates.entered("run_1"))
        await _submit(runner, recorder, "run_2", "repo_b")  # waits for the only slot
        assert await runner.status("run_1") == JobStatus(JobState.RUNNING, None)
        assert await runner.status("run_2") == JobStatus(JobState.QUEUED, None)

        await recorder.cancelled("run_2")
        await runner.cancel("run_2")
        gates.open("run_1")

        assert await runner.wait("run_2", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert not gates.entered("run_2").is_set()
        assert _step_statuses(await runs.get("run_2")) == [StepStatus.SKIPPED] * 8
        assert [event.type for event in await events.after(0) if event.run_id == "run_2"] == [
            EventType.RUN_QUEUED,
            EventType.RUN_FINISHED,
        ]

    async def test_cancelling_a_running_run_stops_at_its_next_report(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        reported = asyncio.Event()
        proceed = asyncio.Event()
        past_the_report: list[str] = []
        hashed: list[str] = []

        async def system_body(context: StepContext, value: JsonValue) -> JsonValue:
            await context.report(1, 10)
            reported.set()
            await proceed.wait()
            await context.report(2, 10)
            past_the_report.append(context.run_id)
            return value

        async def structure_body(context: StepContext, value: JsonValue) -> JsonValue:
            hashed.append(context.run_id)
            return value

        runner = await start_runner(_job(system_body, structure_body))
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(reported)

        await recorder.cancelled("run_1")
        await runner.cancel("run_1")
        proceed.set()

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        assert (past_the_report, hashed) == ([], [])
        run = await runs.get("run_1")
        assert run is not None
        assert run.status is RunStatus.CANCELLED
        assert _step_statuses(run) == [StepStatus.CANCELLED, *[StepStatus.SKIPPED] * 7]

    async def test_a_run_cancelled_during_its_last_step_ends_cancelled(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        gates = _Gates()
        runner = await start_runner(_job(views_step=gates.body))
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(gates.entered("run_1"))

        await recorder.cancelled("run_1")  # the step never reports, so it runs to its end
        await runner.cancel("run_1")
        gates.open("run_1")

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        assert _step_statuses(await runs.get("run_1")) == [
            *[StepStatus.SUCCEEDED] * 7,
            StepStatus.CANCELLED,
        ]

    async def test_status_of_an_unknown_run_is_unknown(self, start_runner: StartRunner) -> None:
        runner = await start_runner(_job())

        assert await runner.status("run_unknown") == JobStatus(JobState.UNKNOWN, None)

    async def test_wait_returns_the_final_status(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        runner = await start_runner(_job())
        await _submit(runner, recorder, "run_1", "repo_a")

        final = await runner.wait("run_1", timeout_s=_WAIT_S)

        assert final == JobStatus(JobState.SUCCEEDED, None)
        assert await runner.status("run_1") == final

    async def test_wait_on_an_unknown_run_returns_unknown(self, start_runner: StartRunner) -> None:
        runner = await start_runner(_job())

        status = await runner.wait("run_unknown", timeout_s=_WAIT_S)

        assert status == JobStatus(JobState.UNKNOWN, None)

    async def test_wait_times_out(self, start_runner: StartRunner, recorder: RunRecorder) -> None:
        gates = _Gates()
        runner = await start_runner(_job(gates.body))
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(gates.entered("run_1"))

        with pytest.raises(TimeoutError):
            await runner.wait("run_1", timeout_s=0.05)

        gates.open("run_1")
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)

    async def test_a_not_resumable_job_holds_its_repository_until_cancelled(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        leave_not_resumable_job: LeaveNotResumableJob,
    ) -> None:
        left = await leave_not_resumable_job()
        gates = _Gates()
        runner = await start_runner(_job(gates.body))
        assert await runner.status(left.run_id) == JobStatus(JobState.NOT_RESUMABLE, None)
        await _submit(runner, recorder, "run_next", left.partition_key)
        assert not await _happens(gates.entered("run_next"), within_s=self.quiet_period_s)

        await runner.cancel(left.run_id)

        assert await runner.status(left.run_id) == JobStatus(JobState.CANCELLED, None)
        await _wait_for(gates.entered("run_next"))
        gates.open("run_next")
        assert await runner.wait("run_next", timeout_s=_WAIT_S) == JobStatus(
            JobState.SUCCEEDED, None
        )

    async def test_cancel_not_resumable_cancels_the_jobs_another_version_left(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        leave_not_resumable_job: LeaveNotResumableJob,
    ) -> None:
        left = await leave_not_resumable_job()
        runner = await start_runner(_job())
        await _submit(runner, recorder, "run_next", left.partition_key)  # held behind the left job

        assert await runner.cancel_not_resumable() == 1

        assert await runner.status(left.run_id) == JobStatus(JobState.CANCELLED, None)
        assert await runner.wait("run_next", timeout_s=_WAIT_S) == JobStatus(
            JobState.SUCCEEDED, None
        )

    async def test_cancel_not_resumable_leaves_this_versions_jobs_alone(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        gates = _Gates()
        runner = await start_runner(_job(gates.body), runs_concurrency=1)
        await _submit(runner, recorder, "run_1", "repo_a")
        await _wait_for(gates.entered("run_1"))
        await _submit(runner, recorder, "run_2", "repo_b")  # waits for the only slot

        assert await runner.cancel_not_resumable() == 0

        assert await runner.status("run_1") == JobStatus(JobState.RUNNING, None)
        assert await runner.status("run_2") == JobStatus(JobState.QUEUED, None)
        gates.open("run_1")
        await _wait_for(gates.entered("run_2"))
        gates.open("run_2")
        for run_id in ("run_1", "run_2"):
            assert await runner.wait(run_id, timeout_s=_WAIT_S) == JobStatus(
                JobState.SUCCEEDED, None
            )

    async def test_cancel_not_resumable_finds_nothing_the_second_time(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        leave_not_resumable_job: LeaveNotResumableJob,
    ) -> None:
        left = await leave_not_resumable_job()
        runner = await start_runner(_job())
        assert await runner.cancel_not_resumable() == 1

        assert await runner.cancel_not_resumable() == 0

        assert await runner.status(left.run_id) == JobStatus(JobState.CANCELLED, None)

    async def test_cancel_not_resumable_cancels_only_the_left_job_beside_a_running_one(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        leave_not_resumable_job: LeaveNotResumableJob,
    ) -> None:
        left = await leave_not_resumable_job()
        gates = _Gates()
        runner = await start_runner(_job(gates.body))
        await _submit(runner, recorder, "run_now", "repo_now")
        await _wait_for(gates.entered("run_now"))

        assert await runner.cancel_not_resumable() == 1

        assert await runner.status(left.run_id) == JobStatus(JobState.CANCELLED, None)
        assert await runner.status("run_now") == JobStatus(JobState.RUNNING, None)
        gates.open("run_now")
        assert await runner.wait("run_now", timeout_s=_WAIT_S) == JobStatus(
            JobState.SUCCEEDED, None
        )

    # Flows: a job run by a root flow of durable tasks and child flows.

    def test_a_job_needs_steps_or_a_root_and_not_both(self) -> None:
        with pytest.raises(ValueError, match="steps or a root"):
            JobDefinition("derive")
        with pytest.raises(ValueError, match="steps or a root"):
            JobDefinition("derive", (Step("system", _pass),), root=ROOT_FLOW)

    async def test_a_job_with_a_root_flow_runs_it_and_succeeds(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        seen: list[tuple[str, JsonValue]] = []

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            seen.append((context.run_id, argument))
            return None

        runner = await start_runner(flow_job(), flows=(root_flow(body),))
        argument: JsonValue = {"repository_id": "repo_a"}
        await _submit(runner, recorder, "run_1", "repo_a", argument=argument)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert seen == [("run_1", argument)]
        run = await runs.get("run_1")
        assert run is not None
        assert run.status is RunStatus.SUCCEEDED

    async def test_a_tasks_result_is_passed_on(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        seen: list[JsonValue] = []

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            async def count() -> JsonValue:
                return 3

            counted = await context.task("count", count)

            async def double() -> JsonValue:
                assert isinstance(counted, int)
                return counted * 2

            seen.append(await context.task("double", double))
            return None

        runner = await start_runner(flow_job(), flows=(root_flow(body),))
        await _submit_flow_job(runner, recorder)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert seen == [6]

    async def test_children_run_at_once_and_their_results_come_back_in_order(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        gates = _Gates()
        results: list[JsonValue] = []

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            assert isinstance(argument, str)

            async def held() -> JsonValue:
                await gates.hold(argument)
                return f"{argument} done"

            return await context.task("work", held)

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            results.extend(await context.children(PART_FLOW, [(c, c) for c in ("a", "b", "c")]))
            return None

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)

        for child in ("a", "b", "c"):  # all three inside at once
            await _wait_for(gates.entered(child))
        for child in ("c", "b", "a"):
            gates.open(child)
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert results == ["a done", "b done", "c done"]
        assert gates.most_inside == 3

    async def test_a_child_can_start_children_of_its_own(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        results: list[JsonValue] = []
        run_ids: list[str] = []

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            assert isinstance(argument, str)
            run_ids.append(context.run_id)
            depth = argument.count("/")
            if depth == 2:
                return argument
            child = f"{argument}/{'bc'[depth]}"
            (below,) = await context.children(PART_FLOW, [(child, child)])
            return f"{argument} > {below}"

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            results.extend(await context.children(PART_FLOW, [("a", "a")]))
            return None

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert results == ["a > a/b > a/b/c"]
        assert run_ids == ["run_1"] * 3
        assert await runner.child_states("run_1") == {
            "a": JobState.SUCCEEDED,
            "a/b": JobState.SUCCEEDED,
            "a/b/c": JobState.SUCCEEDED,
        }

    async def test_children_report_a_state_each_by_their_id(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        gates = _Gates()

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            assert isinstance(argument, str)

            async def work() -> JsonValue:
                if argument == "held":
                    await gates.hold(argument)
                return argument

            return await context.task("work", work)

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            return await context.children(PART_FLOW, [("done", "done"), ("held", "held")])

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)
        await _wait_for(gates.entered("held"))

        held = {"done": JobState.SUCCEEDED, "held": JobState.RUNNING}
        assert await _eventually(lambda: runner.child_states("run_1"), held) == held
        gates.open("held")
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert await runner.child_states("run_1") == {
            "done": JobState.SUCCEEDED,
            "held": JobState.SUCCEEDED,
        }
        assert await runner.child_states("run_unknown") == {}

    async def test_a_failure_in_a_child_fails_the_run_with_its_error(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        gates = _Gates()
        error = RunError("derive-stopped", "the grader was not satisfied")

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            async def work() -> JsonValue:
                if argument == "bad":
                    await gates.entered("slow").wait()
                    raise RunFailure(error)
                await gates.hold("slow")  # never opened
                return argument

            return await context.task("work", work)

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            return await context.children(PART_FLOW, [("slow", "slow"), ("bad", "bad")])

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.FAILED, error)
        run = await runs.get("run_1")
        assert run is not None
        assert (run.status, run.error) == (RunStatus.FAILED, error)
        assert _step_statuses(run) == [StepStatus.FAILED, *[StepStatus.SKIPPED] * 7]
        # The sibling still inside is stopped with the run, not left running on its own.
        await _wait_for(gates.stopped("slow"))
        assert await runner.child_states("run_1") == {
            "slow": JobState.CANCELLED,
            "bad": JobState.FAILED,
        }

    async def test_an_unexpected_exception_in_a_child_fails_the_run_as_internal_error(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            async def work() -> JsonValue:
                raise KeyError("token=hunter2")

            return await context.task("work", work)

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            return await context.children(PART_FLOW, [("bad", None)])

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)

        expected = RunError("internal-error", "KeyError")  # the class, never the message
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.FAILED, expected)
        run = await runs.get("run_1")
        assert run is not None
        assert (run.status, run.error) == (RunStatus.FAILED, expected)

    async def test_a_flow_that_raises_run_cancelled_ends_the_run_cancelled(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            raise RunCancelled(context.run_id)  # as a step does when its repository went

        runner = await start_runner(flow_job(), flows=(root_flow(body),))
        await _submit_flow_job(runner, recorder)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        run = await runs.get("run_1")
        assert run is not None
        assert run.status is RunStatus.CANCELLED

    async def test_child_ids_repeated_in_one_call_fail_the_run(
        self, start_runner: StartRunner, recorder: RunRecorder
    ) -> None:
        started: list[JsonValue] = []

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            started.append(argument)
            return argument

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            return await context.children(PART_FLOW, [("a", 1), ("a", 2)])

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)

        expected = RunError("internal-error", "ValueError")
        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.FAILED, expected)
        assert started == []

    async def test_cancelling_a_running_job_stops_its_children(
        self, start_runner: StartRunner, recorder: RunRecorder, runs: FakeRunStore
    ) -> None:
        gates = _Gates()

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            assert isinstance(argument, str)

            async def held() -> JsonValue:
                await gates.hold(argument)  # never opened, and never reports
                return argument

            return await context.task("work", held)

        async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
            return await context.children(PART_FLOW, [("a", "a"), ("b", "b")])

        runner = await start_runner(flow_job(), flows=(root_flow(body), Flow(PART_FLOW, part)))
        await _submit_flow_job(runner, recorder)
        await _wait_for(gates.entered("a"))
        await _wait_for(gates.entered("b"))

        await recorder.cancelled("run_1")
        await runner.cancel("run_1")

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.CANCELLED, None)
        await _wait_for(gates.stopped("a"))
        await _wait_for(gates.stopped("b"))
        assert await runner.child_states("run_1") == {
            "a": JobState.CANCELLED,
            "b": JobState.CANCELLED,
        }
        run = await runs.get("run_1")
        assert run is not None
        assert (run.status, run.error) == (RunStatus.CANCELLED, None)

    async def test_the_run_record_shows_the_steps_the_flow_started_and_finished(
        self,
        start_runner: StartRunner,
        recorder: RunRecorder,
        runs: FakeRunStore,
        events: FakeRunEventLog,
    ) -> None:
        system, structure, *later = DECLARED_STEPS["derive"]

        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            await context.step_progress(structure, 1, 1)
            return None

        async def root(context: FlowContext, argument: JsonValue) -> JsonValue:
            await context.step_started(system)
            await context.step_progress(system, 1, 2)
            await context.step_progress(system, 2, 2)
            await context.step_finished(system)
            await context.step_started(structure)
            await context.children(PART_FLOW, [("p", None)])
            await context.step_finished(structure)
            for step in later:
                await context.step_started(step)
                await context.step_finished(step)
            return None

        runner = await start_runner(
            flow_job(), flows=(Flow(ROOT_FLOW, root), Flow(PART_FLOW, part))
        )
        await _submit_flow_job(runner, recorder)

        assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        run = await runs.get("run_1")
        assert run is not None
        assert _step_statuses(run) == [StepStatus.SUCCEEDED] * 8
        assert (run.step(system).done, run.step(system).total) == (2, 2)
        assert (run.step(structure).done, run.step(structure).total) == (1, 1)
        assert [
            (event.type, event.payload.get("step"), event.payload.get("done"))
            for event in await events.after(0)
        ] == [
            (EventType.RUN_QUEUED, None, None),
            (EventType.RUN_STARTED, None, None),
            (EventType.STEP_STARTED, system, None),
            (EventType.STEP_PROGRESS, system, 1),
            (EventType.STEP_PROGRESS, system, 2),
            (EventType.STEP_FINISHED, system, None),
            (EventType.STEP_STARTED, structure, None),
            (EventType.STEP_PROGRESS, structure, 1),
            (EventType.STEP_FINISHED, structure, None),
            *(
                (kind, step, None)
                for step in later
                for kind in (EventType.STEP_STARTED, EventType.STEP_FINISHED)
            ),
            (EventType.RUN_FINISHED, None, None),
        ]
