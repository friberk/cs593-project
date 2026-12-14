"""Test support for `DbosJobRunner`: runners with test polling, a `derive` job to run on them, and
a driver for the harness process the tests kill."""

import json
import signal
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from dbos import DBOS
from mage_core.jobs import JobDefinition, Step, StepBody, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import Run

from mage_infra.jobs import dbos_runner
from mage_infra.jobs.dbos_runner import DbosJobRunner

DBOS_POLLING_S = 0.02
"""Queue and notification polling in tests (production polls every 0.5 s)."""

DBOS_APPLICATION_VERSION = "0.1.0+wf1"

T0 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)

type StartDbosRunner = Callable[[Path, JobDefinition], Awaitable[DbosJobRunner]]
"""Makes a runner on a system database, defines a job on it and starts it."""


async def pass_through(context: StepContext, value: JsonValue) -> JsonValue:
    return value


def derive_job(
    system_step: StepBody = pass_through, structure_step: StepBody = pass_through
) -> JobDefinition:
    """A `derive` job: its steps are the ones `derive` runs declare; those after the second
    pass."""
    return JobDefinition(
        "derive",
        (
            Step("system", system_step),
            Step("structure", structure_step),
            Step("behavior", pass_through),
            Step("verification", pass_through),
            Step("requirements", pass_through),
            Step("specification", pass_through),
            Step("verdicts", pass_through),
            Step("views", pass_through),
        ),
    )


def make_dbos_runner(
    system_database: Path,
    recorder: RunRecorder,
    *,
    application_version: str = DBOS_APPLICATION_VERSION,
) -> DbosJobRunner:
    return DbosJobRunner(
        system_database=system_database,
        application_version=application_version,
        recorder=recorder,
        polling_interval_s=DBOS_POLLING_S,
    )


async def queue_run(
    recorder: RunRecorder,
    runner: DbosJobRunner,
    run_id: str,
    *,
    partition_key: str = "repo_a",
) -> None:
    """Records `run_id` queued for repository `partition_key` and submits its job, as the use
    cases do."""
    await recorder.queued(Run.new(run_id, partition_key, "derive", T0, trigger="manual"))
    await runner.submit(run_id, "derive", partition_key=partition_key, argument=None)


def tear_down_dbos() -> None:
    """Destroys the DBOS a test left launched, if any, and forgets its runner, so the next test
    can start one. Call it outside any running event loop (a fixture's teardown)."""
    DBOS.destroy(workflow_completion_timeout_sec=0)
    dbos_runner._running = None  # pyright: ignore[reportPrivateUsage] -- test support for the runner


class HarnessFailed(AssertionError):
    """The harness process did not do what the test needed; the message holds its log."""


class DbosHarness:
    """Runs the harness script (`packages/infra/tests/integration/dbos_harness.py`, an engine-like
    process on `DbosJobRunner`) in subprocesses on one folder, whose `dbos.sqlite3` they share."""

    DEADLINE_S = 60.0
    _POLL_S = 0.02

    def __init__(self, script: Path, folder: Path) -> None:
        self.script = script
        self.folder = folder

    def marks(self) -> list[str]:
        """What the harness's steps have marked so far, in order."""
        path = self.folder / "marks.log"
        return path.read_text().splitlines() if path.exists() else []

    def kill_mid_structure(self, version: str) -> None:
        """Runs `start` on `version` until `run_1` is inside its `structure` step, then SIGKILLs it:
        its job is left unfinished, mid-step."""
        self.kill_when("start", version, "structure started run_1")

    def kill_when(self, command: str, version: str, mark: str) -> None:
        """Runs `command` on `version` until its steps have marked `mark`, then SIGKILLs it."""
        with (self.folder / "harness.log").open("ab") as log:
            process = subprocess.Popen(
                self._command(command, version), cwd=self.folder, stdout=log, stderr=log
            )
        try:
            deadline = time.monotonic() + self.DEADLINE_S
            while mark not in self.marks():
                if process.poll() is not None:
                    raise HarnessFailed(
                        f"the harness exited with {process.returncode}:\n{self._log()}"
                    )
                if time.monotonic() > deadline:
                    raise HarnessFailed(f"`{command}` never marked {mark!r}:\n{self._log()}")
                time.sleep(self._POLL_S)
        finally:
            process.send_signal(signal.SIGKILL)
            process.wait()

    def run(
        self, command: str, version: str, *, env: Mapping[str, str] | None = None
    ) -> dict[str, JsonValue]:
        """Runs `command` on `version` to its end and returns what it saw."""
        with (self.folder / "harness.log").open("ab") as log:
            completed = subprocess.run(
                self._command(command, version),
                cwd=self.folder,
                env=env,
                stdout=log,
                stderr=log,
                timeout=self.DEADLINE_S,
                check=False,
            )
        if completed.returncode != 0:
            raise HarnessFailed(f"`{command}` exited with {completed.returncode}:\n{self._log()}")
        return json.loads((self.folder / "result.json").read_text())

    def _command(self, command: str, version: str) -> list[str]:
        return [sys.executable, str(self.script), command, str(self.folder), version]

    def _log(self) -> str:
        return (self.folder / "harness.log").read_text()
