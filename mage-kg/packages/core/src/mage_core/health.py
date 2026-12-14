"""Health model: component status, the probe port, and concurrent aggregation. No IO."""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ComponentHealth:
    name: str
    ok: bool
    detail: str | None = None


@dataclass(frozen=True)
class HealthReport:
    components: tuple[ComponentHealth, ...]

    @property
    def ok(self) -> bool:
        return all(component.ok for component in self.components)


class HealthProbe(Protocol):
    name: str

    async def check(self) -> ComponentHealth: ...


async def _check_one(probe: HealthProbe, timeout_s: float) -> ComponentHealth:
    try:
        async with asyncio.timeout(timeout_s):
            return await probe.check()
    except TimeoutError:
        logger.warning("health probe %r timed out after %ss", probe.name, timeout_s, exc_info=True)
        return ComponentHealth(probe.name, False, "timeout")
    except Exception as exc:  # a failing probe must degrade the report, never abort it
        logger.warning("health probe %r failed", probe.name, exc_info=True)
        return ComponentHealth(probe.name, False, type(exc).__name__)


async def check_all(probes: Sequence[HealthProbe], timeout_s: float = 2.0) -> HealthReport:
    components = await asyncio.gather(*(_check_one(probe, timeout_s) for probe in probes))
    return HealthReport(components=tuple(components))
