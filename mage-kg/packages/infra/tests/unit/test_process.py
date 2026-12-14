"""Unit tests for async process-group teardown helpers."""

from __future__ import annotations

import asyncio
import os
import signal
from typing import cast

import pytest
from mage_infra.process import (
    ended_within,
    group_gone_within,
    group_left,
    kill_group,
    signal_group,
    stop_process_group,
)


class _FakeProcess:
    def __init__(
        self,
        pid: int = 4242,
        returncode: int | None = None,
        *,
        wait_event: asyncio.Event | None = None,
    ) -> None:
        self.pid = pid
        self.returncode = returncode
        self.wait_event = wait_event
        self.waited = 0

    async def wait(self) -> int:
        self.waited += 1
        if self.wait_event is not None:
            await self.wait_event.wait()
        if self.returncode is None:
            self.returncode = -signal.SIGKILL
        return self.returncode


def test_signal_group_suppresses_esrch_and_eperm(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []

    def fake_killpg(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))
        if pgid == 1:
            raise ProcessLookupError
        if pgid == 2:
            raise PermissionError

    monkeypatch.setattr(os, "killpg", fake_killpg)

    signal_group(10, signal.SIGTERM)
    signal_group(1, signal.SIGKILL)
    signal_group(2, signal.SIGKILL)

    assert calls == [(10, signal.SIGTERM), (1, signal.SIGKILL), (2, signal.SIGKILL)]


def _record_killpg(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    calls: list[tuple[int, int]] = []

    def fake_killpg(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))

    monkeypatch.setattr(os, "killpg", fake_killpg)
    return calls


def test_kill_group_sends_sigkill_to_process_pid(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _record_killpg(monkeypatch)

    proc = cast(asyncio.subprocess.Process, _FakeProcess(pid=777))
    kill_group(proc)

    assert calls == [(777, signal.SIGKILL)]


def test_group_left_reads_esrch_as_gone_and_eperm_as_still_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_killpg(pgid: int, sig: int) -> None:
        assert sig == 0
        if pgid == 1:
            raise ProcessLookupError
        if pgid == 2:
            raise PermissionError

    monkeypatch.setattr(os, "killpg", fake_killpg)

    assert group_left(1) is False
    assert group_left(2) is True
    assert group_left(3) is True


async def test_ended_within_returns_true_on_exit_and_false_on_timeout() -> None:
    done = _FakeProcess(returncode=0)
    assert await ended_within(cast(asyncio.subprocess.Process, done), 0.1) is True

    never = _FakeProcess(wait_event=asyncio.Event())
    assert await ended_within(cast(asyncio.subprocess.Process, never), 0.01) is False


async def test_group_gone_within_polls_until_gone_or_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states = iter([True, True, False])

    def fake_poll_killpg(_pgid: int, _sig: int) -> None:
        if not next(states):
            raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", fake_poll_killpg)

    assert await group_gone_within(123, 1.0, poll_s=0.001) is True

    def always_alive(_pgid: int, _sig: int) -> None:
        return None

    monkeypatch.setattr(os, "killpg", always_alive)
    assert await group_gone_within(123, 0.01, poll_s=0.002) is False


async def test_stop_process_group_kills_when_running_and_skips_kill_when_exited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _record_killpg(monkeypatch)

    running = _FakeProcess(pid=101, returncode=None)
    await stop_process_group(cast(asyncio.subprocess.Process, running))
    assert calls == [(101, signal.SIGKILL)]
    assert running.waited == 1

    calls.clear()
    exited = _FakeProcess(pid=202, returncode=0)
    await stop_process_group(cast(asyncio.subprocess.Process, exited))
    assert calls == []
    assert exited.waited == 1


async def test_stop_process_group_sends_sigkill_before_wait_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _record_killpg(monkeypatch)

    blocked = _FakeProcess(pid=303, returncode=None, wait_event=asyncio.Event())
    task = asyncio.ensure_future(stop_process_group(cast(asyncio.subprocess.Process, blocked)))
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert calls == [(303, signal.SIGKILL)]
