from datetime import UTC, datetime

import pytest
from mage_core.jobs import StepContext
from mage_core.recorder import RunRecorder
from mage_core.runs import Run, RunCancelled, RunError
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.runs import FakeRunStore

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


@pytest.fixture
def runs() -> FakeRunStore:
    return FakeRunStore()


@pytest.fixture
def recorder(runs: FakeRunStore) -> RunRecorder:
    return RunRecorder(runs, FakeRunEventLog(FakeEventFeed()), FakeClock(START))


async def resolving(recorder: RunRecorder) -> StepContext:
    await recorder.queued(Run.new("run_1", "repo_a", "derive", START, trigger="manual"))
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")
    return StepContext("run_1", "system", recorder)


async def test_report_records_progress(recorder: RunRecorder, runs: FakeRunStore) -> None:
    context = await resolving(recorder)

    await context.report(3, 10)

    run = await runs.get("run_1")
    assert run is not None
    step = run.step("system")
    assert (step.done, step.total) == (3, 10)


async def test_report_raises_cancelled_once_the_run_is_cancelled(recorder: RunRecorder) -> None:
    context = await resolving(recorder)
    await recorder.cancelled("run_1")

    with pytest.raises(RunCancelled) as raised:
        await context.report(3, 10)

    assert raised.value.run_id == "run_1"


async def test_report_raises_cancelled_once_the_run_is_interrupted(recorder: RunRecorder) -> None:
    context = await resolving(recorder)
    await recorder.interrupted("run_1", RunError("interrupted", "the engine stopped"))

    with pytest.raises(RunCancelled) as raised:
        await context.report(3, 10)

    assert raised.value.run_id == "run_1"


async def test_report_raises_cancelled_once_the_run_no_longer_exists(
    recorder: RunRecorder,
) -> None:
    # Removing a repository deletes its runs; a step still running must stop.
    context = StepContext("run_gone", "system", recorder)

    with pytest.raises(RunCancelled) as raised:
        await context.report(3, 10)

    assert raised.value.run_id == "run_gone"
