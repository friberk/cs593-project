"""`SubprocessIndexWorker`: how the engine starts, follows, stops and cleans up after the worker.

The engine's side is held with stand-in interpreters (`mage_infra.testing.index_worker`): scripts
that are no worker, and the real worker with a stand-in adapter, so none of these tests needs
graphify. The real pipeline runs in `test_graphify_worker_pipeline.py`.

Waits are on events, never sleeps: a stand-in announces that it is ready with a protocol line, and
the one deadline test fires the engine's own timer by hand (`deadlines`). Only a process that
another parent reaps is polled for, with a deadline.
"""

import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mage_core.index.model import IndexFailure, IndexPhase
from mage_core.index.worker import Indexed, IndexRequest, IndexWorker
from mage_core.testing.index.graph import write_small_repository
from mage_core.testing.index.worker import IndexWorkerContract, a_request, an_indexed, names_in
from mage_infra.fs.lock import repo_lock
from mage_infra.index.protocol import outcome_line
from mage_infra.index.subprocess import SubprocessIndexWorker
from mage_infra.testing.index_worker import script_python

DEADLINE_S = 120.0
"""How long a whole run may take here before the test is held to hang."""
GONE_S = 10.0
LIMIT_S = 987.0
"""The limit of a worker whose timer a test fires by hand."""

type Outcome = Indexed | IndexFailure


def ignore(phase: IndexPhase) -> None:
    pass


async def run(
    worker: SubprocessIndexWorker,
    request: IndexRequest,
    on_phase: Callable[[IndexPhase], None] = ignore,
) -> Outcome:
    async with asyncio.timeout(DEADLINE_S):
        return await worker.run(request, on_phase=on_phase)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "main.py").write_text("print('hi')\n", encoding="utf-8")
    return folder


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    return tmp_path / "out"


@pytest.fixture
def previous_index(out_dir: Path) -> Path:
    """`out_dir` holding what an earlier attempt left."""
    out_dir.mkdir()
    (out_dir / "graph.json").write_text('{"previous": true}', encoding="utf-8")
    (out_dir / "report.md").write_text("previous report", encoding="utf-8")
    return out_dir


@pytest.fixture
def request_for(repository: Path, out_dir: Path) -> IndexRequest:
    return a_request(repository, out_dir)


@pytest.fixture
def survivors() -> Iterator[list[Path]]:
    """Records (JSON files of pids) of stand-ins that are killed at teardown if they still run, so
    a failing test leaves nothing behind."""
    records: list[Path] = []
    yield records
    for record in records:
        if record.exists():
            for pid in json.loads(record.read_text("utf-8")).values():
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)


@pytest.fixture
def deadlines(monkeypatch: pytest.MonkeyPatch) -> list[asyncio.Timeout]:
    """The engine's timer for a worker whose limit is `LIMIT_S`, made with no deadline: a test
    sets it (`reschedule`) once the worker is ready, so the timeout lands when the test says."""
    started: list[asyncio.Timeout] = []
    real = asyncio.timeout

    def timeout(delay: float | None) -> asyncio.Timeout:
        if delay != LIMIT_S:
            return real(delay)
        deadline = real(None)
        started.append(deadline)
        return deadline

    monkeypatch.setattr(asyncio, "timeout", timeout)
    return started


def logged(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.name == "mage_infra.index.subprocess"]


def same_folder(one: str | Path, other: str | Path) -> bool:
    return os.path.samefile(one, other)


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def gone(pid: int) -> None:
    async with asyncio.timeout(GONE_S):
        # an orphan is reaped by init, so nothing here can wait for its exit: poll, with a deadline
        while is_alive(pid):  # noqa: ASYNC110 - no event exists for another parent's child
            await asyncio.sleep(0.02)


# -- how a worker ends ----------------------------------------------------------------------------


async def test_a_worker_that_dies_is_reported_and_leaves_no_graph(
    request_for: IndexRequest, out_dir: Path
) -> None:
    worker = SubprocessIndexWorker(python="/usr/bin/false")

    outcome = await run(worker, request_for)

    assert outcome == IndexFailure("worker-failed", "the index worker stopped with exit status 1")
    assert not (out_dir / "graph.json").exists()


async def test_a_worker_stopped_by_a_signal_is_worker_failed(
    tmp_path: Path, request_for: IndexRequest
) -> None:
    python = script_python(tmp_path, "terminated", "os.kill(os.getpid(), signal.SIGTERM)")

    outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert outcome == IndexFailure("worker-failed", "the index worker was stopped by signal 15")


async def test_a_run_past_its_limit_is_killed_and_reported(
    tmp_path: Path, request_for: IndexRequest, out_dir: Path
) -> None:
    # a stand-in that never ends, so the limit is passed whatever the machine's speed
    python = script_python(tmp_path, "blocked", "signal.pause()")

    outcome = await run(SubprocessIndexWorker(python=python, timeout_s=0.01), request_for)

    assert outcome == IndexFailure("timed-out", "the index did not finish within 0.01 s")
    assert not (out_dir / "graph.json").exists()


async def test_a_worker_that_ends_without_an_outcome_wrote_no_usable_result(
    tmp_path: Path, request_for: IndexRequest
) -> None:
    python = script_python(tmp_path, "silent", "pass")

    outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert outcome == IndexFailure("worker-failed", "the index worker wrote no usable result")


async def test_a_line_that_is_no_message_stops_the_worker_at_once(
    tmp_path: Path, request_for: IndexRequest, survivors: list[Path]
) -> None:
    record = tmp_path / "pids.json"
    survivors.append(record)
    python = script_python(
        tmp_path,
        "garbled",
        f"pathlib.Path({str(record)!r}).write_text(json.dumps({{'leader': os.getpid()}}))\n"
        "print('stray text on the protocol channel', flush=True)\n"
        "signal.pause()",
    )

    outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert outcome == IndexFailure("worker-failed", "the index worker wrote no usable result")
    await gone(json.loads(record.read_text("utf-8"))["leader"])


async def test_an_outcome_followed_by_a_failing_exit_is_a_failure(
    tmp_path: Path, request_for: IndexRequest
) -> None:
    line = outcome_line(an_indexed())
    python = script_python(
        tmp_path, "fails-late", f"sys.stdout.write({line!r}); sys.stdout.flush(); sys.exit(3)"
    )

    outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert outcome == IndexFailure("worker-failed", "the index worker stopped with exit status 3")


async def test_an_outcome_line_longer_than_a_stream_buffer_is_read(
    tmp_path: Path, request_for: IndexRequest
) -> None:
    many = replace(an_indexed(), kept=tuple(f"src/package/module_{n}.py" for n in range(30_000)))
    python = script_python(
        tmp_path,
        "long",
        f"sys.stdout.write({outcome_line(many)!r}); sys.stdout.flush()",
    )

    outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert outcome == many


async def test_phases_reach_the_callback_in_order_and_the_outcome_follows(
    tmp_path: Path, request_for: IndexRequest
) -> None:
    lines = "".join(
        json.dumps({"type": "phase", "phase": phase}) + "\n" for phase in ("walk", "extract")
    )
    python = script_python(
        tmp_path,
        "phases",
        f"sys.stdout.write({lines + outcome_line(an_indexed('v7'))!r}); sys.stdout.flush()",
    )
    seen: list[IndexPhase] = []

    outcome = await run(SubprocessIndexWorker(python=python), request_for, seen.append)

    assert seen == ["walk", "extract"]
    assert outcome == an_indexed("v7")


# -- how it is started ----------------------------------------------------------------------------


async def test_the_worker_starts_with_the_fixed_environment_in_its_own_session(
    tmp_path: Path,
    request_for: IndexRequest,
    out_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setenv("MAGE_ENGINE_TOKEN", "t")
    record = tmp_path / "started.json"
    python = script_python(
        tmp_path,
        "recording",
        f"pathlib.Path({str(record)!r}).write_text(json.dumps({{'argv': sys.argv[1:], "
        "'env': dict(os.environ), 'cwd': os.getcwd(), 'pid': os.getpid(), 'sid': os.getsid(0), "
        "'request': json.loads(REQUEST.read_text())}))",
    )

    await run(SubprocessIndexWorker(python=python), request_for)

    started: dict[str, Any] = json.loads(record.read_text("utf-8"))
    assert started["argv"] == [
        "-I",
        "-B",
        "-m",
        "mage_infra.index.worker",
        str(out_dir / "request.json"),
    ]
    assert started["sid"] == started["pid"]
    assert same_folder(started["cwd"], out_dir)
    assert started["env"]["GRAPHIFY_OUT"] == str(out_dir)
    assert started["env"]["GRAPHIFY_BACKEND"] == "none"
    assert "OPENAI_API_KEY" not in started["env"]
    assert "MAGE_ENGINE_TOKEN" not in started["env"]
    assert not any(name.startswith("PYTHON") for name in started["env"])
    assert started["request"] == {
        "attempt_id": "att_1",
        "repository_id": "r1",
        "folder": request_for.folder,
        "out_dir": str(out_dir),
    }


async def test_relative_folders_are_made_absolute_before_the_worker_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the worker runs in the output folder, so a relative folder would mean another one there
    (tmp_path / "repo").mkdir()
    monkeypatch.chdir(tmp_path)
    record = tmp_path / "request.seen.json"
    python = script_python(
        tmp_path,
        "recording",
        f"pathlib.Path({str(record)!r}).write_text(REQUEST.read_text())",
    )

    await run(SubprocessIndexWorker(python=python), IndexRequest("att_1", "r1", "repo", "out"))

    seen = json.loads(record.read_text("utf-8"))
    assert seen["folder"] == str(tmp_path / "repo")
    assert seen["out_dir"] == str(tmp_path / "out")


# -- cleaning up ----------------------------------------------------------------------------------

_HALF_WRITTEN = """
(REQUEST.parent / ".writing-graph.json").write_text("half of a graph")
(REQUEST.parent / ".writing-report.md").write_text("half of a report")
"""


async def test_a_failed_attempt_leaves_the_previous_index_and_no_temporary_file(
    tmp_path: Path, request_for: IndexRequest, previous_index: Path
) -> None:
    python = script_python(
        tmp_path, "dies", _HALF_WRITTEN + "sys.stderr.write('boom')\nsys.exit(5)"
    )

    outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert isinstance(outcome, IndexFailure)
    assert names_in(previous_index) == {"graph.json", "report.md"}
    assert (previous_index / "graph.json").read_text("utf-8") == '{"previous": true}'
    assert (previous_index / "report.md").read_text("utf-8") == "previous report"


async def test_temporary_files_an_earlier_engine_left_are_gone_before_the_worker_starts(
    tmp_path: Path, request_for: IndexRequest, previous_index: Path
) -> None:
    (previous_index / ".writing-graph.json").write_text("left by a killed engine", encoding="utf-8")
    listing = tmp_path / "listing.json"
    python = script_python(
        tmp_path,
        "listing",
        f"pathlib.Path({str(listing)!r}).write_text(json.dumps(sorted(os.listdir('.'))))",
    )

    await run(SubprocessIndexWorker(python=python), request_for)

    seen = json.loads(listing.read_text("utf-8"))
    assert not [name for name in seen if name.startswith(".writing-")]
    assert "graph.json" in seen
    assert (previous_index / "graph.json").read_text("utf-8") == '{"previous": true}'


async def test_the_request_and_the_log_are_removed_after_a_run(
    tmp_path: Path, request_for: IndexRequest, out_dir: Path
) -> None:
    python = script_python(tmp_path, "chatty", "sys.stderr.write('some progress\\n')")

    await run(SubprocessIndexWorker(python=python), request_for)

    assert names_in(out_dir) == set()


async def test_the_workers_stderr_is_logged_but_never_put_in_the_failure(
    tmp_path: Path, request_for: IndexRequest, caplog: pytest.LogCaptureFixture
) -> None:
    python = script_python(
        tmp_path, "chatty", "sys.stderr.write('a secret path /home/u/repo\\n'); sys.exit(1)"
    )

    with caplog.at_level(logging.DEBUG, logger="mage_infra.index.subprocess"):
        outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert isinstance(outcome, IndexFailure)
    assert "secret" not in outcome.detail
    [record] = logged(caplog)
    assert record.levelno == logging.WARNING
    assert "a secret path /home/u/repo" in record.getMessage()
    assert "att_1" in record.getMessage()


async def test_the_workers_stderr_of_a_run_that_ended_well_is_logged_quietly(
    tmp_path: Path, request_for: IndexRequest, caplog: pytest.LogCaptureFixture
) -> None:
    python = script_python(
        tmp_path,
        "chatty-and-well",
        "sys.stderr.write('progress\\n')\n"
        f"sys.stdout.write({outcome_line(an_indexed())!r}); sys.stdout.flush()",
    )

    with caplog.at_level(logging.DEBUG, logger="mage_infra.index.subprocess"):
        outcome = await run(SubprocessIndexWorker(python=python), request_for)

    assert isinstance(outcome, Indexed)
    [record] = logged(caplog)
    assert record.levelno == logging.DEBUG
    assert "progress" in record.getMessage()


# -- stopping it ----------------------------------------------------------------------------------

_BUSY = (
    """
import subprocess
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"])
pathlib.Path({record!r}).write_text(json.dumps({{"leader": os.getpid(), "child": child.pid}}))
"""
    + _HALF_WRITTEN
    + """
sys.stdout.write(json.dumps({{"type": "phase", "phase": "walk"}}) + "\\n")
sys.stdout.flush()
signal.pause()
"""
)


def a_busy_worker(folder: Path, survivors: list[Path]) -> tuple[str, Path]:
    """A stand-in that starts a child of its own, leaves half-written files, announces a phase
    and then blocks for good; and where it records the pids of itself and its child."""
    record = folder / "pids.json"
    survivors.append(record)
    return script_python(folder, "busy", _BUSY.format(record=str(record))), record


async def test_cancelling_kills_the_whole_group_and_leaves_no_temporary_file(
    tmp_path: Path, request_for: IndexRequest, out_dir: Path, survivors: list[Path]
) -> None:
    python, record = a_busy_worker(tmp_path, survivors)
    busy = asyncio.Event()
    run_task = asyncio.create_task(
        SubprocessIndexWorker(python=python).run(request_for, on_phase=lambda phase: busy.set())
    )
    async with asyncio.timeout(DEADLINE_S):
        await busy.wait()
    pids = json.loads(record.read_text("utf-8"))
    assert is_alive(pids["leader"])
    assert is_alive(pids["child"])

    run_task.cancel()
    async with asyncio.timeout(GONE_S):
        with pytest.raises(asyncio.CancelledError):
            await run_task

    await gone(pids["leader"])
    await gone(pids["child"])
    assert names_in(out_dir) == set()


async def test_a_run_past_its_limit_kills_the_whole_group_and_leaves_no_temporary_file(
    tmp_path: Path,
    request_for: IndexRequest,
    out_dir: Path,
    survivors: list[Path],
    deadlines: list[asyncio.Timeout],
) -> None:
    python, record = a_busy_worker(tmp_path, survivors)
    busy = asyncio.Event()
    run_task = asyncio.create_task(
        SubprocessIndexWorker(python=python, timeout_s=LIMIT_S).run(
            request_for, on_phase=lambda phase: busy.set()
        )
    )
    async with asyncio.timeout(DEADLINE_S):
        await busy.wait()
    pids = json.loads(record.read_text("utf-8"))
    assert is_alive(pids["leader"])
    assert is_alive(pids["child"])

    deadlines[0].reschedule(asyncio.get_running_loop().time())  # the limit is passed, now
    async with asyncio.timeout(GONE_S):
        outcome = await run_task

    assert outcome == IndexFailure("timed-out", "the index did not finish within 987 s")
    await gone(pids["leader"])
    await gone(pids["child"])
    assert names_in(out_dir) == set()


async def test_a_callback_that_raises_stops_the_worker(
    tmp_path: Path, request_for: IndexRequest, survivors: list[Path]
) -> None:
    python, record = a_busy_worker(tmp_path, survivors)

    def refuse(phase: IndexPhase) -> None:
        raise RuntimeError("the callback failed")

    with pytest.raises(RuntimeError, match="the callback failed"):
        await run(SubprocessIndexWorker(python=python), request_for, refuse)

    await gone(json.loads(record.read_text("utf-8"))["leader"])


class TestSubprocessIndexWorkerContract(IndexWorkerContract):
    """The real worker with the real pipeline: graphify's walk, extraction and writer."""

    @pytest.fixture
    def worker(self) -> IndexWorker:
        return SubprocessIndexWorker()

    @pytest.fixture
    def repository_folder(self, tmp_path: Path) -> Path:
        return write_small_repository(tmp_path / "graphify-repo")

    @pytest.fixture
    def out_dir(self, tmp_path: Path) -> Path:
        return tmp_path / "graphify-out-dir"


def test_the_default_limit_is_ten_minutes_and_the_default_python_is_this_one() -> None:
    worker = SubprocessIndexWorker()

    assert worker.timeout_s == 600.0
    assert worker.python == sys.executable


async def test_locked_repo_returns_worker_failed_without_touching_index(
    repository: Path, previous_index: Path
) -> None:
    before_graph = (previous_index / "graph.json").read_text("utf-8")
    before_report = (previous_index / "report.md").read_text("utf-8")
    worker = SubprocessIndexWorker(python="/usr/bin/false")

    with repo_lock(repository, blocking=True):
        outcome = await run(worker, a_request(repository, previous_index))

    assert outcome == IndexFailure("worker-failed", "index folder in use by another engine")
    assert names_in(previous_index) == {"graph.json", "report.md"}
    assert (previous_index / "graph.json").read_text("utf-8") == before_graph
    assert (previous_index / "report.md").read_text("utf-8") == before_report


async def test_after_repo_lock_is_released_the_worker_runs_normally(
    repository: Path, out_dir: Path
) -> None:
    with repo_lock(repository, blocking=True):
        locked = await run(
            SubprocessIndexWorker(python="/usr/bin/false"), a_request(repository, out_dir)
        )
    assert locked == IndexFailure("worker-failed", "index folder in use by another engine")

    outcome = await run(SubprocessIndexWorker(), a_request(repository, out_dir))
    assert isinstance(outcome, Indexed)


async def test_a_missing_python_propagates_file_not_found_and_tidies_attempt_files(
    repository: Path, previous_index: Path
) -> None:
    before_graph = (previous_index / "graph.json").read_text("utf-8")
    before_report = (previous_index / "report.md").read_text("utf-8")
    worker = SubprocessIndexWorker(python="/nonexistent/python")

    with pytest.raises(FileNotFoundError):
        await run(worker, a_request(repository, previous_index))

    assert names_in(previous_index) == {"graph.json", "report.md"}
    assert (previous_index / "graph.json").read_text("utf-8") == before_graph
    assert (previous_index / "report.md").read_text("utf-8") == before_report
    with repo_lock(repository, blocking=False):
        pass
