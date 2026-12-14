"""`run_engine`: the engine's whole process lifecycle, in a fixed fail-fast order.

1. Resolve the paths and create the data folder 0700 (an existing profile folder is tightened).
2. Take the folder's lock, or report the running engine and return 3.
3. Get the token and configure logging with it: the redacting filter must know the token
   before any record is written.
4. Migrate the database, or log why not and return 1. Nothing is bound or published yet.
5. Bind 127.0.0.1:<port> ourselves, so the port is known before serving and survives reloads.
6. Build the app (CORS from the profile; the lifespan owns `open_services`: the stores, the
   graph store, the index worker, the watcher, the indexers and the DBOS job runner).
7. Write `engine.json`, print where the engine listens, and call `on_ready` once health answers.
8. Serve until SIGINT, SIGTERM or the parent watchdog's EOF. The access log stays off (ADR 0013).
9. Checkpoint the WAL, remove `engine.json` and release the lock; return 0.
"""

import logging
import os
import secrets
import signal
import socket
import sqlite3
import stat
import sys
import threading
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import IntEnum
from pathlib import Path
from types import FrameType

import uvicorn
from fastapi import FastAPI
from mage_infra.db.migrate import MigrationError, upgrade_database
from mage_infra.db.sqlite import checkpoint
from uvicorn.supervisors import ChangeReload

import mage_engine
from mage_engine.api.factory import build_engine_app
from mage_engine.runtime.discovery import (
    Discovery,
    engine_is_alive,
    read_discovery,
    remove_discovery,
    write_discovery,
)
from mage_engine.runtime.lock import AlreadyRunningError, EngineLock
from mage_engine.runtime.logs import configure_logging
from mage_engine.runtime.paths import EnginePaths, repo_root
from mage_engine.runtime.watchdog import watch_stdin
from mage_engine.settings import EngineSettings

logger = logging.getLogger(__name__)

_HOST = "127.0.0.1"
_BACKLOG = 2048
_READY_POLL_S = 0.05
_RELOAD_FACTORY = "mage_engine.api.factory:create_app_from_env"
_STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
_GRACEFUL_SHUTDOWN_S = 1  # uvicorn's parameter is an `int`
"""Seconds a stop waits for open connections. The event stream never ends on its own, so
without a bound a stop would wait for its client."""


class ExitCode(IntEnum):
    OK = 0
    STARTUP_FAILED = 1
    ALREADY_RUNNING = 3


type OnReady = Callable[[Discovery], object]  # its result is ignored


def run_engine(
    settings: EngineSettings,
    *,
    reload: bool = False,
    parent_watchdog: bool = False,
    on_ready: OnReady | None = None,
    reload_dirs: Sequence[Path] | None = None,
) -> ExitCode:
    """Run the engine until it is stopped. `reload_dirs` overrides what reload mode watches."""
    if reload and parent_watchdog:
        raise ValueError("reload and parent_watchdog cannot be combined")
    root = repo_root()
    watched: Sequence[Path] | None = None  # set only in reload mode
    if reload:
        if reload_dirs is not None:
            watched = reload_dirs
        elif root is not None:
            watched = [root / "apps" / "engine" / "src", *sorted(root.glob("packages/*/src"))]
        else:
            print(
                "MAGE engine cannot reload: it is not running from a source checkout",
                file=sys.stderr,
            )
            return ExitCode.STARTUP_FAILED
    paths = EnginePaths.resolve(settings.profile, root, settings.data_dir)
    _prepare_data_dir(paths.data_dir, explicit=settings.data_dir is not None)
    try:
        # Only taking the lock raises AlreadyRunningError; nothing inside the block can.
        with EngineLock(paths.lock):
            return _run_locked(settings, paths, root, watched, parent_watchdog, on_ready)
    except AlreadyRunningError:
        _report_already_running(paths)
        return ExitCode.ALREADY_RUNNING


def _prepare_data_dir(folder: Path, *, explicit: bool) -> None:
    """Create the folder 0700. A profile folder is ours, so an existing one is tightened too.

    The desktop shell may create the profile folder first, with default permissions. A folder
    the user named (`--data-dir`, `MAGE_DATA_DIR`) is never changed; `_run_locked` warns instead.
    """
    # mkdir applies the mode only to the folder itself: missing parents (such as
    # `~/.mage/dev/` above a checkout-keyed folder) keep default permissions on purpose.
    # They are shared with the desktop shell; only the engine's own folder is tightened.
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not explicit and folder.stat().st_uid == os.getuid():
        folder.chmod(0o700)


def _warn_if_shared(folder: Path) -> None:
    mode = stat.S_IMODE(folder.stat().st_mode)
    if mode & 0o077:
        logger.warning(
            "data folder %s is accessible to other users (mode %o); it holds the engine's "
            "database and, while it runs, its token",
            folder,
            mode,
        )


def _run_locked(
    settings: EngineSettings,
    paths: EnginePaths,
    root: Path | None,
    reload_dirs: Sequence[Path] | None,
    parent_watchdog: bool,
    on_ready: OnReady | None,
) -> ExitCode:
    token = (
        settings.engine_token.get_secret_value()
        if settings.engine_token is not None
        else secrets.token_urlsafe(32)
    )
    configure_logging(paths.log_file, settings.log_level, token)
    if settings.data_dir is not None:
        _warn_if_shared(paths.data_dir)

    try:
        upgrade_database(paths.database, paths.backups)
    except MigrationError as exc:
        logger.error("MAGE engine cannot start: %s", exc)
        return ExitCode.STARTUP_FAILED

    try:
        sock = _bind(settings.port)
    except OSError as exc:
        logger.error("MAGE engine cannot bind %s:%d: %s", _HOST, settings.port, exc)
        return ExitCode.STARTUP_FAILED
    with sock:
        port: int = sock.getsockname()[1]
        discovery = Discovery(
            url=f"http://{_HOST}:{port}",
            port=port,
            pid=os.getpid(),
            token=token,
            version=mage_engine.__version__,
            started_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            repo_root=str(root) if root is not None else None,
            profile=settings.profile,
        )
        if reload_dirs is not None:
            return _serve_with_reload(settings, paths, discovery, sock, reload_dirs, on_ready)
        return _serve(settings, paths, discovery, sock, parent_watchdog, on_ready)


def _report_already_running(paths: EnginePaths) -> None:
    running = read_discovery(paths.discovery)
    if running is not None and engine_is_alive(running):
        print(f"MAGE engine already running at {running.url}", file=sys.stderr)
    else:
        print(f"MAGE engine already running; another process holds {paths.lock}", file=sys.stderr)


def _bind(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((_HOST, port))
        sock.listen(_BACKLOG)  # connections queue from now on, before the server accepts
    except BaseException:
        sock.close()
        raise
    return sock


def _uvicorn_config(
    app: FastAPI | str,
    settings: EngineSettings,
    *,
    reload_dirs: Sequence[Path] | None = None,
) -> uvicorn.Config:
    """access_log=False keeps `?token=` out of every log; log_config=None leaves logging to us;
    open connections (an event stream) get `_GRACEFUL_SHUTDOWN_S` to finish when the engine stops.

    With `reload_dirs`, `app` is the factory's import string and uvicorn reloads on changes.
    """
    return uvicorn.Config(
        app,
        access_log=False,
        log_config=None,
        log_level=settings.log_level,
        lifespan="on",
        timeout_graceful_shutdown=_GRACEFUL_SHUTDOWN_S,
        factory=reload_dirs is not None,
        reload=reload_dirs is not None,
        reload_dirs=[str(d) for d in reload_dirs] if reload_dirs is not None else None,
    )


def _serve(
    settings: EngineSettings,
    paths: EnginePaths,
    discovery: Discovery,
    sock: socket.socket,
    parent_watchdog: bool,
    on_ready: OnReady | None,
) -> ExitCode:
    app = build_engine_app(settings, paths, discovery.token, discovery.port)
    server = uvicorn.Server(_uvicorn_config(app, settings))

    def stop() -> None:
        server.should_exit = True  # uvicorn's main loop checks this every tick

    # uvicorn handles SIGINT/SIGTERM while it serves, then restores these handlers and re-raises
    # the signal it caught: the default SIGTERM action would kill the process before cleanup.
    with _stop_on_signals_then_ignore_them(stop):
        try:
            _publish(paths, discovery, settings)
            with _notify_when_ready(discovery, on_ready):
                if parent_watchdog:
                    watch_stdin(stop)
                _run_server(server, sock)
        finally:
            _clean_up(paths)
    return ExitCode.OK if server.started else ExitCode.STARTUP_FAILED


def _run_server(server: uvicorn.Server, sock: socket.socket) -> None:
    try:
        server.run(sockets=[sock])
    except SystemExit as exc:
        # uvicorn exits 3 when the app or the listener fails to start; here 3 means "already
        # running", so report it as a start-up failure instead.
        logger.error("MAGE engine server did not start (uvicorn exit %s)", exc.code)


def _serve_with_reload(
    settings: EngineSettings,
    paths: EnginePaths,
    discovery: Discovery,
    sock: socket.socket,
    reload_dirs: Sequence[Path],
    on_ready: OnReady | None,
) -> ExitCode:
    """Supervise uvicorn's reloader over our socket; each child rebuilds the app from `MAGE_*`."""
    os.environ.update(
        {
            "MAGE_PROFILE": settings.profile,
            "MAGE_DATA_DIR": str(paths.data_dir),
            "MAGE_PORT": str(discovery.port),
            "MAGE_ENGINE_TOKEN": discovery.token,
            "MAGE_WEB_PORT": str(settings.web_port),
            "MAGE_LOG_LEVEL": settings.log_level,
        }
    )
    if settings.web_dist is not None:
        os.environ["MAGE_WEB_DIST"] = str(settings.web_dist)
    config = _uvicorn_config(_RELOAD_FACTORY, settings, reload_dirs=reload_dirs)
    supervisor = ChangeReload(config, target=uvicorn.Server(config).run, sockets=[sock])
    # The reloader installs its own handlers when it starts; until then, a signal stops it too.
    with _stop_on_signals_then_ignore_them(supervisor.should_exit.set):
        try:
            _publish(paths, discovery, settings)
            with _notify_when_ready(discovery, on_ready):
                supervisor.run()
        finally:
            _clean_up(paths)
    return ExitCode.OK


def _publish(paths: EnginePaths, discovery: Discovery, settings: EngineSettings) -> None:
    write_discovery(paths.discovery, discovery)
    print(
        f"MAGE engine listening on {discovery.url} "
        f"(profile {settings.profile}, data {paths.data_dir})",
        flush=True,
    )


def _clean_up(paths: EnginePaths) -> None:
    """After the server stops: fold the WAL back, then withdraw the discovery file.

    A failed checkpoint is not a failed stop: the data is safe in the WAL, and SQLite folds it
    back the next time the database opens.
    """
    try:
        checkpoint(paths.database)
    except sqlite3.Error, OSError:
        logger.exception("WAL checkpoint failed; SQLite will fold the WAL back on the next start")
    remove_discovery(paths.discovery, pid=os.getpid())
    logger.info("MAGE engine stopped")


@contextmanager
def _stop_on_signals_then_ignore_them(stop: Callable[[], None]) -> Generator[None]:
    """SIGINT and SIGTERM call `stop` while the engine runs, and are ignored once it has stopped.

    The handlers are not restored afterwards. On a terminal's Ctrl-C, `uv run` forwards a second
    SIGINT that can land after the engine has stopped, even while the interpreter shuts down:
    CPython then resets Python-level handlers to the default action (but leaves SIG_IGN alone),
    so that late SIGINT would kill the process and turn a clean stop into exit 130.
    """

    def handle(_signum: int, _frame: FrameType | None) -> None:
        stop()

    for sig in _STOP_SIGNALS:
        signal.signal(sig, handle)
    try:
        yield
    finally:
        for sig in _STOP_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)


@contextmanager
def _notify_when_ready(discovery: Discovery, on_ready: OnReady | None) -> Generator[None]:
    """Call `on_ready` from a helper thread once the engine answers its own health check."""
    if on_ready is None:
        yield
        return
    done = threading.Event()

    def poll() -> None:
        while not done.is_set():
            if engine_is_alive(discovery):
                on_ready(discovery)
                return
            done.wait(_READY_POLL_S)

    # A daemon thread, never joined: a slow `on_ready` (a browser that takes its time) must not
    # hold up the engine's stop.
    threading.Thread(target=poll, name="engine-ready", daemon=True).start()
    try:
        yield
    finally:
        done.set()
