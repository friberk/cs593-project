from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.health import ComponentHealth, HealthProbe, check_all
from mage_core.testing.health import HealthProbeContract
from mage_infra.db.migrate import head_revision, upgrade_database
from mage_infra.db.probe import SqliteDatabaseProbe
from mage_infra.db.sqlite import create_database_engine
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest.fixture
async def unmigrated_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_database_engine(tmp_path / "unmigrated.sqlite3")
    yield engine
    await engine.dispose()


@pytest.fixture
async def migrated_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    path = tmp_path / "migrated.sqlite3"
    upgrade_database(path, tmp_path / "backups")
    engine = create_database_engine(path)
    yield engine
    await engine.dispose()


class TestSqliteDatabaseProbeContract(HealthProbeContract):
    @pytest.fixture
    def healthy_probe(self, migrated_engine: AsyncEngine) -> HealthProbe:
        return SqliteDatabaseProbe(migrated_engine, expected_revision=head_revision())

    @pytest.fixture
    def failing_probe(self, unmigrated_engine: AsyncEngine) -> HealthProbe:
        return SqliteDatabaseProbe(unmigrated_engine, expected_revision=head_revision())


async def test_unmigrated_database_says_it_is_at_base(unmigrated_engine: AsyncEngine) -> None:
    probe = SqliteDatabaseProbe(unmigrated_engine, expected_revision="0001")

    assert await probe.check() == ComponentHealth(
        "database", False, "schema at base, expected 0001"
    )


async def test_database_at_another_revision_says_which(migrated_engine: AsyncEngine) -> None:
    probe = SqliteDatabaseProbe(migrated_engine, expected_revision="9999")

    assert await probe.check() == ComponentHealth(
        "database", False, f"schema at {head_revision()}, expected 9999"
    )


async def test_unreachable_database_reports_down_through_check_all(tmp_path: Path) -> None:
    engine = create_database_engine(tmp_path / "missing folder" / "mage.sqlite3")
    try:
        report = await check_all([SqliteDatabaseProbe(engine, expected_revision="0001")])
    finally:
        await engine.dispose()

    (component,) = report.components
    assert not component.ok
    assert component.detail == "OperationalError"
