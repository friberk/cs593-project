from pathlib import Path

import pytest
from dbos import DBOS
from mage_core.health import ComponentHealth, HealthProbe, check_all
from mage_core.recorder import RunRecorder
from mage_core.testing.health import HealthProbeContract
from mage_infra.jobs.probe import JobRunnerProbe
from mage_infra.testing.jobs import StartDbosRunner, derive_job, make_dbos_runner


class TestJobRunnerProbeContract(HealthProbeContract):
    @pytest.fixture
    async def healthy_probe(  # pyright: ignore[reportIncompatibleMethodOverride] -- an async fixture
        self, tmp_path: Path, start_dbos_runner: StartDbosRunner
    ) -> HealthProbe:
        return JobRunnerProbe(await start_dbos_runner(tmp_path / "dbos.sqlite3", derive_job()))

    @pytest.fixture
    def failing_probe(self, tmp_path: Path, dbos_recorder: RunRecorder) -> HealthProbe:
        return JobRunnerProbe(make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder))


async def test_a_runner_never_started_is_not_running(
    tmp_path: Path, dbos_recorder: RunRecorder
) -> None:
    probe = JobRunnerProbe(make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder))

    assert await probe.check() == ComponentHealth("jobs", False, "not running")


async def test_a_stopped_runner_is_not_running(tmp_path: Path, dbos_recorder: RunRecorder) -> None:
    runner = make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder)
    await runner.define(derive_job())
    await runner.start()
    await runner.stop()

    assert await JobRunnerProbe(runner).check() == ComponentHealth("jobs", False, "not running")


async def test_a_runner_whose_dbos_is_gone_is_not_ok(
    tmp_path: Path, start_dbos_runner: StartDbosRunner
) -> None:
    runner = await start_dbos_runner(tmp_path / "dbos.sqlite3", derive_job())
    DBOS.destroy()  # behind the runner's back, as a test tearing DBOS down does

    (component,) = (await check_all([JobRunnerProbe(runner)])).components

    assert not component.ok
