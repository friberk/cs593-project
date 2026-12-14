"""`DbosJobRunner`: the `JobRunner` port on DBOS Transact over SQLite (ADR 0012, ADR 0016).

DBOS executes; MAGE records. One generic workflow, `mage.job`, runs a job on the `runs` queue,
partitioned by `partition_key`. Its DBOS steps are:
- `mage.start`: records the run started;
- for a job of steps, `mage.step.<name>`, one per declared step: `step_started`, the body and
  `step_finished` in one durable step, so a step DBOS runs again after a crash starts its
  progress afresh;
- for a flow job, the root flow's own calls, in place of the steps (below);
- `mage.finish`: records how the job ended. The workflow returns that ending,
  `{"outcome": …, "error": …}`, rather than raising, so DBOS sees every job succeed.

A flow runs in its workflow: the root inside `mage.job`, each child as a `mage.flow` workflow of
its own, started directly (not on the queue, so it takes no partition slot) with the id
`<run id>/<child id>`. Its calls are DBOS operations, matched by place when DBOS runs the workflow
again: `mage.task.<key>` (a preemptible step, so a cancel cuts off its body), the children's starts,
`DBOS.waitFirst` and `DBOS.getResult` for their endings, and `mage.step_started.<step>`,
`mage.step_progress.<step>` and `mage.step_finished.<step>`. A child returns its ending,
`{"outcome": …, "error": …, "result": …}`, like the job.

DBOS is a process singleton, and the workflows and their steps are module functions, so they reach
the running runner's recorder, job definitions and flows through `_running`.
"""

import asyncio
import functools
import logging
import sqlite3
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any, Literal, TypedDict, cast

from dbos import (
    DBOS,
    DBOSConfig,
    Queue,
    SetEnqueueOptions,
    SetWorkflowID,
    WorkflowHandleAsync,
    WorkflowStatus,
)
from dbos import error as dbos_error
from mage_core.jobs import Flow, JobDefinition, JobState, JobStatus, Step, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import RunCancelled, RunError, RunFailure, RunId, RunStatus
from sqlalchemy import URL
from sqlalchemy.pool import NullPool

from mage_infra.db.sqlite import checkpoint

logger = logging.getLogger(__name__)

_APPLICATION = "mage"
_EXECUTOR = "local"
"""DBOS's default executor ID, pinned: one engine is one executor, whatever the environment says."""
_QUEUE = "runs"
_STOP_WAIT_S = 2
"""How long a stop waits for running jobs. A whole engine stop (uvicorn's 1 s graceful shutdown,
this wait, and overhead) stays under 4.5 s, inside the desktop shell's 5 s quit grace. A job cut
off runs its step again on the next start."""


class _ErrorJson(TypedDict):
    type: str
    detail: str


class _Ending(TypedDict):
    """How a job ended, as the workflow returns it."""

    outcome: Literal["succeeded", "failed", "cancelled"]
    error: _ErrorJson | None


class _FlowEnding(_Ending):
    """How a flow ended, with its result when it succeeded, as a child's workflow returns it."""

    result: JsonValue


class _StepResult(TypedDict):
    """A declared step's output, or how the job ended in that step."""

    ended: _Ending | None
    output: JsonValue


_SETTLED = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.UNKNOWN})
"""The states `wait` returns at: the job has finished, or there is none."""

_CANCELLED_IN_DBOS = frozenset({JobState.QUEUED, JobState.NOT_RESUMABLE})
"""The states in which `cancel` cancels the DBOS workflow: nothing runs it."""

_UNFINISHED_IN_DBOS = ("PENDING", "ENQUEUED")
"""The DBOS statuses in which a workflow of another version is `not_resumable` (`job_status`)."""

_SUCCEEDED: _Ending = {"outcome": "succeeded", "error": None}
_CANCELLED: _Ending = {"outcome": "cancelled", "error": None}


class _Jobs:
    """What the workflows and their steps need from the running runner."""

    def __init__(self, recorder: RunRecorder, *, polling_interval_s: float) -> None:
        self.recorder = recorder
        self.polling_interval_s = polling_interval_s
        self.definitions: dict[str, JobDefinition] = {}
        self.flows: dict[str, Flow] = {}
        self.stopping = False


class _CutOff(BaseException):
    """A job cut off because its runner is stopping.

    DBOS records an `Exception` raised by a step (and raises it again when it replays the step) or
    by a workflow (which ends `ERROR`), but leaves a `BaseException` unrecorded: the workflow stays
    `PENDING`, and the next start runs the cut-off step again.
    """


_running: _Jobs | None = None


def _jobs() -> _Jobs:
    if _running is None:
        raise RuntimeError("no DbosJobRunner is running in this process")
    return _running


def _stopping() -> bool:
    """Whether the runner is stopping or has stopped: what fails now is teardown, not the job."""
    return _running is None or _running.stopping


def _cut_off_when_stopping[**P, R](
    step: Callable[P, Coroutine[Any, Any, R]],
) -> Callable[P, Coroutine[Any, Any, R]]:
    """A DBOS step whose `Exception` escapes while the runner stops is cut off: DBOS would record
    it as the step's outcome and raise it again on the next start. The recording a step does
    after its body (`step_finished`, a late success) can fail under the stop too."""

    @functools.wraps(step)
    async def guarded(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await step(*args, **kwargs)
        except Exception as error:
            if _stopping():
                raise _CutOff from error
            raise

    return guarded


def _failed(error: RunError) -> _Ending:
    return {"outcome": "failed", "error": {"type": error.type, "detail": error.detail}}


def _internal_error(error: Exception) -> RunError:
    """The class, never the message: a message may carry a secret."""
    return RunError("internal-error", type(error).__name__)


def _run_error(error: _ErrorJson | None) -> RunError | None:
    return None if error is None else RunError(error["type"], error["detail"])


@DBOS.workflow(name="mage.job")
async def _job(run_id: RunId, kind: str, argument: JsonValue) -> _Ending:
    try:
        ending = await _execute(run_id, kind, argument)
    except Exception as error:  # the runner's own recording raised (and DBOS raises it on replay)
        if _stopping():
            raise _CutOff from error
        logger.exception("the job for run %s failed outside its step bodies", run_id)
        ending = _failed(_internal_error(error))
    return await DBOS.run_step_async({"name": "mage.finish"}, _finish, run_id, ending)


async def _execute(run_id: RunId, kind: str, argument: JsonValue) -> _Ending:
    await DBOS.run_step_async({"name": "mage.start"}, _start, run_id)
    definition = _jobs().definitions[kind]
    if definition.root is not None:
        ending = await _run_flow(run_id, definition.root, run_id, argument)
        return {"outcome": ending["outcome"], "error": ending["error"]}
    value = argument
    for step in definition.steps:
        result = await DBOS.run_step_async(
            {"name": f"mage.step.{step.name}"}, _run_step, run_id, step, value
        )
        if result["ended"] is not None:
            return result["ended"]
        value = result["output"]
    return _SUCCEEDED


@DBOS.workflow(name="mage.flow")
async def _flow(run_id: RunId, flow: str, child_id: str, argument: JsonValue) -> _FlowEnding:
    return await _run_flow(run_id, flow, f"{run_id}/{child_id}", argument)


async def _run_flow(run_id: RunId, flow: str, workflow_id: str, argument: JsonValue) -> _FlowEnding:
    """Runs the flow's body in the current workflow, and returns how it ended."""
    try:
        result = await _jobs().flows[flow].body(_DbosFlowContext(run_id), argument)
    except RunCancelled:
        return _flow_ended(_CANCELLED)
    except RunFailure as failure:
        return _flow_ended(_failed(failure.error))
    except Exception as error:
        if _stopping():
            raise _CutOff from error
        logger.exception("flow %s (%s) of run %s raised", flow, workflow_id, run_id)
        return _flow_ended(_failed(_internal_error(error)))
    return _flow_ended(_SUCCEEDED, result)


def _flow_ended(ending: _Ending, result: JsonValue = None) -> _FlowEnding:
    return {"outcome": ending["outcome"], "error": ending["error"], "result": result}


class _DbosFlowContext:
    """A `FlowContext` whose calls are DBOS operations of the current workflow."""

    def __init__(self, run_id: RunId) -> None:
        self._run_id = run_id

    @property
    def run_id(self) -> RunId:
        return self._run_id

    async def task(self, key: str, body: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
        # Preemptible: once its workflow is cancelled, DBOS cancels the body (it polls each second).
        return await DBOS.run_step_async(
            {"name": f"mage.task.{key}", "preemptible": True}, _run_task, body
        )

    async def children(self, flow: str, calls: Sequence[tuple[str, JsonValue]]) -> list[JsonValue]:
        ids = [child_id for child_id, _ in calls]
        if len(set(ids)) != len(ids):
            raise ValueError(f"child ids repeat in one call of {flow!r}: {ids}")
        handles: list[WorkflowHandleAsync[_FlowEnding]] = []
        for child_id, argument in calls:
            with SetWorkflowID(f"{self._run_id}/{child_id}"):
                handles.append(
                    await DBOS.start_workflow_async(_flow, self._run_id, flow, child_id, argument)
                )
        results = await self._results(handles)
        return [results[handle.get_workflow_id()] for handle in handles]

    async def _results(
        self, handles: Sequence[WorkflowHandleAsync[_FlowEnding]]
    ) -> dict[str, JsonValue]:
        """The children's results, taken as they end: DBOS keeps which ended first, so a run
        again takes them in the same order. The first to end other than with a result cancels
        the others, with their children, and raises.

        While the runner stops, whatever is raised here is the stop's doing (DBOS's own waits
        fail under its teardown): the flow is cut off, and its children are left to the next
        start, never cancelled."""
        polling_s = _jobs().polling_interval_s
        results: dict[str, JsonValue] = {}
        pending = list(handles)
        try:
            while pending:
                first = await DBOS.wait_first_async(pending, polling_interval_sec=polling_s)
                pending.remove(first)
                try:
                    ending = await first.get_result(polling_interval_sec=polling_s)
                except dbos_error.DBOSAwaitedWorkflowCancelledError as cancelled:
                    raise RunCancelled(self._run_id) from cancelled
                results[first.get_workflow_id()] = _result_of(self._run_id, ending)
        except Exception as error:
            if _stopping():
                raise _CutOff from error
            if pending:
                await DBOS.cancel_workflows_async(
                    [handle.get_workflow_id() for handle in pending], cancel_children=True
                )
            raise
        return results

    async def step_started(self, step: str) -> None:
        await DBOS.run_step_async(
            {"name": f"mage.step_started.{step}"}, _step_started, self._run_id, step
        )

    async def step_progress(self, step: str, done: int, total: int | None) -> None:
        await DBOS.run_step_async(
            {"name": f"mage.step_progress.{step}"},
            _step_progress,
            self._run_id,
            step,
            done,
            total,
        )

    async def step_finished(self, step: str) -> None:
        await DBOS.run_step_async(
            {"name": f"mage.step_finished.{step}"}, _step_finished, self._run_id, step
        )


def _result_of(run_id: RunId, ending: _FlowEnding) -> JsonValue:
    """A child's result, or its failure raised in its parent."""
    match ending["outcome"]:
        case "succeeded":
            return ending["result"]
        case "failed":
            error = _run_error(ending["error"])
            assert error is not None, "a failed ending carries its error"
            raise RunFailure(error)
        case "cancelled":
            raise RunCancelled(run_id)


@_cut_off_when_stopping
async def _run_task(body: Callable[[], Awaitable[JsonValue]]) -> JsonValue:
    return await body()


@_cut_off_when_stopping
async def _step_started(run_id: RunId, step: str) -> None:
    await _jobs().recorder.step_started(run_id, step)


@_cut_off_when_stopping
async def _step_progress(run_id: RunId, step: str, done: int, total: int | None) -> None:
    await _jobs().recorder.progress(run_id, step, done, total)


@_cut_off_when_stopping
async def _step_finished(run_id: RunId, step: str) -> None:
    await _jobs().recorder.step_finished(run_id, step)


@_cut_off_when_stopping
async def _start(run_id: RunId) -> None:
    await _jobs().recorder.started(run_id)


@_cut_off_when_stopping
async def _run_step(run_id: RunId, step: Step, value: JsonValue) -> _StepResult:
    recorder = _jobs().recorder
    run = await recorder.step_started(run_id, step.name)
    if run is None or run.status is not RunStatus.RUNNING:
        return {"ended": _CANCELLED, "output": None}  # the run ended, or went, outside the job
    try:
        output = await step.body(StepContext(run_id, step.name, recorder), value)
    except RunCancelled:
        return {"ended": _CANCELLED, "output": None}
    except RunFailure as failure:
        error = failure.error
    except Exception as raised:
        if _stopping():
            raise _CutOff from raised
        logger.exception("step %s of run %s raised", step.name, run_id)
        error = _internal_error(raised)
    else:
        await recorder.step_finished(run_id, step.name)
        return {"ended": None, "output": output}
    await recorder.step_finished(run_id, step.name, error=error)
    return {"ended": _failed(error), "output": None}


@_cut_off_when_stopping
async def _finish(run_id: RunId, ending: _Ending) -> _Ending:
    recorder = _jobs().recorder
    try:
        match ending["outcome"]:
            case "succeeded":
                run = await recorder.succeeded(run_id)
                if run is None or run.status is not RunStatus.SUCCEEDED:
                    return _CANCELLED  # cancelled while the last step ran to its end
            case "failed":
                error = _run_error(ending["error"])
                assert error is not None, "a failed ending carries its error"
                await recorder.failed(run_id, error)
            case "cancelled":
                await recorder.cancelled(run_id)
    except Exception as raised:
        if _stopping():
            raise _CutOff from raised
        logger.exception("the job for run %s could not record its ending", run_id)
        failure = _internal_error(raised)
        try:
            await recorder.failed(run_id, failure)
        except Exception:
            logger.exception("run %s could not be recorded as failed", run_id)
        return _failed(failure)
    return ending


def job_status(workflow: WorkflowStatus | None, *, application_version: str) -> JobStatus:
    """The `JobStatus` of a run whose DBOS workflow is `workflow`, seen by an engine running
    `application_version`.

    DBOS resumes and dequeues only the workflows of the version it runs, so an unfinished workflow
    of another version is `not_resumable`.
    """
    if workflow is None:
        return JobStatus(JobState.UNKNOWN, None)
    match workflow.status:
        case "ENQUEUED" | "PENDING" if workflow.app_version != application_version:
            return JobStatus(JobState.NOT_RESUMABLE, None)
        case "ENQUEUED" | "DELAYED":
            return JobStatus(JobState.QUEUED, None)
        case "PENDING":
            return JobStatus(JobState.RUNNING, None)
        case "SUCCESS":
            ending = cast("_Ending", workflow.output)  # what `_job` returned
            return JobStatus(JobState(ending["outcome"]), _run_error(ending["error"]))
        case "ERROR":
            # The class, as for a step's internal error; DBOS may have stored no error.
            detail = workflow.status if workflow.error is None else type(workflow.error).__name__
            return JobStatus(JobState.FAILED, RunError("internal-error", detail))
        case "MAX_RECOVERY_ATTEMPTS_EXCEEDED":
            return JobStatus(JobState.FAILED, RunError("internal-error", workflow.status))
        case "CANCELLED":
            return JobStatus(JobState.CANCELLED, None)


def _use_wal(database: Path) -> None:
    """DBOS keeps SQLite's `delete` journal; WAL, once set, persists in the file."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")


def _log_through_the_engine() -> None:
    """DBOS logs through its `dbos` logger. Unless that logger has a handler, DBOS gives it a
    console handler of its own and stops it propagating, past the engine's handlers (and their
    token redaction); so it gets one that drops nothing on its way to them."""
    dbos_logger = logging.getLogger("dbos")
    for handler in dbos_logger.handlers[:]:
        dbos_logger.removeHandler(handler)
    dbos_logger.addHandler(logging.NullHandler())
    dbos_logger.propagate = True


class DbosJobRunner:
    """A `JobRunner` whose jobs survive the engine: DBOS resumes them from their last finished step
    (a flow, from its last finished calls, and each child flow on its own).

    Cancelling a running job of steps is cooperative and MAGE's own (`StepContext`): its DBOS
    workflow is not cancelled, so the job holds its repository's partition until its body has
    really exited. A running flow job is cancelled in DBOS with its children, so its partition is
    free at once and its running tasks are cut off within DBOS's poll (one second). A job that is
    not running is cancelled in DBOS.
    """

    def __init__(
        self,
        *,
        system_database: Path,
        application_version: str,
        recorder: RunRecorder,
        runs_concurrency: int = 2,
        polling_interval_s: float = 0.5,
    ) -> None:
        self._system_database = system_database
        self._application_version = application_version
        self._runs_concurrency = runs_concurrency
        self._polling_interval_s = polling_interval_s
        self._jobs = _Jobs(recorder, polling_interval_s=polling_interval_s)
        self._queue: Queue | None = None

    @property
    def running(self) -> bool:
        """Between a `start` that returned and the next `stop`."""
        return self._queue is not None

    async def ping(self) -> None:
        """One round trip to the system database through DBOS; raises when it does not answer."""
        await DBOS.list_queues_async()

    async def define(self, job: JobDefinition) -> None:
        self._jobs.definitions[job.kind] = job

    async def define_flow(self, flow: Flow) -> None:
        self._jobs.flows[flow.name] = flow

    async def start(self) -> None:
        """Launches DBOS, which starts resuming this version's unfinished jobs, then registers
        the `runs` queue. Raises `RuntimeError` while another runner is running: DBOS is one per
        process, and would carry on with the other runner's system database."""
        global _running
        if _running is not None:
            raise RuntimeError("a DbosJobRunner is already running in this process")
        _use_wal(self._system_database)
        self._jobs.stopping = False
        _running = self._jobs
        _log_through_the_engine()
        DBOS(config=self._config())
        DBOS.launch()
        self._queue = await DBOS.register_queue_async(
            _QUEUE,
            partition_concurrency=1,
            worker_concurrency=self._runs_concurrency,
            polling_interval_sec=self._polling_interval_s,
        )

    async def stop(self) -> None:
        """Destroys DBOS, which first waits up to 2 s for running jobs to finish (a step cut off
        by a plain destroy would finish later and then run again on the next start), then folds
        the system database's WAL back into it. Does nothing unless this runner is the one
        running: DBOS is one per process.

        From the moment it is called, whatever a job raises is the stop's doing, not the job's:
        the job is cut off (`_CutOff`), and DBOS runs its step again on the next start.
        """
        global _running
        if _running is not self._jobs:
            return
        self._jobs.stopping = True
        loop = asyncio.get_running_loop()
        # Every async DBOS call makes DBOS's executor this loop's default, and destroying DBOS
        # shuts it down. A step still running needs worker threads until it is cut off, so the
        # loop gets its own executor first, and again afterwards (a DBOS step that started in
        # between took the default back). The loop shuts it down when it closes.
        executor = ThreadPoolExecutor(thread_name_prefix="mage-loop")
        loop.set_default_executor(executor)
        # In a thread of its own: DBOS waits by sleeping, and the jobs it waits for run on this
        # event loop. A cancelled stop leaves that thread to finish without waiting for it.
        stopper = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mage-dbos-stop")
        try:
            await loop.run_in_executor(stopper, self._shut_down)
        finally:
            stopper.shutdown(wait=False)
            loop.set_default_executor(executor)
            _running = None
            self._queue = None

    def _shut_down(self) -> None:
        DBOS.destroy(workflow_completion_timeout_sec=_STOP_WAIT_S)
        checkpoint(self._system_database)

    async def submit(
        self, run_id: RunId, kind: str, *, partition_key: str, argument: JsonValue
    ) -> None:
        """Raises `ValueError` for an empty `partition_key`: DBOS would queue the job forever."""
        if not partition_key:
            raise ValueError(f"the job for run {run_id} has no partition key")
        assert self._queue is not None, "submit after start"
        with (
            SetWorkflowID(run_id, workflow_id_reuse_policy="return-existing"),
            SetEnqueueOptions(queue_partition_key=partition_key),
        ):
            await self._queue.enqueue_async(_job, run_id, kind, argument)

    async def cancel(self, run_id: RunId) -> None:
        """Cancels, with its children, the DBOS workflow of a job that is not running here (a
        queued job, or one of another version, which would otherwise hold its repository's
        partition forever) and of a running flow job. A running job of steps stops at its next
        `report()`.

        Precondition: the run is already recorded `cancelled` (or `interrupted`). A queued job
        that DBOS starts between the status read and the cancel then finds its run not running and
        runs no step body. A cancelled workflow never reaches `mage.finish`: DBOS stops it at its
        next operation, with a `BaseException`.
        """
        workflow = await DBOS.get_workflow_status_async(run_id)
        state = job_status(workflow, application_version=self._application_version).state
        if state in _CANCELLED_IN_DBOS or (
            state is JobState.RUNNING and self._runs_a_flow(workflow)
        ):
            await DBOS.cancel_workflow_async(run_id, cancel_children=True)

    def _runs_a_flow(self, workflow: WorkflowStatus | None) -> bool:
        """Whether the job's kind, read from its workflow's inputs, is run by a root flow."""
        if workflow is None or workflow.input is None:
            return False
        kind = workflow.input["args"][1]  # `mage.job(run_id, kind, argument)`
        definition = self._jobs.definitions.get(kind)
        return definition is not None and definition.root is not None

    async def cancel_not_resumable(self) -> int:
        """Cancels the DBOS workflow of every job another version left unfinished, whether MAGE
        still records its run or not (an upgrade may have deleted it).

        Raises whatever DBOS raises when it cannot list or cancel the workflows. Start-up then
        fails loudly, by design: a left job it missed would hold its repository forever, so
        never swallow the error."""
        unfinished = await DBOS.list_workflows_async(
            status=list(_UNFINISHED_IN_DBOS), load_input=False, load_output=False
        )
        left = [
            workflow.workflow_id
            for workflow in unfinished
            if job_status(workflow, application_version=self._application_version).state
            is JobState.NOT_RESUMABLE
        ]
        if left:
            await DBOS.cancel_workflows_async(left)
        return len(left)

    async def status(self, run_id: RunId) -> JobStatus:
        return job_status(
            await DBOS.get_workflow_status_async(run_id),
            application_version=self._application_version,
        )

    async def child_states(self, run_id: RunId) -> Mapping[str, JobState]:
        """Every workflow whose id starts `<run id>/`: the run's child flows, at any depth."""
        prefix = f"{run_id}/"
        children = await DBOS.list_workflows_async(workflow_id_prefix=prefix, load_input=False)
        return {
            child.workflow_id.removeprefix(prefix): job_status(
                child, application_version=self._application_version
            ).state
            for child in children
        }

    async def wait(self, run_id: RunId, *, timeout_s: float) -> JobStatus:
        async with asyncio.timeout(timeout_s):
            # The job's state lives in DBOS's system database, so it is polled, not awaited.
            while (status := await self.status(run_id)).state not in _SETTLED:  # noqa: ASYNC110
                await asyncio.sleep(self._polling_interval_s)
        return status

    def _config(self) -> DBOSConfig:
        return {
            "name": _APPLICATION,
            "system_database_url": URL.create(
                "sqlite", database=str(self._system_database)
            ).render_as_string(hide_password=False),
            "application_version": self._application_version,
            # DBOS recovers only its executor's workflows, and `DBOS__VMID` would rename it.
            "executor_id": _EXECUTOR,
            # No pool: DBOS disposes the system database's engine while its executor threads
            # still run, and a pooled connection such a thread opens after that, or returns
            # to the pool the dispose discarded, is never closed and is finalised unclosed by the
            # garbage collector. Without a pool every connection ends when its use does.
            "db_engine_kwargs": {"poolclass": NullPool},
            "log_level": "WARNING",
            "enable_otlp": False,
            "notification_listener_polling_interval_sec": self._polling_interval_s,
        }
