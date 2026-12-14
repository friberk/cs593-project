"""Fixtures for the engine's integration tests."""

import sys
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest
from mage_engine.testing.client import LiveEngine
from mage_engine.testing.daemon import EngineLauncher, StartEngine, engine_env
from mage_infra.testing.agent_script import Script
from mage_infra.testing.derive_folder import FOLDER_VARIABLE, write_folder
from mage_infra.testing.jobs import DBOS_POLLING_S

_DERIVE_HARNESS = Path(__file__).with_name("derive_harness.py")

type DerivingEngine = Callable[..., LiveEngine]


def deriving_engine(
    launcher: EngineLauncher,
    script: Script,
    folder: Path,
    hold_at: Mapping[str, object] | None = None,
    *,
    flags: Sequence[str] = (),
    review: str | None = "all",
) -> LiveEngine:
    """A real `mage daemon` (`derive_harness.py`) whose coding agent is the scripted ACP agent
    playing `script` (placed for the repository it derives) with its own `flags`, written into
    `folder` with the engine's own hold (`hold_at`), where the harness also keeps its logs. Not
    started yet: `await engine.start()`. No model provider's key is in its environment."""
    write_folder(folder, script, hold_at, flags)
    variables: dict[str, str] = {"MAGE_JOBS_POLLING_INTERVAL_S": str(DBOS_POLLING_S)}
    if review is not None:
        variables["MAGE_REVIEW"] = review
    env = engine_env(**variables)
    env[FOLDER_VARIABLE] = str(folder)
    env.pop("OPENAI_API_KEY", None)
    return LiveEngine(launcher, env=env, launcher=(str(_DERIVE_HARNESS),))


@pytest.fixture(scope="session")
def deriving() -> DerivingEngine:
    """`deriving_engine`, for the tests that derive models with the scripted agent."""
    return deriving_engine


@pytest.fixture
def start_engine(tmp_path: Path) -> Iterator[StartEngine]:
    """Start `python -m mage_engine <args>` on `tmp_path/data` (by default); every engine still
    running at teardown is killed."""
    with EngineLauncher(tmp_path) as launcher:
        yield launcher.start


_HELD_WORKER = Path(__file__).with_name("held_worker.py")


def install_held_worker(folder: Path) -> str:
    """Writes an interpreter into `folder` that runs `held_worker.py` with the real one, so each
    index attempt waits for its `hold.fifo` to be opened before the real worker starts; returns
    its path, for `SubprocessIndexWorker(python=…)`."""
    folder.mkdir(parents=True, exist_ok=True)
    shim = folder / "python"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{_HELD_WORKER}" "$@"\n')
    shim.chmod(0o755)
    return str(shim)


@pytest.fixture
def held_python(tmp_path: Path) -> str:
    """An index worker interpreter that holds every attempt until the test releases it."""
    return install_held_worker(tmp_path / "held-worker")


_DAEMON_HELD_WORKER = Path(__file__).with_name("daemon_held_worker.py")


@pytest.fixture
def held_daemon(held_python: str) -> dict[str, object]:
    """`LiveEngine.start` arguments for the real daemon whose index attempts are each held
    (`held_worker.py`) until the test opens the attempt's `hold.fifo` (in the index folder)."""
    return {
        "env": engine_env(
            MAGE_JOBS_POLLING_INTERVAL_S=str(DBOS_POLLING_S), HELD_WORKER_PYTHON=held_python
        ),
        "launcher": (str(_DAEMON_HELD_WORKER),),
    }


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[LiveEngine]:
    """A real `mage daemon` on `tmp_path/data`, started and answering, with its client. It is
    stopped at teardown, and killed if it will not stop, also when the test fails."""
    with EngineLauncher(tmp_path) as launcher:
        live = LiveEngine(
            launcher, env=engine_env(MAGE_JOBS_POLLING_INTERVAL_S=str(DBOS_POLLING_S))
        )
        await live.start()
        try:
            yield live
        finally:
            await live.stop()
