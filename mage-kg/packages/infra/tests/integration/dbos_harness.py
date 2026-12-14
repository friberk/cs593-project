"""An engine-like process that runs `derive` jobs on `DbosJobRunner`, for the tests that kill it.

    python dbos_harness.py <command> <folder> <application_version>

Every command starts a runner on `<folder>/dbos.sqlite3` (DBOS resumes what it can), does one
thing, writes what it saw to `<folder>/result.json` and stops the runner:
- `start`: queues run `run_1` of repository `repo_a`, whose `structure` step hangs until the
  process is killed;
- `run`: queues `run_1` and waits for it to finish;
- `resume`: waits for `run_1` to finish;
- `watch`: reads `run_1`'s job state, watches it for a quiet period, and reads it again;
- `cancel`: does what the start-up reconciler does with a job that will not resume (records the
  run interrupted and cancels its job), then runs `run_2` of the same repository;
- `upgrade`: runs the engine's start-up sequence (`reconcile_runs` over the record of runs, then
  `cancel_not_resumable`), then queues `run_2` of the same repository and waits, within a
  deadline, for it to finish;
- `flow-start`: queues `run_1` as a `derive` flow job: its root runs the task `prepare`, then the
  children `done` and `held`, whose task hangs in this command until the process is killed;
  once `done` has finished and `held` is inside its task, it marks `flow ready`;
- `flow-stop`: does what `flow-start` does, but then stops the runner gracefully, with DBOS's
  `wait_first_async` (which the root is in) raising under the stop, as teardown can make it;
- `flow-resume`: waits for `run_1` to finish, and reads its children's states.

The steps append a line to `<folder>/marks.log` as they run, and the record of runs is the core
fake store kept in `<folder>/runs.pickle`, so both outlive a killed process.
"""

import asyncio
import json
import os
import pickle
import sys
from pathlib import Path

from dbos import DBOS
from mage_core.index.indexers import Indexers, IndexPorts
from mage_core.jobs import Flow, FlowContext, JobDefinition, JobRunner, JobState, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import DECLARED_STEPS, Run, RunError
from mage_core.testing.browse import FakeDirectoryBrowser
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.drafts import FakeDesignDraftStore
from mage_core.testing.drift import FakeDriftCheck
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.folders import FakeRepositoryFolders
from mage_core.testing.ids import FakeIds
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.index.graph import FakeGraphStore
from mage_core.testing.index.indexers import RecordingIndexAnnouncer
from mage_core.testing.index.store import FakeIndexStore
from mage_core.testing.index.worker import FakeIndexWorker
from mage_core.testing.modelstore import FakeModelStore
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.runs import FakeRunStore
from mage_core.testing.specs import FakeSpecChecker
from mage_core.testing.sysml import FakeSysmlTool
from mage_core.testing.viewstate import FakeCodeMapViewStore
from mage_core.testing.watching import FakeFolderWatcher
from mage_core.usecases import AppPorts, reconcile_runs
from mage_infra.testing.jobs import T0, derive_job, make_dbos_runner, queue_run

RUN_ID = "run_1"
_WAIT_S = 30.0
_QUIET_S = 1.0
"""Fifty queue polls: long enough for DBOS to have resumed a job it was going to resume."""
_UPGRADE_WAIT_S = 10.0
"""How long `upgrade` gives `run_2`: ample for a job that can start, and a bound for one that
cannot."""
_POLL_S = 0.02


class _PickledRunStore(FakeRunStore):
    """The fake store, written to a file after every change."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path
        if path.exists():
            self._runs.update(pickle.loads(path.read_bytes()))

    async def add(self, run: Run) -> None:
        await super().add(run)
        _write_durably(self._path, pickle.dumps(self._runs))

    async def save(self, run: Run) -> None:
        await super().save(run)
        _write_durably(self._path, pickle.dumps(self._runs))


def _write_durably(path: Path, content: bytes) -> None:
    partial = path.with_name(f"{path.name}.partial")
    with partial.open("wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    partial.replace(path)


class _Marks:
    def __init__(self, path: Path) -> None:
        self._path = path

    def add(self, mark: str) -> None:
        with self._path.open("a") as file:
            file.write(f"{mark}\n")
            file.flush()
            os.fsync(file.fileno())

    def read(self) -> list[str]:
        return self._path.read_text().splitlines() if self._path.exists() else []


async def _main(command: str, folder: Path, application_version: str) -> None:
    marks = _Marks(folder / "marks.log")

    async def system_step(context: StepContext, value: JsonValue) -> JsonValue:
        marks.add(f"system {context.run_id}")
        return value

    async def structure_step(context: StepContext, value: JsonValue) -> JsonValue:
        marks.add(f"structure started {context.run_id}")
        if command == "start":
            await asyncio.Event().wait()  # until the test kills this process
        marks.add(f"structure finished {context.run_id}")
        return value

    async def root(context: FlowContext, argument: JsonValue) -> JsonValue:
        async def prepare() -> JsonValue:
            marks.add(f"prepare {context.run_id}")
            return None

        first, *rest = DECLARED_STEPS["derive"]
        await context.step_started(first)
        await context.task("prepare", prepare)
        results = await context.children("part", [("done", "done"), ("held", "held")])
        await context.step_finished(first)
        for step in rest:
            await context.step_started(step)
            await context.step_finished(step)
        return results

    async def part(context: FlowContext, argument: JsonValue) -> JsonValue:
        async def work() -> JsonValue:
            marks.add(f"{argument} started")
            if argument == "held" and command in ("flow-start", "flow-stop"):
                await asyncio.Event().wait()  # until the process is killed, or exits
            marks.add(f"{argument} finished")
            return argument

        return await context.task("work", work)

    runs = _PickledRunStore(folder / "runs.pickle")
    feed = FakeEventFeed()
    events = FakeRunEventLog(feed)
    clock = FakeClock(T0)
    recorder = RunRecorder(runs, events, clock)
    runner = make_dbos_runner(
        folder / "dbos.sqlite3", recorder, application_version=application_version
    )
    if command.startswith("flow-"):
        # one job per kind: the flow commands define `derive` as a root flow, the others as steps
        await runner.define_flow(Flow("root", root))
        await runner.define_flow(Flow("part", part))
        await runner.define(JobDefinition("derive", root="root"))
    else:
        await runner.define(derive_job(system_step, structure_step))
    await runner.start()
    result: dict[str, JsonValue] = {}
    try:
        match command:
            case "start":
                await queue_run(recorder, runner, RUN_ID)
                await asyncio.Event().wait()
            case "run":
                await queue_run(recorder, runner, RUN_ID)
                result["job"] = (await runner.wait(RUN_ID, timeout_s=_WAIT_S)).state
            case "resume":
                result["job"] = (await runner.wait(RUN_ID, timeout_s=_WAIT_S)).state
                result["run"] = await _run_status(runs, RUN_ID)
            case "watch":
                result["job"] = (await runner.status(RUN_ID)).state
                await asyncio.sleep(_QUIET_S)
                result["job_later"] = (await runner.status(RUN_ID)).state
            case "cancel":
                await recorder.interrupted(RUN_ID, RunError("interrupted", "the engine stopped"))
                await runner.cancel(RUN_ID)
                result["job"] = (await runner.status(RUN_ID)).state
                await queue_run(recorder, runner, "run_2")
                result["next_job"] = (await runner.wait("run_2", timeout_s=_WAIT_S)).state
            case "upgrade":
                repositories = FakeRepositoryStore()
                indexes = FakeIndexStore()
                graphs = FakeGraphStore()
                indexers = Indexers(
                    IndexPorts(
                        repositories=repositories,
                        indexes=indexes,
                        graphs=graphs,
                        worker=FakeIndexWorker(),
                        watcher=FakeFolderWatcher(),
                        announcer=RecordingIndexAnnouncer(),
                        clock=clock,
                        ids=FakeIds(),
                        index_dir=lambda repository: folder / repository.id,
                    )
                )
                models = FakeModelStore(folder / "models", clock=clock)
                ports = AppPorts(
                    repositories=repositories,
                    runs=runs,
                    events=events,
                    feed=feed,
                    jobs=runner,
                    browser=FakeDirectoryBrowser(start="/", places=(), tree={}),
                    recorder=recorder,
                    clock=clock,
                    ids=FakeIds(),
                    models=models,
                    drafts=FakeDesignDraftStore(folder / "drafts", clock=clock, models=models),
                    sysml=FakeSysmlTool(),
                    derive_waiting={},
                    indexers=indexers,
                    indexes=indexes,
                    graphs=graphs,
                    files=FakeFileReader(FakeDisk(clock)),
                    folders=FakeRepositoryFolders(),
                    code_map_views=FakeCodeMapViewStore(repositories),
                    runfiles=FakeRunFiles(folder / "runfiles", digests={}),
                    specs=FakeSpecChecker(),
                    drift_check=FakeDriftCheck(),
                )
                await reconcile_runs(ports)
                result["cancelled"] = await runner.cancel_not_resumable()
                result["job"] = (await runner.status(RUN_ID)).state
                await queue_run(recorder, runner, "run_2")
                result["next_job"] = await _state_within(runner, "run_2", _UPGRADE_WAIT_S)
            case "flow-start":
                await queue_run(recorder, runner, RUN_ID)
                await _until_held(runner, marks)
                marks.add("flow ready")
                await asyncio.Event().wait()
            case "flow-stop":
                stopped = asyncio.Event()

                async def wait_first(handles: object, *, polling_interval_sec: float) -> object:
                    await stopped.wait()
                    raise RuntimeError("cannot schedule new futures after shutdown")

                DBOS.wait_first_async = staticmethod(wait_first)  # pyright: ignore[reportAttributeAccessIssue]
                await queue_run(recorder, runner, RUN_ID)
                await _until_held(runner, marks)
                stopping = asyncio.create_task(runner.stop())
                await asyncio.sleep(0)  # one turn of the loop: the stop has begun
                stopped.set()
                await stopping
            case "flow-resume":
                result["job"] = (await runner.wait(RUN_ID, timeout_s=_WAIT_S)).state
                result["run"] = await _run_status(runs, RUN_ID)
                result["children"] = dict(await runner.child_states(RUN_ID))
            case _:
                raise SystemExit(f"unknown command {command!r}")
    finally:
        await runner.stop()
    (folder / "result.json").write_text(json.dumps(result))


async def _until_held(runner: JobRunner, marks: _Marks) -> None:
    """Until `run_1`'s child `done` has finished (DBOS has kept it) and `held` is in its task."""
    async with asyncio.timeout(_WAIT_S):
        # The children's states live in DBOS's system database, so they are polled, not awaited.
        while not await _held(runner, marks):  # noqa: ASYNC110
            await asyncio.sleep(_POLL_S)


async def _held(runner: JobRunner, marks: _Marks) -> bool:
    held = {"done": JobState.SUCCEEDED, "held": JobState.RUNNING}
    return dict(await runner.child_states(RUN_ID)) == held and "held started" in marks.read()


async def _state_within(runner: JobRunner, run_id: str, timeout_s: float) -> JobState:
    """The job's state once it finishes, or after `timeout_s` if it has not."""
    try:
        return (await runner.wait(run_id, timeout_s=timeout_s)).state
    except TimeoutError:
        return (await runner.status(run_id)).state


async def _run_status(runs: FakeRunStore, run_id: str) -> str | None:
    run = await runs.get(run_id)
    return None if run is None else run.status


if __name__ == "__main__":
    asyncio.run(_main(sys.argv[1], Path(sys.argv[2]), sys.argv[3]))
