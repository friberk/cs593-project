"""The start-up reconcile rule: what to do with a run MAGE records as active, given the state of its
job. Pure; the use case applies the action through the `RunRecorder`."""

from dataclasses import dataclass

from mage_core.jobs import JobState, JobStatus
from mage_core.runs import Run, RunStatus


@dataclass(frozen=True)
class Leave:
    """Nothing to do: the runner resumes the job, or the run has already finished."""


@dataclass(frozen=True)
class Finalise:
    """The job finished while MAGE's record did not: record the run as `status`."""

    status: RunStatus


@dataclass(frozen=True)
class Interrupt:
    """The job is lost or will not resume: record the run `interrupted` (error `interrupted`), and
    cancel the job when `cancel_job` says it would otherwise linger."""

    cancel_job: bool


type ReconcileAction = Leave | Finalise | Interrupt


def reconcile_action(run: Run, status: JobStatus) -> ReconcileAction:
    if run.is_terminal:
        return Leave()
    match status.state:
        case JobState.QUEUED | JobState.RUNNING:
            return Leave()
        case JobState.SUCCEEDED:
            return Finalise(RunStatus.SUCCEEDED)
        case JobState.CANCELLED:
            return Finalise(RunStatus.CANCELLED)
        case JobState.FAILED | JobState.UNKNOWN:
            return Interrupt(cancel_job=False)
        case JobState.NOT_RESUMABLE:
            return Interrupt(cancel_job=True)
