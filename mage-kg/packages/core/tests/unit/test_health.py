import logging
import time

import pytest
from mage_core.health import ComponentHealth, HealthReport, check_all
from mage_core.testing.health import FakeHealthProbe


async def test_report_ok_when_all_probes_ok() -> None:
    report = await check_all([FakeHealthProbe("a"), FakeHealthProbe("b")])

    assert report.ok
    assert report.components == (ComponentHealth("a", True), ComponentHealth("b", True))


async def test_report_not_ok_when_one_probe_fails() -> None:
    report = await check_all([FakeHealthProbe("a"), FakeHealthProbe("b", ok=False)])

    assert not report.ok


def test_empty_report_is_ok() -> None:
    assert HealthReport(components=()).ok


async def test_timeout_marks_component_down_with_detail_timeout() -> None:
    report = await check_all([FakeHealthProbe("slow", delay_s=5)], timeout_s=0.05)

    assert report.components == (ComponentHealth("slow", False, "timeout"),)


async def test_exception_marks_component_down_with_class_name() -> None:
    report = await check_all([FakeHealthProbe("broken", error=ConnectionRefusedError("secret"))])

    assert report.components == (ComponentHealth("broken", False, "ConnectionRefusedError"),)


async def test_probes_run_concurrently() -> None:
    probes = [FakeHealthProbe("a", delay_s=0.2), FakeHealthProbe("b", delay_s=0.2)]

    started = time.perf_counter()
    await check_all(probes)

    assert time.perf_counter() - started < 0.35


async def test_order_is_preserved() -> None:
    probes = [FakeHealthProbe("slow", delay_s=0.1), FakeHealthProbe("fast")]

    report = await check_all(probes)

    assert [c.name for c in report.components] == ["slow", "fast"]


async def test_failing_probe_is_logged_with_its_exception(caplog: pytest.LogCaptureFixture) -> None:
    error = RuntimeError("boom")

    with caplog.at_level(logging.WARNING, logger="mage_core.health"):
        await check_all([FakeHealthProbe("db", error=error)])

    (record,) = caplog.records
    assert record.name == "mage_core.health"
    assert record.levelno == logging.WARNING
    assert "db" in record.getMessage()
    assert record.exc_info is not None
    assert record.exc_info[1] is error


async def test_timed_out_probe_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="mage_core.health"):
        await check_all([FakeHealthProbe("slow", delay_s=5)], timeout_s=0.05)

    (record,) = caplog.records
    assert record.name == "mage_core.health"
    assert record.levelno == logging.WARNING
    assert "slow" in record.getMessage()
    assert "timed out" in record.getMessage()


async def test_probe_raising_timeout_error_itself_keeps_its_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = TimeoutError("inner")

    with caplog.at_level(logging.WARNING, logger="mage_core.health"):
        await check_all([FakeHealthProbe("db", error=error)])

    (record,) = caplog.records
    assert record.exc_info is not None
    assert record.exc_info[1] is error
