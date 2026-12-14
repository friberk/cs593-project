"""`SubprocessIndexWorker`: each index runs in a worker subprocess (an `IndexWorker`)."""

import asyncio
import logging
import os
import sys
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path

from mage_core.index.model import IndexFailure, IndexPhase
from mage_core.index.worker import FOLDER_MISSING, Indexed, IndexRequest

from mage_infra.fs.lock import RepoLockedError, repo_lock
from mage_infra.index import protocol
from mage_infra.process import stop_process_group

WORKER_MODULE = "mage_infra.index.worker"
REQUEST_FILE = "request.json"
STDERR_FILE = "stderr.log"
STAGING_PREFIX = ".writing-"
"""What graphify's adapter puts before the name of each file it writes before renaming it into
place (`mage_indexing.graphify_adapter`); a killed attempt can leave them in `out_dir`."""
OUTCOME_LIMIT = 1 << 27
"""The longest line the engine reads from the worker: the outcome lists every file the walk kept."""
STDERR_TAIL = 64 * 1024

_log = logging.getLogger(__name__)

_INHERITED = ("PATH", "HOME")
_NO_RESULT = "the index worker wrote no usable result"


def worker_environment(out_dir: Path, base: Mapping[str, str]) -> dict[str, str]:
    """The worker's whole environment: `PATH` and `HOME` from `base` (when it has them) and the
    fixed settings. No API key, no engine token, nothing else of `base`.

    `GRAPHIFY_OUT` is absolute: graphify reads a relative one against the folder it indexes."""
    environment = {name: base[name] for name in _INHERITED if name in base}
    environment.update(
        {
            "GRAPHIFY_BACKEND": "none",
            "GRAPHIFY_QUERY_LOG_DISABLE": "1",
            "GRAPHIFY_OUT": str(out_dir.absolute()),
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.fsmonitor",
            "GIT_CONFIG_VALUE_0": "false",
        }
    )
    return environment


@dataclass(frozen=True, kw_only=True)
class SubprocessIndexWorker:
    """An `IndexWorker` that runs each attempt in a fresh `python -I -B` subprocess."""

    python: str = sys.executable
    timeout_s: float = 600.0

    async def run(
        self, request: IndexRequest, *, on_phase: Callable[[IndexPhase], None]
    ) -> Indexed | IndexFailure:
        """Runs the worker over the request and answers with its outcome. The worker's request
        file, its log and any temporary file it left in `out_dir` are gone when this returns (the
        log's tail is logged first), whatever happened; the index files an earlier attempt left
        stay, and a failed attempt never replaces them."""
        request = _absolute(request)
        folder = Path(request.folder)
        if not await asyncio.to_thread(folder.is_dir):
            return FOLDER_MISSING
        out_dir = Path(request.out_dir)
        with ExitStack() as stack:
            try:
                stack.enter_context(repo_lock(folder, blocking=False))
            except FileNotFoundError:
                return FOLDER_MISSING
            except RepoLockedError:
                return IndexFailure("worker-failed", "index folder in use by another engine")
            outcome: Indexed | IndexFailure | None = None
            try:
                await asyncio.to_thread(_prepare, folder, out_dir, request)
                outcome = await self._execute(request, on_phase)
                return outcome
            finally:
                level = logging.WARNING if isinstance(outcome, IndexFailure) else logging.DEBUG
                await asyncio.to_thread(_tidy, out_dir, request.attempt_id, level)

    async def _execute(
        self, request: IndexRequest, on_phase: Callable[[IndexPhase], None]
    ) -> Indexed | IndexFailure:
        out_dir = Path(request.out_dir)
        request_file = out_dir / REQUEST_FILE
        with (out_dir / STDERR_FILE).open("wb") as stderr:
            process = await asyncio.create_subprocess_exec(
                self.python,
                "-I",
                "-B",
                "-m",
                WORKER_MODULE,
                str(request_file),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr,
                cwd=out_dir,
                env=worker_environment(out_dir, os.environ),
                start_new_session=True,
                limit=OUTCOME_LIMIT,
            )
        return await self._outcome(process, on_phase)

    async def _outcome(
        self, process: asyncio.subprocess.Process, on_phase: Callable[[IndexPhase], None]
    ) -> Indexed | IndexFailure:
        try:
            async with asyncio.timeout(self.timeout_s):
                outcome = await _follow(process, on_phase)
                await process.wait()
        except TimeoutError:
            return IndexFailure(
                "timed-out", f"the index did not finish within {self.timeout_s:g} s"
            )
        except _Garbled:
            return IndexFailure("worker-failed", _NO_RESULT)
        finally:
            await stop_process_group(process)
            # Close stdin only now: the worker's watchdog exits when stdin ends.
            if process.stdin is not None:
                process.stdin.close()
        if process.returncode != 0:
            return IndexFailure("worker-failed", _stopped(process.returncode))
        return outcome or IndexFailure("worker-failed", _NO_RESULT)


class _Garbled(Exception):
    """The worker wrote a line that is no message of the protocol."""


async def _follow(
    process: asyncio.subprocess.Process, on_phase: Callable[[IndexPhase], None]
) -> Indexed | IndexFailure | None:
    """Calls `on_phase` for each phase line, and returns the outcome line's outcome; `None` when
    the worker's output ends without one."""
    stdout = process.stdout
    assert stdout is not None
    while line := await stdout.readline():
        try:
            message = protocol.decode_line(line)
        except protocol.ProtocolError as error:
            raise _Garbled from error
        if isinstance(message, protocol.PhaseMessage):
            on_phase(message.phase)
        else:
            return message.outcome
    return None


def _absolute(request: IndexRequest) -> IndexRequest:
    """The request with absolute paths: the worker runs in `out_dir`, so a relative folder would
    mean another folder there."""
    return replace(
        request,
        folder=str(Path(request.folder).absolute()),
        out_dir=str(Path(request.out_dir).absolute()),
    )


def _prepare(folder: Path, out_dir: Path, request: IndexRequest) -> None:
    out_dir.mkdir(parents=not out_dir.is_relative_to(folder), exist_ok=True)
    _remove_staged(out_dir)
    protocol.write_request(out_dir / REQUEST_FILE, request)


def _tidy(out_dir: Path, attempt_id: str, level: int) -> None:
    """Logs the tail of the worker's log, then removes the log, the request and the files the
    attempt staged and never renamed."""
    _log_stderr(out_dir / STDERR_FILE, attempt_id, level)
    (out_dir / STDERR_FILE).unlink(missing_ok=True)
    (out_dir / REQUEST_FILE).unlink(missing_ok=True)
    _remove_staged(out_dir)


def _remove_staged(out_dir: Path) -> None:
    for staged in out_dir.glob(f"{STAGING_PREFIX}*"):
        staged.unlink(missing_ok=True)


def _log_stderr(log: Path, attempt_id: str, level: int) -> None:
    """Logs the last `STDERR_TAIL` bytes of the worker's stderr, if it wrote any: at WARNING when
    the attempt failed, else at DEBUG (graphify reports its progress there on every run)."""
    try:
        with log.open("rb") as stderr:
            size = stderr.seek(0, os.SEEK_END)
            stderr.seek(max(0, size - STDERR_TAIL))
            tail = stderr.read().decode("utf-8", errors="replace").strip()
    except FileNotFoundError:
        return
    if tail:
        _log.log(level, "index worker stderr for attempt %s:\n%s", attempt_id, tail)


def _stopped(returncode: int | None) -> str:
    if returncode is not None and returncode < 0:
        return f"the index worker was stopped by signal {-returncode}"
    return f"the index worker stopped with exit status {returncode}"
