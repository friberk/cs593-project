"""The index worker's own process: its protocol channel, its write guard, its watchdog, and what it
answers for what the adapter reports.

The real worker runs under stand-in adapters (`adapter_python`), so none of this needs graphify:
each stand-in defines `build_index` as the test needs it. `test_graphify_worker_pipeline.py` runs
the real pipeline through the same worker.
"""

import asyncio
import contextlib
import json
import logging
import os
import signal
from collections.abc import AsyncGenerator, Callable
from pathlib import Path

import pytest
from mage_core.index.model import (
    IndexCounts,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
    VersionLabel,
)
from mage_core.index.worker import FOLDER_MISSING, Indexed, IndexRequest
from mage_core.testing.index.worker import a_request
from mage_infra.index.protocol import PhaseMessage, decode_line, write_request
from mage_infra.index.subprocess import SubprocessIndexWorker, worker_environment
from mage_infra.testing.index_worker import adapter_python, fingerprint

DEADLINE_S = 120.0
"""How long a whole run may take here before the test is held to hang."""
EXIT_S = 30.0
"""How long a worker whose stdin has ended may take to exit."""

type Outcome = Indexed | IndexFailure

# What an adapter hands back: the attributes of graphify_adapter.IndexReport the worker reads.
_REPORT = """
from types import SimpleNamespace

REPORT = SimpleNamespace(
    version_label="0123abcd0123abcd",
    graphify_version="9.9.9",
    walk=SimpleNamespace(
        kept=("README.md", "a/b.py"),
        code=("a/b.py",),
        unclassified=("notes.xyz",),
        sensitive=(".env",),
        ignored=("dist/",),
        pruned_dirs=("node_modules/",),
        walk_errors=("locked/",),
    ),
    nodes=11,
    relations=12,
    relations_dropped=13,
    rationale_stripped=14,
    failed_sources=15,
    skipped_sources=16,
)
"""

REPORTED = Indexed(
    version_label=VersionLabel("0123abcd0123abcd"),
    graphify_version="9.9.9",
    counts=IndexCounts(
        files=2,
        code_files=1,
        nodes=11,
        relations=12,
        relations_dropped=13,
        rationale_stripped=14,
        failed_sources=15,
        skipped_sources=16,
    ),
    diagnostics=IndexDiagnostics(
        unclassified=("notes.xyz",),
        sensitive=(".env",),
        ignored=("dist/",),
        pruned_dirs=("node_modules/",),
        walk_errors=("locked/",),
    ),
    kept=("README.md", "a/b.py"),
)


def adapter(body: str) -> str:
    """The code of a stand-in adapter whose `build_index(root, out_dir, *, on_phase)` runs `body`
    (indented by four spaces) and returns `REPORT`."""
    return f"{_REPORT}\ndef build_index(root, out_dir, *, on_phase):\n{body}\n    return REPORT\n"


async def run(
    python: str,
    request: IndexRequest,
    on_phase: Callable[[IndexPhase], None] = lambda phase: None,
) -> Outcome:
    async with asyncio.timeout(DEADLINE_S):
        return await SubprocessIndexWorker(python=python).run(request, on_phase=on_phase)


def a_request_file(out_dir: Path, request: IndexRequest) -> Path:
    """The request file the engine would have written, for a test that starts the worker itself."""
    out_dir.mkdir()
    file = out_dir / "request.json"
    write_request(file, request)
    return file


def logged(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name == "mage_infra.index.subprocess"
    )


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
def request_for(repository: Path, out_dir: Path) -> IndexRequest:
    return a_request(repository, out_dir)


# -- what it answers ------------------------------------------------------------------------------


async def test_the_phases_the_adapter_reports_reach_the_engine_in_order(
    tmp_path: Path, request_for: IndexRequest
) -> None:
    python = adapter_python(
        tmp_path,
        "phases",
        adapter(
            "    for phase in ('walk', 'extract', 'build', 'analyse', 'write'):\n"
            "        on_phase(phase)"
        ),
    )
    seen: list[IndexPhase] = []

    outcome = await run(python, request_for, seen.append)

    assert seen == ["walk", "extract", "build", "analyse", "write"]
    assert outcome == REPORTED


async def test_the_adapter_is_given_the_folder_and_the_output_folder(
    tmp_path: Path, request_for: IndexRequest, out_dir: Path
) -> None:
    python = adapter_python(
        tmp_path,
        "arguments",
        adapter(
            "    import json, pathlib\n"
            "    pathlib.Path(out_dir, 'seen.json').write_text(json.dumps(\n"
            "        [str(root), str(out_dir), type(root).__name__, type(out_dir).__name__]))"
        ),
    )

    await run(python, request_for)

    assert (out_dir / "seen.json").read_text("utf-8") == (
        f'["{request_for.folder}", "{request_for.out_dir}", "PosixPath", "PosixPath"]'
    )


async def test_a_folder_that_is_missing_is_reported_and_the_adapter_never_runs(
    tmp_path: Path, repository: Path, out_dir: Path
) -> None:
    python = adapter_python(
        tmp_path,
        "marks",
        adapter("    import pathlib\n    pathlib.Path(out_dir, 'called').write_text('yes')"),
    )

    outcome = await run(python, a_request(repository / "gone", out_dir))

    assert outcome == FOLDER_MISSING
    assert not await asyncio.to_thread(out_dir.exists)


async def test_an_adapter_that_raises_fails_the_attempt_and_its_traceback_is_logged(
    tmp_path: Path, request_for: IndexRequest, caplog: pytest.LogCaptureFixture
) -> None:
    python = adapter_python(tmp_path, "raises", adapter("    raise RuntimeError('graphify broke')"))

    with caplog.at_level(logging.DEBUG, logger="mage_infra.index.subprocess"):
        outcome = await run(python, request_for)

    assert outcome == IndexFailure("worker-failed", "the index worker stopped with exit status 1")
    assert "RuntimeError: graphify broke" in logged(caplog)


# -- the protocol channel -------------------------------------------------------------------------

_STRAYS = (
    "stray: print",
    "stray: stdout.write",
    "stray: stderr.write",
    "stray: fd 1",
    "stray: fd 2",
    "stray: child process",
    "stray: pool child",
)

_STRAY_OUTPUT = """
    import os, subprocess, sys
    from concurrent.futures import ProcessPoolExecutor
    on_phase('walk')
    print('stray: print')
    sys.stdout.write('stray: stdout.write\\n')
    sys.stdout.flush()
    sys.stderr.write('stray: stderr.write\\n')
    sys.stderr.flush()
    os.write(1, b'stray: fd 1\\n')
    os.write(2, b'stray: fd 2\\n')
    subprocess.run([sys.executable, '-c', "print('stray: child process')"], check=True)
    with ProcessPoolExecutor(1) as pool:
        pool.submit(print, 'stray: pool child').result()
    on_phase('write')
"""


async def test_nothing_a_process_prints_can_corrupt_the_protocol(
    tmp_path: Path, request_for: IndexRequest, caplog: pytest.LogCaptureFixture
) -> None:
    # graphify's own worker processes print to the real descriptors 1 and 2, and so do the
    # program's children: only the log may receive that, never the engine's channel
    python = adapter_python(tmp_path, "strays", adapter(_STRAY_OUTPUT))
    seen: list[IndexPhase] = []

    with caplog.at_level(logging.DEBUG, logger="mage_infra.index.subprocess"):
        outcome = await run(python, request_for, seen.append)

    assert outcome == REPORTED
    assert seen == ["walk", "write"]
    log = logged(caplog)
    assert [stray for stray in _STRAYS if stray not in log] == []


# -- the watchdog ---------------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def started(
    python: str, request: IndexRequest, out_dir: Path
) -> AsyncGenerator[asyncio.subprocess.Process]:
    """The worker started the way the engine starts it, killed with its group on the way out."""
    request_file = a_request_file(out_dir, request)
    process = await asyncio.create_subprocess_exec(
        python,
        "-I",
        "-B",
        "-m",
        "mage_infra.index.worker",
        str(request_file),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=out_dir,
        env=worker_environment(out_dir, os.environ),
        start_new_session=True,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_the_worker_exits_when_its_stdin_ends(
    tmp_path: Path, request_for: IndexRequest, out_dir: Path
) -> None:
    python = adapter_python(
        tmp_path,
        "blocks",
        adapter("    import threading\n    on_phase('walk')\n    threading.Event().wait()"),
    )
    async with started(python, request_for, out_dir) as process:
        assert process.stdin is not None
        assert process.stdout is not None
        async with asyncio.timeout(DEADLINE_S):
            first = await process.stdout.readline()
        assert decode_line(first) == PhaseMessage("walk")  # it is in the adapter, and waiting

        process.stdin.close()  # the engine is gone

        async with asyncio.timeout(EXIT_S):
            assert await process.wait() == 70


async def test_the_pool_processes_the_worker_started_end_with_it(
    tmp_path: Path, request_for: IndexRequest, out_dir: Path
) -> None:
    # graphify's extraction runs in a pool of processes, which wait for their next job for good
    # when their parent is gone: the watchdog has to take them along
    record = tmp_path / "pool.json"
    python = adapter_python(
        tmp_path,
        "pool",
        adapter(
            "    import json, os, pathlib, threading\n"
            "    from concurrent.futures import ProcessPoolExecutor\n"
            "    pool = ProcessPoolExecutor(1)\n"
            f"    pid = pool.submit(os.getpid).result()\n"
            f"    pathlib.Path({str(record)!r}).write_text(json.dumps(pid))\n"
            "    on_phase('walk')\n"
            "    threading.Event().wait()"
        ),
    )
    pool_process = 0
    try:
        async with started(python, request_for, out_dir) as process:
            assert process.stdin is not None
            assert process.stdout is not None
            async with asyncio.timeout(DEADLINE_S):
                await process.stdout.readline()  # the pool's process has answered
            pool_process = json.loads(record.read_text("utf-8"))
            assert is_alive(pool_process)

            process.stdin.close()  # the engine is gone

            async with asyncio.timeout(EXIT_S):
                await process.wait()
            async with asyncio.timeout(EXIT_S):
                # an orphan is reaped by init, so nothing here can wait for its exit: poll
                while is_alive(pool_process):  # noqa: ASYNC110 - no event exists for it
                    await asyncio.sleep(0.02)
    finally:
        if pool_process and is_alive(pool_process):
            os.kill(pool_process, signal.SIGKILL)


# -- the write guard ------------------------------------------------------------------------------


def _non_mage_fingerprint(repository: Path) -> dict[str, tuple[str, int, int, str]]:
    return {
        path: meta
        for path, meta in fingerprint(repository).items()
        if path != ".mage" and not path.startswith(".mage/")
    }


async def test_a_write_into_the_repository_fails_the_attempt_and_changes_nothing(
    tmp_path: Path, request_for: IndexRequest, repository: Path, caplog: pytest.LogCaptureFixture
) -> None:
    before = _non_mage_fingerprint(repository)
    python = adapter_python(
        tmp_path,
        "intruder",
        adapter("    import pathlib\n    pathlib.Path(root, 'graphify-out.txt').write_text('x')"),
    )

    with caplog.at_level(logging.DEBUG, logger="mage_infra.index.subprocess"):
        outcome = await run(python, request_for)

    assert isinstance(outcome, IndexFailure)
    assert outcome.type == "worker-failed"
    assert _non_mage_fingerprint(repository) == before
    assert "refused" in logged(caplog)


async def test_an_output_folder_inside_the_repository_is_written_and_its_neighbours_are_not(
    tmp_path: Path, repository: Path
) -> None:
    out_dir = repository / ".mage" / "index"
    python = adapter_python(
        tmp_path,
        "inside",
        adapter(
            "    import pathlib\n"
            "    pathlib.Path(out_dir, 'graph.json').write_text('{}')\n"
            "    try:\n"
            "        pathlib.Path(out_dir.parent, 'neighbour.txt').write_text('x')\n"
            "    except BaseException as error:\n"
            "        pathlib.Path(out_dir, 'neighbour.says').write_text(type(error).__name__)"
        ),
    )

    outcome = await run(python, a_request(repository, out_dir))

    assert outcome == REPORTED
    assert (out_dir / "graph.json").is_file()
    assert (out_dir / "neighbour.says").read_text("utf-8") == "WriteRefused"
    assert not (out_dir.parent / "neighbour.txt").exists()
