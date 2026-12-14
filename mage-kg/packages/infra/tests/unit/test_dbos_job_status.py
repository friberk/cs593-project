"""DBOS workflow status → `JobStatus`, as the plan's Global Constraints map it."""

import pytest
from dbos import WorkflowStatus
from mage_core.jobs import JobState, JobStatus
from mage_core.runs import RunError
from mage_infra.jobs.dbos_runner import job_status

OURS = "0.1.0+wf3"
OLDER = "0.1.0+wf1"


def _workflow(
    status: str, *, app_version: str = OURS, output: object = None, error: Exception | None = None
) -> WorkflowStatus:
    workflow = WorkflowStatus()
    workflow.workflow_id = "run_1"
    workflow.status = status  # pyright: ignore[reportAttributeAccessIssue] -- a literal in DBOS
    workflow.app_version = app_version
    workflow.output = output
    workflow.error = error
    return workflow


_NO_COMMITS = RunError("no-commits", "the repository has no commits")


@pytest.mark.parametrize(
    ("workflow", "expected"),
    [
        pytest.param(None, JobStatus(JobState.UNKNOWN, None), id="no workflow"),
        pytest.param(_workflow("ENQUEUED"), JobStatus(JobState.QUEUED, None), id="enqueued"),
        pytest.param(_workflow("DELAYED"), JobStatus(JobState.QUEUED, None), id="delayed"),
        pytest.param(_workflow("PENDING"), JobStatus(JobState.RUNNING, None), id="pending"),
        pytest.param(
            _workflow("ENQUEUED", app_version=OLDER),
            JobStatus(JobState.NOT_RESUMABLE, None),
            id="enqueued by another version",
        ),
        pytest.param(
            _workflow("PENDING", app_version=OLDER),
            JobStatus(JobState.NOT_RESUMABLE, None),
            id="pending under another version",
        ),
        pytest.param(
            _workflow("SUCCESS", output={"outcome": "succeeded", "error": None}),
            JobStatus(JobState.SUCCEEDED, None),
            id="succeeded",
        ),
        pytest.param(
            _workflow(
                "SUCCESS",
                output={
                    "outcome": "failed",
                    "error": {"type": "no-commits", "detail": "the repository has no commits"},
                },
            ),
            JobStatus(JobState.FAILED, _NO_COMMITS),
            id="failed in a step",
        ),
        pytest.param(
            _workflow("SUCCESS", output={"outcome": "cancelled", "error": None}),
            JobStatus(JobState.CANCELLED, None),
            id="cancelled in a step",
        ),
        pytest.param(
            _workflow("SUCCESS", app_version=OLDER, output={"outcome": "succeeded", "error": None}),
            JobStatus(JobState.SUCCEEDED, None),
            id="finished under another version",
        ),
        pytest.param(
            _workflow("ERROR", error=KeyError("token=hunter2")),
            JobStatus(JobState.FAILED, RunError("internal-error", "KeyError")),
            id="the workflow raised",
        ),
        pytest.param(
            _workflow("ERROR"),
            JobStatus(JobState.FAILED, RunError("internal-error", "ERROR")),
            id="the workflow failed without an error",
        ),
        pytest.param(
            _workflow("MAX_RECOVERY_ATTEMPTS_EXCEEDED"),
            JobStatus(
                JobState.FAILED, RunError("internal-error", "MAX_RECOVERY_ATTEMPTS_EXCEEDED")
            ),
            id="recovered too often",
        ),
        pytest.param(_workflow("CANCELLED"), JobStatus(JobState.CANCELLED, None), id="cancelled"),
    ],
)
def test_job_status_maps_every_dbos_status(
    workflow: WorkflowStatus | None, expected: JobStatus
) -> None:
    assert job_status(workflow, application_version=OURS) == expected
