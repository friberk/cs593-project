import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest
from mage_core.jobs import JobState, JobStatus
from mage_core.recorder import RunRecorder
from mage_core.runs import Run, RunError, RunStatus
from mage_core.testing.app import fake_app
from mage_core.testing.jobs import FakeJobRunner
from mage_core.usecases import AppPorts, ReconcileReport, reconcile_runs

T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)

type Prepare = Callable[[RunRecorder, str], Awaitable[None]]


class StatusRunner(FakeJobRunner):
    """A runner left behind by an earlier engine: it reports the given job states, and records
    which jobs are cancelled."""

    def __init__(self, recorder: RunRecorder, *, runs_concurrency: int = 2) -> None:
        super().__init__(recorder, runs_concurrency=runs_concurrency)
        self.states: dict[str, JobState] = {}
        self.cancelled: list[str] = []

    async def status(self, run_id: str) -> JobStatus:
        return JobStatus(self.states.get(run_id, JobState.UNKNOWN), None)

    async def cancel(self, run_id: str) -> None:
        self.cancelled.append(run_id)


async def queued(recorder: RunRecorder, run_id: str) -> None:
    pass


async def running(recorder: RunRecorder, run_id: str) -> None:
    await recorder.started(run_id)


async def every_step_done(recorder: RunRecorder, run_id: str) -> None:
    await recorder.started(run_id)
    for step in (
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
        "views",
    ):
        await recorder.step_started(run_id, step)
        await recorder.step_finished(run_id, step)


async def finished(recorder: RunRecorder, run_id: str) -> None:
    await every_step_done(recorder, run_id)
    await recorder.succeeded(run_id)


async def record(ports: AppPorts, run_id: str, prepare: Prepare) -> None:
    await ports.recorder.queued(Run.new(run_id, f"repo_{run_id}", "derive", T0, trigger="manual"))
    await prepare(ports.recorder, run_id)


async def recorded(ports: AppPorts, run_id: str) -> Run:
    run = await ports.runs.get(run_id)
    assert run is not None
    return run


async def status_of(ports: AppPorts, run_id: str) -> RunStatus:
    return (await recorded(ports, run_id)).status


def runner_of(runners: list[StatusRunner]) -> Callable[[RunRecorder], StatusRunner]:
    def make(recorder: RunRecorder) -> StatusRunner:
        runners.append(StatusRunner(recorder))
        return runners[-1]

    return make


async def test_reconcile_runs_applies_the_rule_to_every_active_run() -> None:
    cases: list[tuple[str, Prepare, JobState, RunStatus]] = [
        ("run_queued", queued, JobState.QUEUED, RunStatus.QUEUED),
        ("run_running", running, JobState.RUNNING, RunStatus.RUNNING),
        ("run_done", every_step_done, JobState.SUCCEEDED, RunStatus.SUCCEEDED),
        ("run_cancelled", running, JobState.CANCELLED, RunStatus.CANCELLED),
        ("run_failed", running, JobState.FAILED, RunStatus.INTERRUPTED),
        ("run_lost", queued, JobState.UNKNOWN, RunStatus.INTERRUPTED),
        ("run_old", running, JobState.NOT_RESUMABLE, RunStatus.INTERRUPTED),
        ("run_over", finished, JobState.FAILED, RunStatus.SUCCEEDED),  # not active: untouched
    ]
    runners: list[StatusRunner] = []
    async with fake_app(make_jobs=runner_of(runners)) as app:
        ports = app.ports
        for run_id, prepare, state, _ in cases:
            await record(ports, run_id, prepare)
            runners[0].states[run_id] = state

        report = await reconcile_runs(ports)

        assert report == ReconcileReport(left=2, finalised=2, interrupted=3)
        assert {run_id: await status_of(ports, run_id) for run_id, *_ in cases} == {
            run_id: expected for run_id, _, _, expected in cases
        }
        assert runners[0].cancelled == ["run_old"]
        interrupted = [
            str(e.run_id)
            for e in await ports.events.after(0)
            if str(e.type) == "run.finished" and e.payload["status"] == "interrupted"
        ]
        assert sorted(interrupted) == ["run_failed", "run_lost", "run_old"]


async def test_reconcile_runs_interrupts_a_run_the_recorder_cannot_finalise(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The job finished, but MAGE's record of its steps did not: the run cannot be `succeeded`.
    runners: list[StatusRunner] = []
    async with fake_app(make_jobs=runner_of(runners)) as app:
        ports = app.ports
        await record(ports, "run_torn", running)
        runners[0].states["run_torn"] = JobState.SUCCEEDED

        with caplog.at_level(logging.WARNING, logger="mage_core.usecases.runs"):
            report = await reconcile_runs(ports)

        assert report == ReconcileReport(left=0, finalised=0, interrupted=1)
        run = await recorded(ports, "run_torn")
        assert run.status is RunStatus.INTERRUPTED
        assert run.error == RunError("interrupted", "The engine stopped before the run finished.")
        assert "run_torn" in caplog.text


async def test_reconcile_runs_names_why_a_run_was_interrupted() -> None:
    runners: list[StatusRunner] = []
    async with fake_app(make_jobs=runner_of(runners)) as app:
        ports = app.ports
        await record(ports, "run_lost", running)
        await record(ports, "run_old", running)
        runners[0].states["run_old"] = JobState.NOT_RESUMABLE

        await reconcile_runs(ports)

        errors = {
            run_id: (await recorded(ports, run_id)).error for run_id in ("run_lost", "run_old")
        }
        assert errors == {
            "run_lost": RunError("interrupted", "The engine stopped before the run finished."),
            "run_old": RunError(
                "interrupted",
                "Another version of MAGE started the run, and this one cannot resume it.",
            ),
        }
