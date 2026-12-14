"""Test support for the `HealthProbe` port: an in-memory fake and the contract every probe meets.

Each adapter's tests subclass `HealthProbeContract` as `Test<Adapter>Contract` and override the
`healthy_probe` and `failing_probe` fixtures.
"""

import asyncio
from dataclasses import KW_ONLY, dataclass

import pytest

from mage_core.health import ComponentHealth, HealthProbe, check_all


@dataclass
class FakeHealthProbe:
    """A configurable `HealthProbe`: reports `ok` and `detail`, optionally slowly or by raising."""

    name: str = "fake"
    _: KW_ONLY
    ok: bool = True
    detail: str | None = None
    delay_s: float = 0.0
    error: Exception | None = None

    async def check(self) -> ComponentHealth:
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        return ComponentHealth(self.name, self.ok, self.detail)


class HealthProbeContract:
    """Behaviour every `HealthProbe` must show when the engine consumes it through `check_all`.

    "Failing" means the component is reported not ok with a non-empty detail, whether the probe
    returned that or raised and `check_all` mapped it.
    """

    @pytest.fixture
    def healthy_probe(self) -> HealthProbe:
        raise NotImplementedError("override with a probe whose component is healthy")

    @pytest.fixture
    def failing_probe(self) -> HealthProbe:
        raise NotImplementedError("override with a probe whose component is failing")

    async def test_reports_under_its_own_name(self, healthy_probe: HealthProbe) -> None:
        report = await check_all([healthy_probe])

        assert [component.name for component in report.components] == [healthy_probe.name]

    async def test_healthy_component_is_ok(self, healthy_probe: HealthProbe) -> None:
        report = await check_all([healthy_probe])

        assert report.ok

    async def test_failing_component_is_not_ok_and_says_why(
        self, failing_probe: HealthProbe
    ) -> None:
        report = await check_all([failing_probe])

        (component,) = report.components
        assert not component.ok
        assert isinstance(component.detail, str)
        assert component.detail

    async def test_check_is_repeatable(self, healthy_probe: HealthProbe) -> None:
        first = await check_all([healthy_probe])
        second = await check_all([healthy_probe])

        assert first == second
