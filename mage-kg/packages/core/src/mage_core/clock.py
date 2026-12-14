"""The clock port: wall time for records, monotonic time for intervals. No IO."""

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware in UTC. Never goes backwards."""
        ...

    def monotonic(self) -> float:
        """Seconds from an arbitrary origin, for measuring intervals. Never goes backwards."""
        ...

    async def sleep(self, seconds: float) -> None:
        """Returns once `seconds` of `monotonic` time have passed. Cancellable."""
        ...
