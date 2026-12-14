"""The system clock and the ULID id source: the engine's `Clock` and `Ids`."""

import asyncio
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
"""Lowercase Crockford base32: no `i`, `l`, `o` or `u`."""

_RANDOM_BITS = 80


def _wall_time() -> datetime:
    return datetime.now(UTC)


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


class SystemClock:
    """Wall time that never goes backwards, and the monotonic clock.

    If the system clock is set back, `now` holds its last reading until the system clock catches up.
    Safe to call from any thread.
    """

    def __init__(self, *, wall: Callable[[], datetime] = _wall_time) -> None:
        self._wall = wall
        self._lock = threading.Lock()
        self._latest: datetime | None = None

    def now(self) -> datetime:
        with self._lock:
            reading = self._wall()
            if self._latest is None or reading > self._latest:
                self._latest = reading
            return self._latest

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class UlidIds:
    """ULIDs in lowercase Crockford base32: 48 bits of milliseconds, then 80 bits of randomness.

    Ids sort by creation, also within one millisecond (and when the system clock is set back): an
    id made no later than the last one's millisecond is that id plus one. Safe to call from any
    thread: ids made at once are distinct.
    """

    def __init__(
        self,
        *,
        time_ms: Callable[[], int] = _now_ms,
        randbits: Callable[[int], int] = secrets.randbits,
    ) -> None:
        self._time_ms = time_ms
        self._randbits = randbits
        self._lock = threading.Lock()
        self._last: int | None = None

    def new(self, prefix: str) -> str:
        with self._lock:
            milliseconds = self._time_ms()
            if self._last is not None and milliseconds <= self._last >> _RANDOM_BITS:
                value = self._last + 1  # carries into the timestamp rather than wrapping
            else:
                value = (milliseconds << _RANDOM_BITS) | self._randbits(_RANDOM_BITS)
            self._last = value
        return f"{prefix}_{_encode(value)}"


def _encode(value: int) -> str:
    """The 26 base32 digits of `value`, most significant first."""
    digits: list[str] = []
    for _ in range(26):
        value, digit = divmod(value, 32)
        digits.append(_ALPHABET[digit])
    return "".join(reversed(digits))
