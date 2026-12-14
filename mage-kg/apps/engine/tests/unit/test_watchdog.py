import os
import sys
import threading

import pytest
from mage_engine.runtime.watchdog import watch_stdin


def test_watch_stdin_calls_back_on_eof(monkeypatch: pytest.MonkeyPatch) -> None:
    read_end, write_end = os.pipe()
    stdin = os.fdopen(read_end)
    monkeypatch.setattr(sys, "stdin", stdin)
    eof = threading.Event()

    thread = watch_stdin(eof.set)
    os.write(write_end, b"data before the parent goes away\n")
    assert not eof.wait(0.05)  # data alone is not EOF
    os.close(write_end)

    try:
        assert eof.wait(5.0)
        thread.join(5.0)
        assert not thread.is_alive()
    finally:
        stdin.close()


def test_watch_stdin_treats_a_missing_stdin_as_eof(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", None)
    eof = threading.Event()

    watch_stdin(eof.set).join(5.0)

    assert eof.is_set()
