"""`run_engine` in this process, for the failure paths a subprocess cannot reach.

Each test fakes one collaborator (the app, the checkpoint, stdout, the checkout), binds a real
socket and uses a real temp data folder. `run_engine` owns process state (signal handlers, the
root logger, and DBOS, which the real lifespan launches), so the fixture puts that state back
afterwards.
"""

import logging
import os
import signal
import sqlite3
import threading
import time
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from mage_engine.runtime import engine as engine_module
from mage_engine.runtime.discovery import Discovery
from mage_engine.runtime.engine import ExitCode, run_engine
from mage_engine.runtime.lock import EngineLock
from mage_engine.settings import EngineSettings
from mage_infra.testing.jobs import tear_down_dbos
from pydantic import SecretStr

TOKEN = "in-process-token-0123456789-abcdefghijklmn"


@pytest.fixture(autouse=True)
def _restore_process_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in [name for name in os.environ if name.startswith("MAGE_")]:
        monkeypatch.delenv(name)
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    root = logging.getLogger()
    root_handlers, root_level = root.handlers[:], root.level
    yield
    tear_down_dbos()  # a lifespan that never shut down would leave DBOS to the next test
    for sig, handler in handlers.items():
        signal.signal(sig, handler)
    for handler in root.handlers:
        handler.close()
    root.handlers[:] = root_handlers
    root.setLevel(root_level)


@pytest.fixture
def settings(tmp_path: Path) -> EngineSettings:
    return EngineSettings(data_dir=tmp_path / "data", engine_token=SecretStr(TOKEN))


def _stop_this_engine(_discovery: Discovery) -> None:
    os.kill(os.getpid(), signal.SIGTERM)


def _log(settings: EngineSettings) -> str:
    assert settings.data_dir is not None
    return (settings.data_dir / "logs" / "engine.log").read_text()


def _assert_cleaned_up(settings: EngineSettings) -> None:
    assert settings.data_dir is not None
    assert not (settings.data_dir / "engine.json").exists()
    with EngineLock(settings.data_dir / "engine.lock"):  # released
        pass


def test_a_server_that_fails_to_start_exits_1(
    settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    @asynccontextmanager
    async def failing_lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        raise RuntimeError("the database engine could not be created")
        yield

    def failing_app(*_args: object) -> FastAPI:
        return FastAPI(lifespan=failing_lifespan)

    monkeypatch.setattr(engine_module, "build_engine_app", failing_app)

    assert run_engine(settings) == ExitCode.STARTUP_FAILED

    _assert_cleaned_up(settings)


def test_a_failing_checkpoint_still_stops_cleanly(
    settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_checkpoint(_path: Path) -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(engine_module, "checkpoint", failing_checkpoint)

    assert run_engine(settings, on_ready=_stop_this_engine) == ExitCode.OK

    _assert_cleaned_up(settings)
    assert "WAL checkpoint failed" in _log(settings)
    assert "disk I/O error" in _log(settings)


def test_a_failing_listening_message_still_cleans_up(
    settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_print(*_args: object, **_kwargs: object) -> None:
        raise BrokenPipeError("stdout closed")

    monkeypatch.setattr(engine_module, "print", broken_print, raising=False)

    with pytest.raises(BrokenPipeError):
        run_engine(settings)

    _assert_cleaned_up(settings)


def test_a_slow_on_ready_never_holds_up_the_stop(settings: EngineSettings) -> None:
    release = threading.Event()

    def slow_on_ready(discovery: Discovery) -> None:
        _stop_this_engine(discovery)
        release.wait(10.0)

    started = time.monotonic()
    try:
        assert run_engine(settings, on_ready=slow_on_ready) == ExitCode.OK
        assert time.monotonic() - started < 5.0
    finally:
        release.set()


def test_reload_outside_a_checkout_exits_1_before_touching_the_folder(
    settings: EngineSettings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(engine_module, "repo_root", lambda: None)  # an installed package

    assert run_engine(settings, reload=True) == ExitCode.STARTUP_FAILED

    assert "not running from a source checkout" in capsys.readouterr().err
    assert settings.data_dir is not None
    assert not settings.data_dir.exists()


def test_run_engine_refuses_reload_with_parent_watchdog(settings: EngineSettings) -> None:
    with pytest.raises(ValueError, match="cannot be combined"):
        run_engine(settings, reload=True, parent_watchdog=True)

    assert settings.data_dir is not None
    assert not settings.data_dir.exists()
