from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from mage_core.jobs import JobState, JobStatus
from mage_core.reconcile import Finalise, Interrupt, Leave, ReconcileAction, reconcile_action
from mage_core.runs import Run, RunError, RunStatus

T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
ERROR = RunError("interrupted", "the engine stopped during the run")

# The Global Constraints table: what start-up does with an active run, given its job's state.
RULE: dict[JobState, ReconcileAction] = {
    JobState.QUEUED: Leave(),
    JobState.RUNNING: Leave(),
    JobState.SUCCEEDED: Finalise(RunStatus.SUCCEEDED),
    JobState.CANCELLED: Finalise(RunStatus.CANCELLED),
    JobState.FAILED: Interrupt(cancel_job=False),
    JobState.UNKNOWN: Interrupt(cancel_job=False),
    JobState.NOT_RESUMABLE: Interrupt(cancel_job=True),
}


def at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


def queued() -> Run:
    return Run.new("run_1", "repo_a", "derive", at(0), trigger="manual")


ACTIVE: dict[RunStatus, Callable[[], Run]] = {
    RunStatus.QUEUED: queued,
    RunStatus.RUNNING: lambda: queued().start(at(1)).start_step("system", at(2)),
}

TERMINAL: dict[RunStatus, Callable[[], Run]] = {
    RunStatus.SUCCEEDED: lambda: (
        queued()
        .start(at(1))
        .start_step("system", at(2))
        .finish_step("system", at(3))
        .start_step("structure", at(3))
        .finish_step("structure", at(4))
        .start_step("behavior", at(4))
        .finish_step("behavior", at(5))
        .start_step("verification", at(5))
        .finish_step("verification", at(6))
        .start_step("requirements", at(6))
        .finish_step("requirements", at(6))
        .start_step("specification", at(6))
        .finish_step("specification", at(6))
        .start_step("verdicts", at(6))
        .finish_step("verdicts", at(6))
        .start_step("views", at(6))
        .finish_step("views", at(6))
        .succeed(at(6))
    ),
    RunStatus.FAILED: lambda: queued().start(at(1)).fail(at(2), ERROR),
    RunStatus.CANCELLED: lambda: queued().cancel(at(1)),
    RunStatus.INTERRUPTED: lambda: queued().interrupt(at(1), ERROR),
}


def test_the_rule_covers_every_job_state() -> None:
    assert set(RULE) == set(JobState)


@pytest.mark.parametrize("state", list(JobState))
@pytest.mark.parametrize("status", list(ACTIVE))
def test_reconcile_rule(status: RunStatus, state: JobState) -> None:
    run = ACTIVE[status]()
    assert run.status is status

    assert reconcile_action(run, JobStatus(state, None)) == RULE[state]


@pytest.mark.parametrize("state", list(JobState))
@pytest.mark.parametrize("status", list(TERMINAL))
def test_terminal_runs_are_never_reconciled(status: RunStatus, state: JobState) -> None:
    run = TERMINAL[status]()
    assert run.status is status

    assert reconcile_action(run, JobStatus(state, None)) == Leave()
