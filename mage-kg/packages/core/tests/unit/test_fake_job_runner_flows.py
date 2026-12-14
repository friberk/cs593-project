"""`FakeJobRunner`'s own surface for flow jobs: `kill` and `restart`, which stand in for an engine
killed mid-run and started again (DBOS resumes the job from what it kept)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

import pytest
from mage_core.jobs import Flow, FlowContext, JobDefinition, JobState, JobStatus, Step, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import Run, RunError, RunFailure, RunStatus
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.jobs import PART_FLOW, FakeJobRunner, flow_job, root_flow
from mage_core.testing.runs import FakeRunStore

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
WAIT_S = 10.0
QUIET_S = 0.2

type Body = Callable[[FlowContext, JsonValue], Awaitable[JsonValue]]


class Gate:
    """Holds whoever passes until it opens; tells when someone is inside, and when someone was
    cut off inside."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.opened = asyncio.Event()
        self.cut_off = asyncio.Event()

    async def hold(self) -> None:
        self.entered.set()
        try:
            await self.opened.wait()
        except asyncio.CancelledError:
            self.cut_off.set()
            raise


@pytest.fixture
def runs() -> FakeRunStore:
    return FakeRunStore()


@pytest.fixture
def recorder(runs: FakeRunStore) -> RunRecorder:
    return RunRecorder(runs, FakeRunEventLog(FakeEventFeed()), FakeClock(T0))


@pytest.fixture
async def runner(recorder: RunRecorder) -> AsyncIterator[FakeJobRunner]:
    runner = FakeJobRunner(recorder)
    yield runner
    await runner.stop()


async def start(runner: FakeJobRunner, body: Body, part: Body | None = None) -> None:
    await runner.define_flow(root_flow(body))
    if part is not None:
        await runner.define_flow(Flow(PART_FLOW, part))
    await runner.define(flow_job())
    await runner.start()


async def queue(
    runner: FakeJobRunner,
    recorder: RunRecorder,
    run_id: str = "run_1",
    repository_id: str = "a",
    *,
    partition_key: str = "a",
) -> None:
    await recorder.queued(Run.new(run_id, repository_id, "derive", T0, trigger="manual"))
    await runner.submit(run_id, "derive", partition_key=partition_key, argument=None)


async def wait_for(event: asyncio.Event) -> None:
    await asyncio.wait_for(event.wait(), WAIT_S)


async def happens(event: asyncio.Event) -> bool:
    try:
        await asyncio.wait_for(event.wait(), QUIET_S)
    except TimeoutError:
        return False
    return True


def task_of(calls: list[str], name: str, gate: Gate | None = None) -> Callable[[], Awaitable[None]]:
    """A task body that notes `name` in `calls`, then passes `gate` if one is given."""

    async def body() -> None:
        calls.append(name)
        if gate is not None:
            await gate.hold()

    return body


async def test_a_restart_runs_no_finished_task_or_child_again(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    calls: list[str] = []
    gate = Gate()

    async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
        assert isinstance(argument, str)
        held = gate if argument == "held" else None
        await context.task("work", task_of(calls, f"{argument} work", held))
        return argument

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        await context.task("prepare", task_of(calls, "prepare"))
        return await context.children(PART_FLOW, [("done", "done"), ("held", "held")])

    await start(runner, body, part)
    await queue(runner, recorder)
    await wait_for(gate.entered)
    assert (await runner.child_states("run_1"))["done"] is JobState.SUCCEEDED
    gate.entered.clear()

    await runner.restart("run_1")

    await wait_for(gate.entered)  # the child cut off runs again from its start
    gate.opened.set()
    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert sorted(calls) == ["done work", "held work", "held work", "prepare"]


async def test_a_killed_job_is_still_running_and_holds_its_repository_until_restarted(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    gate = Gate()
    next_ran = asyncio.Event()

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        if context.run_id == "run_2":
            next_ran.set()
            return None
        await context.task("work", gate.hold)
        return None

    await start(runner, body)
    await queue(runner, recorder, "run_1")
    await wait_for(gate.entered)

    await runner.kill("run_1")

    assert gate.cut_off.is_set()
    assert await runner.status("run_1") == JobStatus(JobState.RUNNING, None)
    await queue(runner, recorder, "run_2", "b")  # another run, on run_1's partition
    assert not await happens(next_ran)
    gate.opened.set()
    await runner.restart("run_1")
    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert await runner.wait("run_2", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)


async def test_restarting_a_finished_job_runs_nothing(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    calls: list[str] = []

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        calls.append("body")
        return None

    await start(runner, body)
    await queue(runner, recorder)
    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)

    await runner.restart("run_1")

    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert calls == ["body"]


async def test_a_kept_task_failure_is_raised_again_after_a_restart_without_running(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    calls: list[str] = []
    gate = Gate()
    error = RunError("derive-stopped", "not satisfied")

    async def failing() -> JsonValue:
        calls.append("failing")
        raise RunFailure(error)

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        try:
            await context.task("failing", failing)
        except RunFailure as failure:
            calls.append(f"caught {failure.error.type}")
        await context.task("work", gate.hold)
        return None

    await start(runner, body)
    await queue(runner, recorder)
    await wait_for(gate.entered)

    await runner.restart("run_1")
    gate.opened.set()

    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert calls == ["failing", "caught derive-stopped", "caught derive-stopped"]


async def test_a_flow_that_takes_another_path_after_a_restart_fails_the_run(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    # DBOS refuses such a flow too (`DBOSUnexpectedStepError`): its steps are matched by place.
    executions: list[str] = []
    gate = Gate()

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        executions.append("body")
        key = "first" if len(executions) == 1 else "another"
        await context.task(key, task_of([], key))
        await context.task("work", gate.hold)
        return None

    await start(runner, body)
    await queue(runner, recorder)
    await wait_for(gate.entered)

    await runner.restart("run_1")

    expected = RunError("internal-error", "FlowNotDeterministic")
    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.FAILED, expected)


async def test_a_cancelled_flow_job_frees_its_repository_at_once(
    runner: FakeJobRunner, recorder: RunRecorder, runs: FakeRunStore
) -> None:
    gate = Gate()

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        if context.run_id == "run_1":
            await context.task("work", gate.hold)
        return None

    await start(runner, body)
    await queue(runner, recorder, "run_1")
    await wait_for(gate.entered)

    await recorder.cancelled("run_1")
    await runner.cancel("run_1")
    await queue(runner, recorder, "run_2")

    assert await runner.wait("run_2", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert gate.cut_off.is_set()
    assert await runner.status("run_1") == JobStatus(JobState.CANCELLED, None)
    run = await runs.get("run_1")
    assert run is not None
    assert (run.status, run.error) == (RunStatus.CANCELLED, None)


async def test_cancelling_a_killed_job_ends_it_and_frees_its_repository(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    gate = Gate()

    async def body(context: FlowContext, argument: JsonValue) -> JsonValue:
        if context.run_id == "run_1":
            await context.task("work", gate.hold)
        return None

    await start(runner, body)
    await queue(runner, recorder, "run_1")
    await wait_for(gate.entered)
    await runner.kill("run_1")

    await recorder.cancelled("run_1")
    await runner.cancel("run_1")
    await queue(runner, recorder, "run_2")

    assert await runner.wait("run_1", timeout_s=WAIT_S) == JobStatus(JobState.CANCELLED, None)
    assert await runner.wait("run_2", timeout_s=WAIT_S) == JobStatus(JobState.SUCCEEDED, None)


async def test_only_a_flow_job_is_killed_or_restarted(
    runner: FakeJobRunner, recorder: RunRecorder
) -> None:
    async def pass_through(context: StepContext, value: JsonValue) -> JsonValue:
        return value

    steps = (
        Step("system", pass_through),
        Step("structure", pass_through),
        Step("behavior", pass_through),
    )
    await runner.define(JobDefinition("derive", steps))
    await recorder.queued(Run.new("run_1", "a", "derive", T0, trigger="manual"))
    await runner.submit("run_1", "derive", partition_key="a", argument=None)

    with pytest.raises(ValueError, match="flow job"):
        await runner.kill("run_1")
    with pytest.raises(ValueError, match="flow job"):
        await runner.restart("run_1")
    with pytest.raises(ValueError, match="flow job"):
        await runner.restart("run_unknown")
