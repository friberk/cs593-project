"""The `JobRunner` contract on DBOS over SQLite, with a fresh system database per test."""

import asyncio
from pathlib import Path

import pytest
from mage_core.jobs import JobState, JobStatus
from mage_core.recorder import RunRecorder
from mage_core.testing.jobs import JobRunnerContract, LeaveNotResumableJob, LeftJob, MakeRunner
from mage_infra.jobs.dbos_runner import DbosJobRunner
from mage_infra.testing.jobs import (
    DBOS_APPLICATION_VERSION,
    DBOS_POLLING_S,
    DbosHarness,
    StartDbosRunner,
    derive_job,
    queue_run,
)

_EARLIER_VERSION = "0.1.0+wf0"


class TestDbosJobRunnerContract(JobRunnerContract):
    quiet_period_s = 0.5
    """Many queue polls, plus the thread hops between DBOS dequeuing a job and its step body
    running, so a job that wrongly starts shows within the period."""

    @pytest.fixture
    def make_runner(self, tmp_path: Path) -> MakeRunner:
        def make(recorder: RunRecorder, *, runs_concurrency: int) -> DbosJobRunner:
            return DbosJobRunner(
                system_database=tmp_path / "dbos.sqlite3",
                application_version=DBOS_APPLICATION_VERSION,
                recorder=recorder,
                runs_concurrency=runs_concurrency,
                polling_interval_s=DBOS_POLLING_S,
            )

        return make

    @pytest.fixture
    def leave_not_resumable_job(self, dbos_harness: DbosHarness) -> LeaveNotResumableJob:
        """Kills the harness, on the system database `make_runner` opens, while `run_1` of
        `repo_a` is mid-step under an earlier workflow revision."""

        async def leave() -> LeftJob:
            await asyncio.to_thread(dbos_harness.kill_mid_structure, _EARLIER_VERSION)
            return LeftJob("run_1", "repo_a")

        return leave


async def test_submit_refuses_a_job_without_a_partition_key(
    tmp_path: Path, start_dbos_runner: StartDbosRunner, dbos_recorder: RunRecorder
) -> None:
    # DBOS would leave a job without a key on a partitioned queue `ENQUEUED` forever.
    runner = await start_dbos_runner(tmp_path / "dbos.sqlite3", derive_job())

    with pytest.raises(ValueError, match="partition key"):
        await queue_run(dbos_recorder, runner, "run_1", partition_key="")

    assert await runner.status("run_1") == JobStatus(JobState.UNKNOWN, None)
