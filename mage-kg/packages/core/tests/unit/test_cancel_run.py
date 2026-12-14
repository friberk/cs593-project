from datetime import UTC, datetime

import pytest
from mage_core.jobs import JobState
from mage_core.recorder import RunRecorder
from mage_core.runs import (
    Run,
    RunError,
    RunNotCancellable,
    RunNotFound,
    RunStatus,
    StepStatus,
)
from mage_core.testing.app import PLAIN_FOLDER, WAIT_S, FakeApp, HeldJob, fake_app, start_run
from mage_core.testing.jobs import FakeJobRunner
from mage_core.testing.runs import FakeRunStore
from mage_core.usecases import AppPorts, cancel_run

T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


class WatchedRunner(FakeJobRunner):
    """Records, for every `cancel`, the status MAGE recorded for the run at that moment."""

    def __init__(self, recorder: RunRecorder, *, runs_concurrency: int = 2) -> None:
        super().__init__(recorder, runs_concurrency=runs_concurrency)
        self.runs = FakeRunStore()
        self.status_at_cancel: list[RunStatus | None] = []

    async def cancel(self, run_id: str) -> None:
        run = await self.runs.get(run_id)
        self.status_at_cancel.append(None if run is None else run.status)
        await super().cancel(run_id)


async def recorded(ports: AppPorts, run_id: str) -> Run:
    run = await ports.runs.get(run_id)
    assert run is not None
    return run


async def held_run(app: FakeApp) -> tuple[Run, HeldJob]:
    """A manual run of a stored repository, held in its first step."""
    held = HeldJob()
    await app.ports.jobs.define(held.definition)
    repository = await app.store()
    run = await start_run(app.ports, repository.id)
    await held.until_entered()
    return run, held


async def test_cancel_run_records_cancelled_then_cancels_the_job() -> None:
    runners: list[WatchedRunner] = []

    def make_jobs(recorder: RunRecorder) -> WatchedRunner:
        runners.append(WatchedRunner(recorder))
        return runners[-1]

    async with fake_app(make_jobs=make_jobs) as app:
        runners[0].runs = app.stores.runs
        run, held = await held_run(app)

        cancelled = await cancel_run(app.ports, run.id)
        held.release()
        status = await app.ports.jobs.wait(run.id, timeout_s=WAIT_S)

        assert cancelled.status is RunStatus.CANCELLED
        assert runners[0].status_at_cancel == [RunStatus.CANCELLED]
        assert status.state is JobState.CANCELLED
        final = await recorded(app.ports, run.id)
        assert final.status is RunStatus.CANCELLED
        assert final.step("system").status is StepStatus.CANCELLED
        finished = [e for e in await app.ports.events.after(0) if str(e.type) == "run.finished"]
        assert [e.payload["status"] for e in finished] == ["cancelled"]


async def test_cancel_of_a_queued_run_means_its_job_never_starts() -> None:
    def one_at_a_time(recorder: RunRecorder) -> FakeJobRunner:
        return FakeJobRunner(recorder, runs_concurrency=1)

    async with fake_app(make_jobs=one_at_a_time) as app:
        plain = await app.store(PLAIN_FOLDER)
        busy, held = await held_run(app)
        waiting = await start_run(app.ports, plain.id)  # no slot left: it stays queued

        await cancel_run(app.ports, waiting.id)
        held.release()
        await app.ports.jobs.wait(busy.id, timeout_s=WAIT_S)

        assert (await app.ports.jobs.status(waiting.id)).state is JobState.CANCELLED
        final = await recorded(app.ports, waiting.id)
        assert final.status is RunStatus.CANCELLED
        assert final.started_at is None
        assert [step.status for step in final.steps] == [StepStatus.SKIPPED] * 8


async def test_cancel_of_a_finished_run_raises_not_cancellable() -> None:
    async with fake_app() as app:
        run, held = await held_run(app)
        held.release()
        await app.ports.jobs.wait(run.id, timeout_s=WAIT_S)
        events_before = await app.ports.events.after(0)

        with pytest.raises(RunNotCancellable) as raised:
            await cancel_run(app.ports, run.id)

        assert (raised.value.run_id, raised.value.status) == (run.id, RunStatus.SUCCEEDED)
        assert (await recorded(app.ports, run.id)).status is RunStatus.SUCCEEDED
        assert await app.ports.events.after(0) == events_before


async def test_cancelling_a_cancelled_run_again_raises_not_cancellable() -> None:
    async with fake_app() as app:
        run, held = await held_run(app)
        await cancel_run(app.ports, run.id)

        with pytest.raises(RunNotCancellable) as raised:
            await cancel_run(app.ports, run.id)

        assert raised.value.status is RunStatus.CANCELLED
        held.release()
        await app.ports.jobs.wait(run.id, timeout_s=WAIT_S)


async def test_cancel_of_an_unknown_run_raises_not_found() -> None:
    async with fake_app() as app:
        with pytest.raises(RunNotFound) as raised:
            await cancel_run(app.ports, "run_missing")

    assert raised.value.run_id == "run_missing"


class RacingRunStore(FakeRunStore):
    """A store where, once `race` is set, the next read of an active run is the last before it
    ends (`finish`) or goes with its repository (`remove`): what happens when the run ends
    between the use case's check and its cancel."""

    def __init__(self) -> None:
        super().__init__()
        self.race: str | None = None

    async def get(self, run_id: str) -> Run | None:
        run = await super().get(run_id)
        if run is not None and run.is_active and self.race is not None:
            race, self.race = self.race, None
            if race == "finish":
                await self.save(run.fail(T0, RunError("folder-missing", "/work/alpha is gone.")))
            else:
                del self._runs[run_id]
        return run


@pytest.mark.parametrize(
    ("race", "expected", "final_status"),
    [("finish", RunNotCancellable, RunStatus.FAILED), ("remove", RunNotFound, None)],
)
async def test_cancel_of_a_run_that_ends_meanwhile_is_refused(
    race: str, expected: type[Exception], final_status: RunStatus | None
) -> None:
    runs = RacingRunStore()
    async with fake_app(runs=runs) as app:
        run, held = await held_run(app)
        runs.race = race

        with pytest.raises(expected):
            await cancel_run(app.ports, run.id)

        held.release()
        await app.ports.jobs.wait(run.id, timeout_s=WAIT_S)
        final = await app.ports.runs.get(run.id)
        assert (None if final is None else final.status) == final_status
