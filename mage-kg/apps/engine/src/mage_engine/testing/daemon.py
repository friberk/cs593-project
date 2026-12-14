"""A real engine process for the integration tests: `python -m mage_engine <args>` in a temp
data folder, with a fixed token. The `start_engine` fixture (`apps/engine/tests/integration`)
wraps `EngineLauncher`.
"""

import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, Self

from mage_engine.runtime.discovery import Discovery, engine_is_alive, read_discovery

TOKEN = "integration-token-0123456789-abcdefghijklmnop"
DEADLINE_S = 30.0
POLL_S = 0.05

_RECORD = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} ([A-Z]+) ")
"""The start of a record in the engine's log (`mage_engine.runtime.logs`): its time and level."""
_PROBLEMS = frozenset({"WARNING", "ERROR", "CRITICAL"})


def log_problems(log: str) -> str:
    """The records of an engine's log at WARNING or above, in order, each with the lines that
    follow it up to the next record (a traceback): what a failed test shows, so that the log
    outlives the test's temp folder."""
    kept: list[str] = []
    keeping = False
    for line in log.splitlines(keepends=True):
        if record := _RECORD.match(line):
            keeping = record.group(1) in _PROBLEMS
        if keeping:
            kept.append(line)
    return "".join(kept)


def engine_env(**extra: str) -> dict[str, str]:
    """The test's environment without any ambient MAGE_*, plus the fixed token and `extra`."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("MAGE_")}
    env["MAGE_ENGINE_TOKEN"] = TOKEN
    env.update(extra)
    return env


def wait_for[T](condition: Callable[[], T | None], what: str, deadline_s: float = DEADLINE_S) -> T:
    """Poll `condition` until it returns something other than None or False, with a deadline."""
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        result = condition()
        if result is not None and result is not False:
            return result
        time.sleep(POLL_S)
    raise AssertionError(f"timed out after {deadline_s}s waiting for {what}")


@dataclass
class Engine:
    process: subprocess.Popen[bytes]
    data_dir: Path
    stdout_path: Path
    stderr_path: Path

    @property
    def stdout(self) -> str:
        return self.stdout_path.read_text(encoding="utf-8", errors="replace")

    @property
    def stderr(self) -> str:
        return self.stderr_path.read_text(encoding="utf-8", errors="replace")

    @property
    def log(self) -> str:
        """The data folder's log, which every engine on that folder appends to."""
        log_file = self.data_dir / "logs" / "engine.log"
        return log_file.read_text(encoding="utf-8") if log_file.exists() else ""

    @property
    def discovery_file(self) -> Path:
        return self.data_dir / "engine.json"

    def wait_ready(self) -> Discovery:
        """The discovery, once this process wrote it and the engine answers its health check."""

        def ready() -> Discovery | None:
            if self.process.poll() is not None:
                raise AssertionError(
                    f"engine exited {self.process.returncode} before it was ready\n"
                    f"stdout:\n{self.stdout}\nstderr:\n{self.stderr}"
                )
            discovery = read_discovery(self.discovery_file)
            if discovery is None or discovery.pid != self.process.pid:
                return None
            return discovery if engine_is_alive(discovery) else None

        return wait_for(ready, "the engine to be ready")

    def wait_exit(self) -> int:
        try:
            return self.process.wait(timeout=DEADLINE_S)
        except subprocess.TimeoutExpired as exc:
            raise AssertionError(
                f"engine still running after {DEADLINE_S}s\nstdout:\n{self.stdout}"
            ) from exc

    def stop(self, sig: signal.Signals = signal.SIGTERM) -> int:
        self.process.send_signal(sig)
        return self.wait_exit()


type StartEngine = Callable[..., Engine]


class EngineLauncher:
    """Starts engines in `folder`; on exit, kills every one still running."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._started: list[Engine] = []
        self._files: list[IO[bytes]] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        for engine in self._started:
            if engine.process.poll() is None:
                engine.process.kill()
            engine.process.wait()
            if engine.process.stdin is not None:
                engine.process.stdin.close()
        for file in self._files:
            file.close()

    def start(
        self,
        *args: str,
        data_dir: Path | None = None,
        env: dict[str, str] | None = None,
        stdin: int = subprocess.DEVNULL,
        pass_data_dir: bool = True,
        launcher: Sequence[str] = ("-m", "mage_engine"),
    ) -> Engine:
        """Run `python <launcher> <args> --data-dir <data_dir>`. `data_dir` defaults to
        `<folder>/data`, so engines started without one share it.

        `pass_data_dir=False`: the engine resolves its folder; `data_dir` is the expected one.
        """
        data_dir = data_dir if data_dir is not None else self._folder / "data"
        folder_args = ("--data-dir", str(data_dir)) if pass_data_dir else ()
        index = len(self._started)
        stdout_path = self._folder / f"engine-{index}.stdout"
        stderr_path = self._folder / f"engine-{index}.stderr"
        stdout, stderr = stdout_path.open("wb"), stderr_path.open("wb")
        self._files.extend([stdout, stderr])
        command = args or ("daemon",)
        process = subprocess.Popen(
            [sys.executable, *launcher, *command, *folder_args],
            env=env if env is not None else engine_env(),
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            cwd=self._folder,
        )
        engine = Engine(process, data_dir, stdout_path, stderr_path)
        self._started.append(engine)
        return engine
