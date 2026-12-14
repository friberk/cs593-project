"""Stopping `DbosJobRunner` while a job runs: whatever the job raises from then on cuts it off.
It is neither recorded failed (by MAGE) nor recorded at all (by DBOS), and the next start runs
the cut-off step again."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mage_core.jobs import JobDefinition, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import Run, RunStatus, StepStatus
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.runs import FakeRunStore
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.testing.jobs import (
    T0,
    StartDbosRunner,
    derive_job,
    make_dbos_runner,
    pass_through,
    queue_run,
)

WAIT_S = 30.0


class RefusingRunStore(FakeRunStore):
    """A run store whose `save` raises for the runs `refuses` names, as a database being shut
    down under a late write does."""

    def __init__(self) -> None:
        super().__init__()
        self.refuses: Callable[[Run], bool] = lambda _run: False

    async def save(self, run: Run) -> None:
        if self.refuses(run):
            raise RuntimeError("the database is closed")
        await super().save(run)


class Gate:
    """A step body that waits until the test lets it end."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    async def body(self, _context: StepContext, value: JsonValue) -> JsonValue:
        self.entered.set()
        await self.release.wait()
        return value


@asynccontextmanager
async def running(
    system_database: Path, recorder: RunRecorder, job: JobDefinition
) -> AsyncGenerator[DbosJobRunner]:
    runner = make_dbos_runner(system_database, recorder)
    await runner.define(job)
    await runner.start()
    try:
        yield runner
    finally:
        await runner.stop()  # nothing, once the test stopped it


async def stop_while_released(runner: DbosJobRunner, gate: Gate) -> None:
    """Stops the runner, and lets the gated step end once the stop has begun."""
    stopping = asyncio.create_task(runner.stop())
    await asyncio.sleep(0)  # one turn of the loop: the stop has begun
    gate.release.set()
    await stopping


def recorder_over(store: FakeRunStore) -> RunRecorder:
    return RunRecorder(store, FakeRunEventLog(FakeEventFeed()), FakeClock(T0))


async def resumed_run(system_database: Path, store: FakeRunStore) -> Run:
    """The run once a new runner, with steps that pass, has resumed and finished it."""
    async with running(system_database, recorder_over(store), derive_job()) as resumed:
        await resumed.wait("run_1", timeout_s=WAIT_S)
    run = await store.get("run_1")
    assert run is not None
    return run


async def test_a_step_cut_off_by_a_stop_is_not_failed_and_runs_again_on_the_next_start(
    tmp_path: Path,
    dbos_recorder: RunRecorder,
    dbos_runs: FakeRunStore,
    start_dbos_runner: StartDbosRunner,
) -> None:
    system_database = tmp_path / "dbos.sqlite3"
    entered, release = asyncio.Event(), asyncio.Event()

    async def cut_off(_context: StepContext, _value: JsonValue) -> JsonValue:
        entered.set()
        await release.wait()
        raise RuntimeError("cannot schedule new futures after shutdown")  # as teardown does

    runner = make_dbos_runner(system_database, dbos_recorder)
    await runner.define(derive_job(structure_step=cut_off))
    await runner.start()
    await queue_run(dbos_recorder, runner, "run_1")
    async with asyncio.timeout(WAIT_S):
        await entered.wait()
        stopping = asyncio.create_task(runner.stop())
        await asyncio.sleep(0)  # one turn of the loop: the stop has begun
        release.set()
        await stopping

    run = await dbos_runs.get("run_1")
    assert run is not None
    assert run.status is RunStatus.RUNNING
    assert run.step("structure").status is StepStatus.RUNNING
    assert run.step("structure").error is None

    resumed = await start_dbos_runner(system_database, derive_job())
    await resumed.wait("run_1", timeout_s=WAIT_S)

    run = await dbos_runs.get("run_1")
    assert run is not None
    assert run.status is RunStatus.SUCCEEDED


async def test_a_step_whose_end_cannot_be_recorded_during_a_stop_runs_again(
    tmp_path: Path,
) -> None:
    """The body succeeded, but recording `step_finished` failed under the stop: DBOS must not keep
    that failure as the step's outcome."""
    system_database = tmp_path / "dbos.sqlite3"
    store = RefusingRunStore()
    recorder = recorder_over(store)
    gate = Gate()
    async with running(system_database, recorder, derive_job(structure_step=gate.body)) as runner:
        await queue_run(recorder, runner, "run_1")
        async with asyncio.timeout(WAIT_S):
            await gate.entered.wait()
            store.refuses = lambda run: run.step("structure").status is StepStatus.SUCCEEDED
            await stop_while_released(runner, gate)
    store.refuses = lambda _run: False

    run = await resumed_run(system_database, store)

    assert run.status is RunStatus.SUCCEEDED


async def test_a_job_whose_ending_cannot_be_recorded_during_a_stop_is_not_failed(
    tmp_path: Path,
) -> None:
    """`succeeded` failed under the stop: the job is cut off, not recorded failed."""
    system_database = tmp_path / "dbos.sqlite3"
    store = RefusingRunStore()
    recorder = recorder_over(store)
    gate = Gate()
    async with running(system_database, recorder, derive_job(structure_step=gate.body)) as runner:
        await queue_run(recorder, runner, "run_1")
        async with asyncio.timeout(WAIT_S):
            await gate.entered.wait()
            store.refuses = lambda run: run.status is RunStatus.SUCCEEDED
            await stop_while_released(runner, gate)
    store.refuses = lambda _run: False

    run = await store.get("run_1")
    assert run is not None
    assert run.status is RunStatus.RUNNING
    assert (await resumed_run(system_database, store)).status is RunStatus.SUCCEEDED


async def test_a_job_that_outlives_its_stop_is_cut_off_without_an_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The step's body ends only after the stop has finished and DBOS is gone: nothing the job
    does next can reach DBOS, and none of it is an error."""
    system_database = tmp_path / "dbos.sqlite3"
    store = FakeRunStore()
    recorder = recorder_over(store)
    gate = Gate()
    job = derive_job(system_step=gate.body, structure_step=pass_through)
    async with running(system_database, recorder, job) as runner:
        await queue_run(recorder, runner, "run_1")
        async with asyncio.timeout(WAIT_S):
            await gate.entered.wait()
            await runner.stop()  # gives up on the job after its wait
            jobs = [
                task
                for task in asyncio.all_tasks()
                if task.get_coro().__qualname__ == "_execute_workflow_async"  # pyright: ignore[reportOptionalMemberAccess, reportAttributeAccessIssue]
            ]
            assert len(jobs) == 1
            with caplog.at_level(logging.ERROR):
                gate.release.set()
                await asyncio.wait(jobs)

    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []
    run = await store.get("run_1")
    assert run is not None
    assert run.status is RunStatus.RUNNING
    assert (await resumed_run(system_database, store)).status is RunStatus.SUCCEEDED
