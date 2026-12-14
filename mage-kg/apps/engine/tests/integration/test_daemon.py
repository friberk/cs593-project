"""The engine as a real process: `python -m mage_engine daemon` in a temp data folder.

Every engine a test starts (`start_engine`, in conftest.py) is killed at teardown if still running.
"""

import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from mage_engine.runtime.discovery import (
    Discovery,
    engine_is_alive,
    read_discovery,
    write_discovery,
)
from mage_engine.runtime.lock import EngineLock
from mage_engine.runtime.paths import EnginePaths, Profile
from mage_engine.testing.daemon import DEADLINE_S, TOKEN, StartEngine, engine_env, wait_for
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.testing.fixture_repos import build_corpus
from mage_infra.testing.jobs import DBOS_POLLING_S

_DAEMON_HELD_WORKER = Path(__file__).with_name("daemon_held_worker.py")

STOP_BOUND_S = 4.5
"""A whole stop: uvicorn's 1 s graceful shutdown, DBOS's wait for running jobs (at most 2 s), and
overhead (2.6-3.2 s measured), with headroom for a loaded machine. The desktop shell's quit grace
(`stop_grace`, 5 s) must hold it."""


def _health(url: str, token: str = TOKEN) -> httpx.Response:
    return httpx.get(f"{url}/api/health", headers={"Authorization": f"Bearer {token}"})


def test_daemon_writes_discovery_and_reports_healthy_components(start_engine: StartEngine) -> None:
    engine = start_engine()

    discovery = engine.wait_ready()

    assert discovery.url == f"http://127.0.0.1:{discovery.port}"
    assert discovery.token == TOKEN
    assert discovery.profile == "prod"
    assert discovery.started_at.endswith("Z")
    response = _health(discovery.url)
    assert response.status_code == 200
    components = response.json()["components"]
    assert [(c["name"], c["ok"]) for c in components] == [
        ("database", True),
        ("jobs", True),
    ]
    assert stat.S_IMODE(engine.data_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(engine.discovery_file.stat().st_mode) == 0o600
    assert f"MAGE engine listening on {discovery.url} (profile prod, data {engine.data_dir})" in (
        engine.stdout
    )


def test_sigterm_stops_cleanly(start_engine: StartEngine) -> None:
    engine = start_engine()
    engine.wait_ready()

    assert engine.stop(signal.SIGTERM) == 0

    assert not engine.discovery_file.exists()
    wal = engine.data_dir / "mage.sqlite3-wal"
    assert not wal.exists() or wal.stat().st_size == 0


def test_stopping_with_an_open_event_stream_takes_under_4_5_s(start_engine: StartEngine) -> None:
    """uvicorn waits for open connections before it shuts the app down, and the event stream
    never ends on its own: a bounded graceful shutdown cuts it off, inside the shell's grace."""
    engine = start_engine()
    discovery = engine.wait_ready()
    with socket.create_connection(("127.0.0.1", discovery.port), timeout=DEADLINE_S) as stream:
        stream.sendall(
            f"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:{discovery.port}\r\n"
            f"Authorization: Bearer {TOKEN}\r\n\r\n".encode()
        )
        received = b""
        while b": connected" not in received:
            chunk = stream.recv(4096)
            assert chunk, f"the stream closed before it connected: {received!r}"
            received += chunk
        stopping = time.monotonic()

        engine.process.send_signal(signal.SIGTERM)
        try:
            code = engine.process.wait(timeout=STOP_BOUND_S)
        except subprocess.TimeoutExpired:
            raise AssertionError(
                f"the engine was still stopping after {STOP_BOUND_S}s with a stream open"
            ) from None
        took = time.monotonic() - stopping

    assert code == 0
    assert took < STOP_BOUND_S
    assert not engine.discovery_file.exists()


def test_stopping_during_an_index_takes_under_4_5_s(
    start_engine: StartEngine, held_python: str, tmp_path: Path
) -> None:
    """The index worker is killed with its process group, and the whole process, uvicorn's
    graceful shutdown and teardown included, ends inside the shell's grace."""
    repository = build_corpus(tmp_path / "repos", ["small"])["small"]
    engine = start_engine(
        env=engine_env(
            MAGE_JOBS_POLLING_INTERVAL_S=str(DBOS_POLLING_S), HELD_WORKER_PYTHON=held_python
        ),
        launcher=(str(_DAEMON_HELD_WORKER),),
    )
    url = engine.wait_ready().url
    auth = {"Authorization": f"Bearer {TOKEN}"}
    added = httpx.post(f"{url}/api/repositories", json={"path": str(repository.path)}, headers=auth)
    assert added.status_code == 201, added.text
    index_dir = RepoMageLayout(Path(repository.path)).index

    def held() -> Path | None:
        fifo = index_dir / "hold.fifo"
        return index_dir if fifo.exists() else None

    attempt = wait_for(held, "the index attempt to be held")
    worker_pid = int((attempt / "hold.pid").read_text("utf-8"))
    stopping = time.monotonic()

    engine.process.send_signal(signal.SIGTERM)
    try:
        code = engine.process.wait(timeout=STOP_BOUND_S)
    except subprocess.TimeoutExpired:
        raise AssertionError(
            f"the engine was still stopping after {STOP_BOUND_S}s during an index"
        ) from None
    took = time.monotonic() - stopping

    assert code == 0
    assert took < STOP_BOUND_S
    assert not engine.discovery_file.exists()
    wait_for(lambda: not _alive(worker_pid) or None, "the held worker to be gone")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_sigint_stops_cleanly(start_engine: StartEngine) -> None:
    engine = start_engine()
    engine.wait_ready()

    assert engine.stop(signal.SIGINT) == 0

    assert not engine.discovery_file.exists()


def test_ctrl_c_under_uv_run_stops_cleanly(tmp_path: Path) -> None:
    """A terminal's Ctrl-C reaches the whole process group, and uv forwards a second SIGINT.

    That late SIGINT can land after the server has stopped; it must not turn a clean stop into a
    KeyboardInterrupt (exit 130). `mise run dev` and the desktop shell both start `uv run mage`.
    """
    uv = shutil.which("uv")
    assert uv is not None, "the integration tests run under uv"
    data_dir = tmp_path / "data"
    repo = Path(__file__).resolve().parents[4]
    process = subprocess.Popen(
        [
            uv,
            "run",
            "--project",
            str(repo),
            "--no-sync",
            "mage",
            "daemon",
            "--data-dir",
            str(data_dir),
        ],
        env=engine_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # its own process group, as a terminal gives a foreground job
    )
    try:

        def ready() -> Discovery | None:
            discovery = read_discovery(data_dir / "engine.json")
            return discovery if discovery is not None and engine_is_alive(discovery) else None

        discovery = wait_for(ready, "the engine under uv to be ready")
        assert discovery.pid != process.pid  # uv's child, not uv

        os.killpg(process.pid, signal.SIGINT)

        assert process.wait(timeout=DEADLINE_S) == 0
        assert not (data_dir / "engine.json").exists()
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def test_second_daemon_exits_3_and_names_the_running_url(start_engine: StartEngine) -> None:
    first = start_engine()
    discovery = first.wait_ready()

    second = start_engine()

    assert second.wait_exit() == 3
    assert f"MAGE engine already running at {discovery.url}" in second.stdout + second.stderr
    assert read_discovery(first.discovery_file) == discovery  # the running engine's file is kept


def test_a_held_lock_without_discovery_exits_3_and_names_the_lock(
    start_engine: StartEngine, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)

    with EngineLock(data_dir / "engine.lock"):  # an engine that has not published yet
        engine = start_engine(data_dir=data_dir)
        assert engine.wait_exit() == 3

    assert f"another process holds {data_dir / 'engine.lock'}" in engine.stderr


def test_a_port_in_use_exits_1_without_discovery(start_engine: StartEngine) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]

        engine = start_engine("daemon", "--port", str(port))

        assert engine.wait_exit() == 1
    assert not engine.discovery_file.exists()
    assert f"cannot bind 127.0.0.1:{port}" in engine.log


def test_stale_discovery_from_a_killed_engine_is_replaced(start_engine: StartEngine) -> None:
    first = start_engine()
    first.wait_ready()
    first.stop(signal.SIGKILL)
    assert first.discovery_file.exists()  # a crash leaves the file behind

    second = start_engine()
    discovery = second.wait_ready()

    assert discovery.pid == second.process.pid != first.process.pid


def test_parent_watchdog_exits_when_stdin_closes(start_engine: StartEngine) -> None:
    engine = start_engine("daemon", "--parent-watchdog", stdin=subprocess.PIPE)
    engine.wait_ready()
    assert engine.process.stdin is not None

    engine.process.stdin.close()

    assert engine.wait_exit() == 0
    assert not engine.discovery_file.exists()


def test_failed_migration_exits_1_without_discovery(
    start_engine: StartEngine, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    database = data_dir / "mage.sqlite3"
    garbage = b"this is not an SQLite database\x00" * 64
    database.write_bytes(garbage)

    engine = start_engine(data_dir=data_dir)

    assert engine.wait_exit() == 1
    assert not engine.discovery_file.exists()
    assert database.read_bytes() == garbage
    assert "could not migrate" in engine.log


def test_runs_in_a_data_dir_with_a_space_and_percent(
    start_engine: StartEngine, tmp_path: Path
) -> None:
    engine = start_engine(data_dir=tmp_path / "Application Support %x" / "MAGE 100%")

    discovery = engine.wait_ready()

    assert _health(discovery.url).status_code == 200
    assert engine.stop() == 0
    assert (engine.data_dir / "mage.sqlite3").exists()


def test_token_never_appears_in_output_or_logs(start_engine: StartEngine, tmp_path: Path) -> None:
    repos = tmp_path / "repos"
    small = build_corpus(repos, ["small"])["small"]
    engine = start_engine(env=engine_env(MAGE_LOG_LEVEL="debug", MAGE_BROWSE_START=str(repos)))
    discovery = engine.wait_ready()

    exchange = httpx.get(f"{discovery.url}/?token={TOKEN}", follow_redirects=False)
    assert exchange.status_code == 303
    assert _health(discovery.url).status_code == 200  # DBOS included: `jobs` is up
    assert _health(discovery.url, token="wrong").status_code == 401
    auth = {"Authorization": f"Bearer {TOKEN}"}
    added = httpx.post(
        f"{discovery.url}/api/repositories", json={"path": str(small.path)}, headers=auth
    )
    assert added.status_code == 201, added.text
    repository_id = added.json()["id"]

    def indexed() -> str | None:
        found = httpx.get(f"{discovery.url}/api/repositories/{repository_id}", headers=auth)
        index = found.json()["index"]
        return None if index is None or index["status"] == "indexing" else index["status"]

    assert wait_for(indexed, "the first index") == "ready"
    assert engine.stop() == 0

    assert engine.log  # the file log was written
    for output in (engine.stdout, engine.stderr, engine.log):
        assert TOKEN not in output
        assert "GET /" not in output  # the access log is off, not merely redacted (ADR 0013)


# Reload mode through `run_engine` itself, watching the folder in argv[1]: the CLI's `--reload`
# always watches the real sources. The data folder arrives as `--data-dir <dir>` (argv[2:4]).
RELOAD_LAUNCHER = """
import sys
from pathlib import Path
from typing import Any
from mage_engine.runtime.engine import run_engine
from mage_engine.settings import load_settings
watched, _flag, data_dir = sys.argv[1:4]
settings = load_settings(data_dir=Path(data_dir))
sys.exit(run_engine(settings, reload=True, reload_dirs=[Path(watched)]))
"""


def test_reload_mode_keeps_port_and_token_across_a_reload(
    start_engine: StartEngine, tmp_path: Path
) -> None:
    # Watch a temp folder, never the real sources: a `mise run dev` on this checkout would reload.
    watched = tmp_path / "watched"
    watched.mkdir()
    engine = start_engine(str(watched), launcher=("-c", RELOAD_LAUNCHER))
    discovery = engine.wait_ready()
    assert discovery.pid == engine.process.pid  # the reloader parent, not a server child

    def startups() -> int:
        return engine.log.count("Application startup complete")

    wait_for(lambda: startups() >= 1, "the first server to start")
    (watched / "changed.py").write_text("# a source change\n")
    wait_for(lambda: startups() >= 2, "the server to restart after a source change")

    assert _health(discovery.url).status_code == 200
    assert read_discovery(engine.discovery_file) == discovery
    assert engine.stop() == 0
    assert not engine.discovery_file.exists()


def test_a_held_lock_with_a_dead_discovery_names_the_lock_not_a_dead_url(
    start_engine: StartEngine, tmp_path: Path
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(mode=0o700)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    stale = Discovery(
        url="http://127.0.0.1:1",
        port=1,
        pid=dead.pid,
        token=TOKEN,
        version="0.1.0",
        started_at="2026-10-27T12:00:00Z",
        repo_root=None,
        profile="prod",
    )
    write_discovery(data_dir / "engine.json", stale)

    with EngineLock(data_dir / "engine.lock"):  # an engine that has not published yet
        engine = start_engine(data_dir=data_dir)
        assert engine.wait_exit() == 3

    assert f"another process holds {data_dir / 'engine.lock'}" in engine.stderr
    assert "http://127.0.0.1:1" not in engine.stderr


def _home_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Point the per-user data folders into tmp_path, here and in the engine's environment."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    return engine_env(HOME=str(home), XDG_DATA_HOME=str(home / ".local" / "share"))


def _profile_folder(profile: Profile) -> Path:
    """The per-user folder the engine itself resolves for `profile` (so, under the patched HOME)."""
    return EnginePaths.resolve(profile, Path(__file__).resolve().parents[4], None).data_dir


def test_an_existing_profile_folder_is_tightened_to_0700(
    start_engine: StartEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _home_env(tmp_path, monkeypatch)
    folder = _profile_folder("prod")
    assert folder.is_relative_to(tmp_path)  # never the real per-user folder
    folder.mkdir(parents=True, mode=0o755)  # as the desktop shell's window-state plugin leaves it
    folder.chmod(0o755)

    engine = start_engine(data_dir=folder, env=env, pass_data_dir=False)
    engine.wait_ready()

    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert engine.stop() == 0


def test_the_checkout_keyed_folder_is_0700_and_its_parent_is_left_alone(
    start_engine: StartEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _home_env(tmp_path, monkeypatch)
    folder = _profile_folder("dev")
    parent = folder.parent
    assert parent.is_relative_to(tmp_path)
    folder.mkdir(parents=True, mode=0o755)
    for path in (parent, folder):
        path.chmod(0o755)

    engine = start_engine(
        "daemon", "--profile", "dev", data_dir=folder, env=env, pass_data_dir=False
    )
    engine.wait_ready()

    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(parent.stat().st_mode) == 0o755
    assert engine.stop() == 0


def test_an_explicit_data_dir_keeps_its_mode_and_is_warned_about(
    start_engine: StartEngine, tmp_path: Path
) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o755)

    engine = start_engine(data_dir=folder)
    engine.wait_ready()

    assert stat.S_IMODE(folder.stat().st_mode) == 0o755
    assert f"data folder {folder} is accessible to other users (mode 755)" in engine.log
    assert engine.stop() == 0
