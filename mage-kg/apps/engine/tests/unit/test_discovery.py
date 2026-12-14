import json
import os
import socket
import stat
import subprocess
import sys
import threading
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from mage_engine.runtime.discovery import (
    Discovery,
    engine_is_alive,
    engine_state,
    read_discovery,
    remove_discovery,
    write_discovery,
)


def _discovery(pid: int = 4242, port: int = 43123, token: str = "t" * 43) -> Discovery:
    return Discovery(
        url=f"http://127.0.0.1:{port}",
        port=port,
        pid=pid,
        token=token,
        version="0.1.0",
        started_at="2026-10-27T12:00:00Z",
        repo_root="/Users/alice/My Projects/mage toolkit",
        profile="prod",
    )


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def test_discovery_round_trips_with_mode_0600(tmp_path: Path) -> None:
    path = tmp_path / "engine.json"

    write_discovery(path, _discovery())

    assert read_discovery(path) == _discovery()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_discovery_has_exactly_the_shared_keys(tmp_path: Path) -> None:
    path = tmp_path / "engine.json"

    write_discovery(path, _discovery())

    assert set(json.loads(path.read_text())) == {
        "url",
        "port",
        "pid",
        "token",
        "version",
        "started_at",
        "repo_root",
        "profile",
    }


def test_discovery_write_is_atomic(tmp_path: Path) -> None:
    path = tmp_path / "engine.json"
    write_discovery(path, _discovery(pid=1))
    done = threading.Event()
    torn: list[str] = []

    def read_until_done() -> None:
        while not done.is_set():
            if read_discovery(path) is None:
                torn.append(path.read_text() if path.exists() else "<missing>")

    reader = threading.Thread(target=read_until_done)
    reader.start()
    try:
        for pid in range(2, 400):
            write_discovery(path, _discovery(pid=pid))
    finally:
        done.set()
        reader.join()

    assert torn == []
    assert [p.name for p in tmp_path.iterdir()] == ["engine.json"]  # no temp files left


@pytest.mark.parametrize(
    "content",
    [None, b"{not json", b'{"url": "http://127.0.0.1:1"}', b"\xff\xfe", b"[]"],
    ids=["missing", "bad-json", "wrong-shape", "not-utf8", "not-an-object"],
)
def test_read_discovery_returns_none_for_missing_bad_or_wrong_shape(
    tmp_path: Path, content: bytes | None
) -> None:
    path = tmp_path / "engine.json"
    if content is not None:
        path.write_bytes(content)

    assert read_discovery(path) is None


def test_read_discovery_tolerates_extra_keys(tmp_path: Path) -> None:
    # A newer engine may add a key; every reader (this one, the shell's, Vite's) ignores it.
    path = tmp_path / "engine.json"
    path.write_text(json.dumps({**_discovery().model_dump(), "extra": 1}))

    assert read_discovery(path) == _discovery()


def test_a_discovery_read_with_extra_keys_is_written_with_only_the_shared_keys(
    tmp_path: Path,
) -> None:
    source, copy = tmp_path / "newer.json", tmp_path / "engine.json"
    source.write_text(json.dumps({**_discovery().model_dump(), "extra": 1}))
    read = read_discovery(source)
    assert read is not None

    write_discovery(copy, read)

    assert json.loads(copy.read_text()) == _discovery().model_dump()


# The token goes only to `http://127.0.0.1:<port>`, `port` being the file's own: like the shell,
# a file naming any other address is no engine.
NON_LOOPBACK_URLS = [
    "http://localhost:{port}",
    "http://10.0.0.5:{port}",
    "https://127.0.0.1:{port}",
    "http://127.0.0.1:{port}/",
    "http://127.0.0.1:{other}",
]


@pytest.mark.parametrize("url", NON_LOOPBACK_URLS)
def test_read_discovery_returns_none_for_a_url_other_than_loopback_on_its_port(
    tmp_path: Path, url: str
) -> None:
    path = tmp_path / "engine.json"
    discovery = _discovery(port=43123).model_dump()
    path.write_text(json.dumps({**discovery, "url": url.format(port=43123, other=43124)}))

    assert read_discovery(path) is None


def test_engine_is_alive_false_for_a_url_by_name(fake_engine: Discovery) -> None:
    by_name = fake_engine.model_copy(update={"url": f"http://localhost:{fake_engine.port}"})

    assert engine_is_alive(by_name) is False  # though localhost reaches the live fake engine


def test_engine_is_alive_false_when_the_url_is_not_on_the_files_port(
    fake_engine: Discovery,
) -> None:
    mismatched = fake_engine.model_copy(update={"port": fake_engine.port + 1})

    assert engine_is_alive(mismatched) is False  # though its url reaches the live fake engine


def test_remove_discovery_spares_another_engines_file(tmp_path: Path) -> None:
    path = tmp_path / "engine.json"
    write_discovery(path, _discovery(pid=1111))

    remove_discovery(path, pid=2222)

    assert read_discovery(path) == _discovery(pid=1111)


def test_remove_discovery_removes_its_own_file(tmp_path: Path) -> None:
    path = tmp_path / "engine.json"
    write_discovery(path, _discovery(pid=1111))

    remove_discovery(path, pid=1111)

    assert not path.exists()


def test_remove_discovery_tolerates_a_missing_file(tmp_path: Path) -> None:
    remove_discovery(tmp_path / "engine.json", pid=1111)


def test_engine_is_alive_false_for_a_dead_pid() -> None:
    assert engine_is_alive(_discovery(pid=_dead_pid())) is False


def test_engine_is_alive_true_for_a_live_engine(fake_engine: Discovery) -> None:
    assert engine_is_alive(fake_engine) is True


def test_engine_is_alive_true_for_a_degraded_engine(degraded_engine: Discovery) -> None:
    assert engine_is_alive(degraded_engine) is True


def test_engine_is_alive_false_when_the_token_is_refused(fake_engine: Discovery) -> None:
    assert engine_is_alive(fake_engine.model_copy(update={"token": "wrong"})) is False


def test_engine_is_alive_false_when_nothing_listens(fake_engine: Discovery) -> None:
    closed = _discovery(pid=fake_engine.pid, port=1)

    assert engine_is_alive(closed) is False


type Recorded = tuple[str, list[tuple[str, str | None]]]


@pytest.fixture
def proxy_requests(
    monkeypatch: pytest.MonkeyPatch, recorder: Recorded
) -> Iterator[list[tuple[str, str | None]]]:
    """Point every proxy variable urllib reads at the recorder; return what it receives."""
    url, requests = recorder
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, url)
    # urlopen's default opener reads the proxy variables once, when first built, as it would in
    # a fresh `mage status` process; make it rebuild now and again after the test.
    urllib.request.install_opener(None)
    yield requests
    urllib.request.install_opener(None)


def test_engine_is_alive_ignores_proxy_settings(
    fake_engine: Discovery, proxy_requests: list[tuple[str, str | None]]
) -> None:
    assert engine_is_alive(fake_engine) is True
    assert proxy_requests == []  # the token never went to the proxy


def test_engine_is_alive_never_follows_a_redirect(
    redirecting_engine: Discovery, recorder: Recorded
) -> None:
    _url, requests = recorder

    assert engine_is_alive(redirecting_engine) is False
    assert requests == []  # neither the token nor the request reached the target


@pytest.mark.parametrize("pid", [0, -1])
def test_discovery_rejects_a_non_positive_pid(tmp_path: Path, pid: int) -> None:
    path = tmp_path / "engine.json"
    path.write_text(json.dumps({**_discovery().model_dump(), "pid": pid}))

    assert read_discovery(path) is None


def test_engine_is_alive_false_for_an_out_of_range_pid() -> None:
    assert engine_is_alive(_discovery(pid=2**63)) is False


def test_discovery_repr_hides_the_token() -> None:
    assert "t" * 43 not in repr(_discovery())


def test_a_pid_owned_by_another_user_counts_as_alive(fake_engine: Discovery) -> None:
    # pid 1 (launchd or init) belongs to root: signalling it is refused, yet it is alive.
    assert engine_is_alive(fake_engine.model_copy(update={"pid": 1})) is True


@pytest.fixture
def busy_engine() -> Iterator[Discovery]:
    """A stand-in for an engine whose loop is busy: it takes the connection and never answers."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield _discovery(pid=os.getpid(), port=listener.getsockname()[1])


def test_engine_state_is_alive_for_a_live_engine(fake_engine: Discovery) -> None:
    assert engine_state(fake_engine) == "alive"


def test_engine_state_is_slow_for_a_live_process_whose_probe_timed_out(
    busy_engine: Discovery,
) -> None:
    assert engine_state(busy_engine, timeout_s=0.2) == "slow"


def test_engine_state_is_absent_for_a_dead_pid_though_something_listens(
    busy_engine: Discovery,
) -> None:
    assert (
        engine_state(busy_engine.model_copy(update={"pid": _dead_pid()}), timeout_s=0.2) == "absent"
    )


def test_engine_state_is_absent_when_the_connection_is_refused(fake_engine: Discovery) -> None:
    closed = _discovery(pid=fake_engine.pid, port=1)

    assert engine_state(closed) == "absent"


def test_engine_state_is_absent_when_the_token_is_refused(fake_engine: Discovery) -> None:
    assert engine_state(fake_engine.model_copy(update={"token": "wrong"})) == "absent"


def test_a_slow_engine_is_not_alive_for_the_other_readers(busy_engine: Discovery) -> None:
    assert engine_is_alive(busy_engine, timeout_s=0.2) is False
