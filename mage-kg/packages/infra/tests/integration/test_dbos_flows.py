"""Flow jobs on DBOS: what a killed engine leaves is resumed from what DBOS kept, and a cancel
frees the job's repository at once.

The kill test runs `dbos_harness.py` in a subprocess, as `test_dbos_resume.py` does: its `flow`
job's root runs a task, then two children; it is SIGKILLed once the `done` child has finished
and the `held` child is inside its task, then a second harness resumes it on the same folder.
"""

import asyncio
import logging
from collections import Counter
from pathlib import Path

import pytest
from mage_core.jobs import Flow, FlowContext, JobDefinition, JobState, JobStatus
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import DECLARED_STEPS, RunStatus, StepStatus
from mage_core.testing.runs import FakeRunStore
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.testing.jobs import DbosHarness, make_dbos_runner, queue_run

_VERSION = "0.1.0+wf1"
_WAIT_S = 30.0


def test_after_a_kill_a_finished_task_is_not_run_again_and_a_finished_child_is_not_started_again(
    dbos_harness: DbosHarness,
) -> None:
    dbos_harness.kill_when("flow-start", _VERSION, "flow ready")

    result = dbos_harness.run("flow-resume", _VERSION)

    assert result == {
        "job": "succeeded",
        "run": "succeeded",
        "children": {"done": "succeeded", "held": "succeeded"},
    }
    assert Counter(dbos_harness.marks()) == {
        "prepare run_1": 1,  # the root's task had finished before the kill
        "done started": 1,  # and so had this child
        "done finished": 1,
        "held started": 2,  # the task cut off by the kill runs again from its start
        "held finished": 1,
        "flow ready": 1,
    }


def test_a_stop_never_cancels_a_flows_children(dbos_harness: DbosHarness) -> None:
    # `flow-stop` stops its engine while the root waits for its children, and DBOS's own wait
    # raises under the stop: that is the stop's doing, so the children are left to the next start.
    dbos_harness.run("flow-stop", _VERSION)

    result = dbos_harness.run("flow-resume", _VERSION)

    assert result == {
        "job": "succeeded",
        "run": "succeeded",
        "children": {"done": "succeeded", "held": "succeeded"},
    }


async def test_a_stop_cuts_a_flow_off_and_the_next_start_resumes_it_with_its_children(
    tmp_path: Path, dbos_recorder: RunRecorder, dbos_runs: FakeRunStore
) -> None:
    # The cut-off task raises once the stop has begun, as teardown does: that is the stop's doing,
    # so neither the task, its flow, nor its sibling still waiting for it is ended by it.
    system_database = tmp_path / "dbos.sqlite3"
    entered, release = asyncio.Event(), asyncio.Event()
    calls: list[str] = []
    first, *rest = DECLARED_STEPS["derive"]

    def flows(*, cut_off: bool) -> tuple[Flow, Flow]:
        async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
            async def work() -> JsonValue:
                calls.append(f"{argument}")
                if cut_off and argument == "cut":
                    entered.set()
                    await release.wait()
                    raise RuntimeError("cannot schedule new futures after shutdown")
                return argument

            return await context.task("work", work)

        async def root(context: FlowContext, argument: JsonValue) -> JsonValue:
            await context.step_started(first)
            await context.children("part", [("done", "done"), ("cut", "cut")])
            await context.step_finished(first)
            for step in rest:
                await context.step_started(step)
                await context.step_finished(step)
            return None

        return Flow("root", root), Flow("part", part)

    async def start(*, cut_off: bool) -> DbosJobRunner:
        runner = make_dbos_runner(system_database, dbos_recorder)
        for flow in flows(cut_off=cut_off):
            await runner.define_flow(flow)
        await runner.define(JobDefinition("derive", root="root"))
        await runner.start()
        return runner

    runner = await start(cut_off=True)
    try:
        await queue_run(dbos_recorder, runner, "run_1")
        async with asyncio.timeout(_WAIT_S):
            await entered.wait()
            while (await runner.child_states("run_1")).get("done") is not JobState.SUCCEEDED:  # noqa: ASYNC110
                await asyncio.sleep(0.02)  # DBOS's state lives in its database: it is polled
            stopping = asyncio.create_task(runner.stop())
            await asyncio.sleep(0)  # one turn of the loop: the stop has begun
            release.set()
            await stopping
    finally:
        await runner.stop()  # nothing, once the test stopped it

    run = await dbos_runs.get("run_1")
    assert run is not None
    assert (run.status, run.step(first).status, run.error) == (
        RunStatus.RUNNING,
        StepStatus.RUNNING,
        None,
    )

    resumed = await start(cut_off=False)
    try:
        assert await resumed.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        assert await resumed.child_states("run_1") == {
            "done": JobState.SUCCEEDED,
            "cut": JobState.SUCCEEDED,
        }
    finally:
        await resumed.stop()
    assert sorted(calls) == ["cut", "cut", "done"]


async def test_a_cancelled_job_records_no_failure_and_holds_no_partition(
    tmp_path: Path,
    dbos_recorder: RunRecorder,
    dbos_runs: FakeRunStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The cancelled job's task body stays inside until the next job of its repository has
    # started: a job that held the partition until its body exits would never let it start.
    inside, cut_off, next_started, exited = (asyncio.Event() for _ in range(4))
    first, *rest = DECLARED_STEPS["derive"]

    async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
        async def hold() -> JsonValue:
            inside.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cut_off.set()
                await next_started.wait()
                exited.set()
                raise
            return None

        return await context.task("hold", hold)

    async def root(context: FlowContext, argument: JsonValue) -> JsonValue:
        await context.step_started(first)
        if context.run_id == "run_1":
            await context.children("part", [("held", None)])
        else:
            next_started.set()
        await context.step_finished(first)
        for step in rest:
            await context.step_started(step)
            await context.step_finished(step)
        return None

    runner = make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder)
    await runner.define_flow(Flow("root", root))
    await runner.define_flow(Flow("part", part))
    await runner.define(JobDefinition("derive", root="root"))
    await runner.start()
    try:
        await queue_run(dbos_recorder, runner, "run_1")
        await asyncio.wait_for(inside.wait(), _WAIT_S)

        await dbos_recorder.cancelled("run_1")
        await runner.cancel("run_1")
        await queue_run(dbos_recorder, runner, "run_2")

        assert await runner.wait("run_2", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
        await asyncio.wait_for(exited.wait(), _WAIT_S)
        assert cut_off.is_set()
        assert await runner.status("run_1") == JobStatus(JobState.CANCELLED, None)
        assert await runner.child_states("run_1") == {"held": JobState.CANCELLED}
    finally:
        await runner.stop()

    run = await dbos_runs.get("run_1")
    assert run is not None
    assert (run.status, run.error) == (RunStatus.CANCELLED, None)
    assert [step.status for step in run.steps] == [StepStatus.CANCELLED, *[StepStatus.SKIPPED] * 7]
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("mage") and record.levelno >= logging.WARNING
    ] == []
