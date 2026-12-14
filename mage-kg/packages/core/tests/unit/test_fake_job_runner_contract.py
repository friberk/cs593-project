import asyncio
import gc
import logging
from datetime import UTC, datetime

import pytest
from mage_core.jobs import JobDefinition, JobRunner, JobState, JobStatus, Step, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import Run, RunError
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.jobs import (
    FakeJobRunner,
    JobRunnerContract,
    LeaveNotResumableJob,
    LeftJob,
    MakeRunner,
)
from mage_core.testing.runs import FakeRunStore

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


class TestFakeJobRunnerContract(JobRunnerContract):
    @pytest.fixture
    def left_jobs(self) -> list[LeftJob]:
        """The jobs another version left, which every runner made from then on finds."""
        return []

    @pytest.fixture
    def make_runner(self, left_jobs: list[LeftJob]) -> MakeRunner:
        def make(recorder: RunRecorder, *, runs_concurrency: int) -> JobRunner:
            runner = FakeJobRunner(recorder, runs_concurrency=runs_concurrency)
            for left in left_jobs:
                runner.leave_not_resumable(left.run_id, partition_key=left.partition_key)
            return runner

        return make

    @pytest.fixture
    def leave_not_resumable_job(self, left_jobs: list[LeftJob]) -> LeaveNotResumableJob:
        async def leave() -> LeftJob:
            left_jobs.append(LeftJob("run_old", "repo_a"))
            return left_jobs[-1]

        return leave


class BrokenRunStore(FakeRunStore):
    """A store whose database has gone away."""

    def __init__(self) -> None:
        super().__init__()
        self.broken = False

    async def get(self, run_id: str) -> Run | None:
        if self.broken:
            raise ConnectionError("the database is gone")
        return await super().get(run_id)


async def passthrough(context: StepContext, value: JsonValue) -> JsonValue:
    return value


async def test_a_broken_recorder_fails_the_job_and_leaves_no_task_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A captured log record of the runner's error would keep its traceback, and with it the
    # job's task, alive past the collection below; the logging is not what is under test.
    monkeypatch.setattr(logging.getLogger("mage_core.testing.jobs"), "disabled", True)
    reported: list[str] = []
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _, context: reported.append(str(context["message"])))
    runs = BrokenRunStore()
    recorder = RunRecorder(runs, FakeRunEventLog(FakeEventFeed()), FakeClock(START))
    runner = FakeJobRunner(recorder)
    await runner.define(
        JobDefinition(
            "derive",
            (
                Step("system", passthrough),
                Step("structure", passthrough),
                Step("behavior", passthrough),
            ),
        )
    )
    await runner.start()
    await recorder.queued(Run.new("run_1", "repo_a", "derive", START, trigger="manual"))
    runs.broken = True

    try:
        await runner.submit("run_1", "derive", partition_key="repo_a", argument=None)
        status = await runner.wait("run_1", timeout_s=5)
        del runner  # never stopped, so an exception left in its task is reported when collected
        gc.collect()
    finally:
        loop.set_exception_handler(previous)

    assert status == JobStatus(JobState.FAILED, RunError("internal-error", "ConnectionError"))
    assert reported == []
