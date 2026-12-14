"""Jobs survive a killed engine: DBOS resumes them on the same version, and leaves the work of
another version for the start-up reconciler (Review Focus 5).

Each test runs `dbos_harness.py` in a subprocess, SIGKILLs it while `run_1` is inside its
`structure` step, then runs a second harness on the same folder.
"""

import os

from mage_infra.testing.jobs import DbosHarness

_VERSION = "0.1.0+wf1"
_NEXT_VERSION = "0.1.0+wf2"


def test_killed_mid_step_resumes_from_the_last_completed_step(dbos_harness: DbosHarness) -> None:
    dbos_harness.kill_mid_structure(_VERSION)

    result = dbos_harness.run("resume", _VERSION)

    assert result == {"job": "succeeded", "run": "succeeded"}
    assert dbos_harness.marks() == [
        "system run_1",  # once in total: its step had finished before the kill
        "structure started run_1",
        "structure started run_1",  # the step cut off by the kill runs again from its start
        "structure finished run_1",
    ]


def test_resumes_whatever_executor_id_the_environment_names(dbos_harness: DbosHarness) -> None:
    # DBOS recovers only the workflows of its executor ID, which `DBOS__VMID` would otherwise set.
    dbos_harness.kill_mid_structure(_VERSION)

    result = dbos_harness.run("resume", _VERSION, env={**os.environ, "DBOS__VMID": "other-vmid"})

    assert result == {"job": "succeeded", "run": "succeeded"}


def test_a_new_application_version_does_not_resume_old_workflows(
    dbos_harness: DbosHarness,
) -> None:
    dbos_harness.kill_mid_structure(_VERSION)

    result = dbos_harness.run("watch", _NEXT_VERSION)

    assert result == {"job": "not_resumable", "job_later": "not_resumable"}
    assert dbos_harness.marks() == ["system run_1", "structure started run_1"]


def test_cancelling_a_job_of_another_version_frees_its_repository(
    dbos_harness: DbosHarness,
) -> None:
    # The old job holds its repository's partition: DBOS starts no other job of `repo_a` while
    # it is PENDING, whatever its version.
    dbos_harness.kill_mid_structure(_VERSION)

    result = dbos_harness.run("cancel", _NEXT_VERSION)

    assert result == {"job": "cancelled", "next_job": "succeeded"}
    assert dbos_harness.marks()[2:] == [
        "system run_2",
        "structure started run_2",
        "structure finished run_2",
    ]


def test_an_upgrade_frees_the_repository_of_a_job_whose_run_it_deleted(
    dbos_harness: DbosHarness,
) -> None:
    # Phase 3.5's first start migrates the record of runs (0004 deletes `sync` runs, active ones
    # included) before it reconciles, so the reconciler never sees the old job's run.
    dbos_harness.kill_mid_structure(_VERSION)
    (dbos_harness.folder / "runs.pickle").unlink()

    result = dbos_harness.run("upgrade", _NEXT_VERSION)

    assert result == {"cancelled": 1, "job": "cancelled", "next_job": "succeeded"}
    assert dbos_harness.marks()[2:] == [
        "system run_2",
        "structure started run_2",
        "structure finished run_2",
    ]
