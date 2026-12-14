import pytest
from mage_core.health import HealthProbe
from mage_core.testing.health import FakeHealthProbe, HealthProbeContract


class TestFakeHealthProbeContract(HealthProbeContract):
    @pytest.fixture
    def healthy_probe(self) -> HealthProbe:
        return FakeHealthProbe("fake")

    @pytest.fixture
    def failing_probe(self) -> HealthProbe:
        return FakeHealthProbe("fake", ok=False, detail="down")
