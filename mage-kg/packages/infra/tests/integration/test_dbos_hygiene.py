"""DBOS stays inside the engine's lifecycle, security and logging (Review Focus 8)."""

import asyncio
import gc
import importlib.metadata
import json
import logging
import sqlite3
import sqlite3.dbapi2 as dbapi2
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from dbos._dbos import _get_dbos_instance  # pyright: ignore[reportPrivateUsage] -- the test reads the engine DBOS made
from dbos._sys_db import SystemDatabase
from mage_core.jobs import JobState, JobStatus, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import RunStatus
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.runs import FakeRunStore
from mage_infra.testing.jobs import (
    DBOS_APPLICATION_VERSION,
    T0,
    StartDbosRunner,
    derive_job,
    make_dbos_runner,
    queue_run,
)

_WAIT_S = 10.0
_POLL_TAKES_S = 0.2
"""How long the polling thread of a test works after DBOS shut down, inside the stop's wait."""
_HARNESS = Path(__file__).with_name("dbos_harness.py")

_AUDITED_RUN = """
import ipaddress, json, runpy, sys
from pathlib import Path

harness, folder, version = sys.argv[1:4]
seen = {"bind": [], "connect": [], "lookup": []}


def loopback(host):
    host = host.decode() if isinstance(host, bytes) else host
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def audit(event, args):
    # Refused before the call, so a regression never sends a packet.
    if event == "socket.bind":
        seen["bind"].append(repr(args[1]))
    elif event == "socket.connect" and isinstance(args[1], tuple) and not loopback(args[1][0]):
        seen["connect"].append(repr(args[1]))
        raise PermissionError("no connection beyond loopback")
    elif event == "socket.getaddrinfo" and args[0] is not None and not loopback(args[0]):
        seen["lookup"].append(repr(args[0]))
        raise PermissionError("no lookup beyond loopback")


sys.addaudithook(audit)  # before DBOS is imported
sys.argv = [harness, "run", folder, version]
try:
    runpy.run_path(harness, run_name="__main__")
finally:
    Path(folder, "sockets.json").write_text(json.dumps(seen))
"""
"""Runs `dbos_harness.py run` under an audit hook that records every socket bound, and every
connection or name lookup beyond loopback."""


@pytest.fixture(scope="module")
def sockets(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[str]]:
    """What a process that runs a job end to end on DBOS did with sockets."""
    folder = tmp_path_factory.mktemp("audited")
    completed = subprocess.run(
        [sys.executable, "-c", _AUDITED_RUN, str(_HARNESS), str(folder), DBOS_APPLICATION_VERSION],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads((folder / "result.json").read_text()) == {"job": "succeeded"}
    return json.loads((folder / "sockets.json").read_text())


def test_admin_server_is_off(sockets: dict[str, list[str]]) -> None:
    # DBOS 3.3.0 has no admin server: nothing in the process binds a socket, so nothing listens.
    assert sockets["bind"] == []


def test_makes_no_connections_beyond_loopback(sockets: dict[str, list[str]]) -> None:
    assert (sockets["connect"], sockets["lookup"]) == ([], [])


@pytest.mark.parametrize(
    "distribution",
    [
        "dbos-enterprise",  # Conductor, the remote control plane
        # dbos's `otel` extra (opentelemetry-api alone comes with fastapi and exports nothing):
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-http",
        "opentelemetry-instrumentation-logging",
    ],
)
def test_dbos_enterprise_and_the_otel_extras_are_not_installed(distribution: str) -> None:
    with pytest.raises(importlib.metadata.PackageNotFoundError):
        importlib.metadata.distribution(distribution)


async def test_the_event_loop_runs_blocking_calls_after_stop(
    tmp_path: Path, dbos_recorder: RunRecorder
) -> None:
    # Every async DBOS call makes DBOS's executor the loop's default, and destroying DBOS shuts
    # that executor down; the engine's shutdown carries on on the same loop.
    runner = make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder)
    await runner.define(derive_job())
    await runner.start()
    await queue_run(dbos_recorder, runner, "run_1")
    await runner.wait("run_1", timeout_s=_WAIT_S)

    await runner.stop()

    ran_on = await asyncio.to_thread(lambda: threading.current_thread().name)
    assert ran_on.startswith("mage-loop")  # a thread the engine named, for its logs and dumps


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(_WAIT_S):
        while not condition():  # noqa: ASYNC110 -- a thread's state has no event to await
            await asyncio.sleep(0.01)


def _stopping() -> bool:
    return any(thread.name.startswith("mage-dbos-stop") for thread in threading.enumerate())


async def test_a_cancelled_stop_does_not_block_the_event_loop(
    tmp_path: Path, dbos_recorder: RunRecorder
) -> None:
    runner = make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder)
    await runner.define(derive_job())
    await runner.start()
    stopping = asyncio.create_task(runner.stop())
    await _until(_stopping)  # DBOS's destroy has begun its wait, which lasts at least 1 s

    loop = asyncio.get_running_loop()
    cancelled_at = loop.time()
    stopping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopping

    assert loop.time() - cancelled_at < 0.5
    assert not runner.running
    await _until(lambda: not _stopping())  # DBOS is gone before the next test starts one


async def test_stop_lets_a_running_step_finish(
    tmp_path: Path, dbos_recorder: RunRecorder, dbos_runs: FakeRunStore
) -> None:
    entered = asyncio.Event()
    proceed = asyncio.Event()

    async def system_step(context: StepContext, value: JsonValue) -> JsonValue:
        entered.set()
        await proceed.wait()
        return value

    runner = make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder)
    await runner.define(derive_job(system_step))
    await runner.start()
    await queue_run(dbos_recorder, runner, "run_1")
    await asyncio.wait_for(entered.wait(), _WAIT_S)

    stopping = asyncio.create_task(runner.stop())
    proceed.set()  # the step can only finish while `stop` is waiting for it
    await stopping

    run = await dbos_runs.get("run_1")
    assert run is not None
    assert run.status is RunStatus.SUCCEEDED


def _journal_mode(database: Path) -> str:
    with closing(sqlite3.connect(database)) as connection:
        (mode,) = connection.execute("PRAGMA journal_mode").fetchone()
    return mode


async def test_the_system_database_runs_in_wal_mode(
    tmp_path: Path, start_dbos_runner: StartDbosRunner
) -> None:
    database = tmp_path / "dbos.sqlite3"
    await start_dbos_runner(database, derive_job())

    assert _journal_mode(database) == "wal"


async def test_stop_folds_the_wal_back_into_the_system_database(
    tmp_path: Path, dbos_recorder: RunRecorder
) -> None:
    database = tmp_path / "dbos.sqlite3"
    runner = make_dbos_runner(database, dbos_recorder)
    await runner.define(derive_job())
    await runner.start()
    await queue_run(dbos_recorder, runner, "run_1")
    await runner.wait("run_1", timeout_s=_WAIT_S)

    # SQLite folds the WAL back by itself only when the last connection closes.
    with closing(sqlite3.connect(database)) as other:
        other.execute("SELECT count(*) FROM sqlite_master").fetchone()
        await runner.stop()

        assert database.with_name("dbos.sqlite3-wal").stat().st_size == 0


async def test_a_second_runner_cannot_start_while_one_runs(
    tmp_path: Path, start_dbos_runner: StartDbosRunner, dbos_recorder: RunRecorder
) -> None:
    # DBOS is one per process: a second `DBOS(config=…)` returns the first, ignoring the config.
    await start_dbos_runner(tmp_path / "first.sqlite3", derive_job())
    second = make_dbos_runner(tmp_path / "second.sqlite3", dbos_recorder)

    with pytest.raises(RuntimeError, match="already running"):
        await second.start()

    assert not (tmp_path / "second.sqlite3").exists()


async def test_stopping_a_runner_that_is_not_running_leaves_dbos_alone(
    tmp_path: Path, start_dbos_runner: StartDbosRunner, dbos_recorder: RunRecorder
) -> None:
    running = await start_dbos_runner(tmp_path / "running.sqlite3", derive_job())
    idle = make_dbos_runner(tmp_path / "idle.sqlite3", dbos_recorder)

    await idle.stop()

    await queue_run(dbos_recorder, running, "run_1")
    assert await running.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert not (tmp_path / "idle.sqlite3").exists()


@pytest.fixture
def engine_handler() -> Iterator[_Recording]:
    """A handler on the root logger, as the engine's `configure_logging` installs."""
    handler = _Recording()
    root = logging.getLogger()
    root.addHandler(handler)
    yield handler
    root.removeHandler(handler)


class _Recording(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


async def test_logging_keeps_the_engines_handlers(
    tmp_path: Path, engine_handler: logging.Handler, dbos_recorder: RunRecorder
) -> None:
    root = logging.getLogger()
    handlers, filters, level = list(root.handlers), list(root.filters), root.level
    runner = make_dbos_runner(tmp_path / "dbos.sqlite3", dbos_recorder)
    await runner.define(derive_job())

    await runner.start()
    await queue_run(dbos_recorder, runner, "run_1")
    await runner.wait("run_1", timeout_s=_WAIT_S)
    after_start = (list(root.handlers), list(root.filters), root.level)
    await runner.stop()

    assert after_start == (handlers, filters, level)
    assert (list(root.handlers), list(root.filters), root.level) == (handlers, filters, level)
    assert engine_handler in root.handlers


async def test_dbos_logs_through_the_engines_handlers(
    tmp_path: Path, start_dbos_runner: StartDbosRunner, engine_handler: _Recording
) -> None:
    # DBOS logs everything through its `dbos` logger; by itself it gives that logger a console
    # handler of its own and stops it propagating, past the engine's handlers and redaction.
    await start_dbos_runner(tmp_path / "dbos.sqlite3", derive_job())

    logging.getLogger("dbos").warning("a warning from DBOS")

    assert [record.getMessage() for record in engine_handler.records] == ["a warning from DBOS"]
    assert not [
        handler
        for handler in logging.getLogger("dbos").handlers
        if isinstance(handler, logging.StreamHandler)
    ]


async def test_system_database_in_a_folder_with_a_space_and_percent(
    tmp_path: Path, start_dbos_runner: StartDbosRunner, dbos_recorder: RunRecorder
) -> None:
    folder = tmp_path / "Application Support" / "MAGE %20 100%"
    folder.mkdir(parents=True)
    runner = await start_dbos_runner(folder / "dbos.sqlite3", derive_job())

    await queue_run(dbos_recorder, runner, "run_1")

    assert await runner.wait("run_1", timeout_s=_WAIT_S) == JobStatus(JobState.SUCCEEDED, None)
    assert "dbos.sqlite3" in {path.name for path in folder.iterdir()}
    assert [path.name for path in (tmp_path / "Application Support").iterdir()] == [folder.name]


def test_start_and_stop_repeatedly_in_one_process(tmp_path: Path) -> None:
    # Each DBOS lifetime sits inside one event loop, as each engine lifespan does.
    database = tmp_path / "dbos.sqlite3"
    threads_before = {thread.name for thread in threading.enumerate()}

    async def lifetime(run_id: str) -> JobStatus:
        recorder = RunRecorder(FakeRunStore(), FakeRunEventLog(FakeEventFeed()), FakeClock(T0))
        runner = make_dbos_runner(database, recorder)
        await runner.define(derive_job())
        await runner.start()
        try:
            await queue_run(recorder, runner, run_id)
            return await runner.wait(run_id, timeout_s=_WAIT_S)
        finally:
            await runner.stop()

    for cycle in range(5):
        assert asyncio.run(lifetime(f"run_{cycle}")) == JobStatus(JobState.SUCCEEDED, None)
        gc.collect()  # a connection a stop left open is finalised here, where pytest reports it
        assert {thread.name for thread in threading.enumerate()} == threads_before


class _Tracked(sqlite3.Connection):
    """A connection that is recorded when it is made, so a test can ask which are still open."""


def _open_connections(connections: list[_Tracked]) -> list[_Tracked]:
    still_open: list[_Tracked] = []
    for connection in connections:
        try:
            connection.total_changes  # noqa: B018 -- raises on a closed connection
        except sqlite3.ProgrammingError:
            continue
        still_open.append(connection)
    return still_open


@pytest.fixture
def tracked_connections(monkeypatch: pytest.MonkeyPatch) -> list[_Tracked]:
    """Every sqlite connection made from now on, whoever makes it (SQLAlchemy's pysqlite dialect
    calls `sqlite3.dbapi2.connect`)."""
    made: list[_Tracked] = []
    connect = sqlite3.connect

    def tracking_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        connection = connect(*args, factory=_Tracked, **kwargs)
        made.append(connection)  # pyright: ignore[reportArgumentType] -- the factory made it
        return connection

    monkeypatch.setattr(sqlite3, "connect", tracking_connect)
    monkeypatch.setattr(dbapi2, "connect", tracking_connect)
    return made


@pytest.mark.parametrize("holds_across_the_stop", [False, True])
async def test_a_dbos_thread_that_outlives_the_stop_leaves_no_connection_open(
    tmp_path: Path,
    start_dbos_runner: StartDbosRunner,
    tracked_connections: list[_Tracked],
    monkeypatch: pytest.MonkeyPatch,
    holds_across_the_stop: bool,
) -> None:
    # DBOS's executor threads outlive `DBOS.destroy`, which disposes the system database's engine
    # while they run. One that opens a connection after that, or that holds one across it and
    # returns it to the pool the dispose discarded, left it open for the garbage collector to
    # finalise, whichever test was running then.
    runner = await start_dbos_runner(tmp_path / "dbos.sqlite3", derive_job())
    dbos = _get_dbos_instance()
    engine = dbos._sys_db.engine  # pyright: ignore[reportPrivateUsage]
    started, may_return, finished = threading.Event(), threading.Event(), threading.Event()
    destroy = SystemDatabase.destroy

    def destroy_then_say_so(database: SystemDatabase) -> None:
        destroy(database)
        may_return.set()

    monkeypatch.setattr(SystemDatabase, "destroy", destroy_then_say_so)

    def poll() -> None:
        if holds_across_the_stop:
            with engine.connect():  # checked out before the stop, returned after it
                started.set()
                assert may_return.wait(_WAIT_S)
        else:
            started.set()
            assert may_return.wait(_WAIT_S)
            with engine.connect():  # made after the engine was disposed
                pass
        finished.set()

    dbos._executor.submit(poll)  # pyright: ignore[reportPrivateUsage]
    assert await asyncio.to_thread(started.wait, _WAIT_S)

    await runner.stop()
    assert await asyncio.to_thread(finished.wait, _WAIT_S)
    gc.collect()  # what a finalised connection would have shown, by now, as a warning

    assert _open_connections(tracked_connections) == []
