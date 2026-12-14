"""Programmatic Alembic for the engine's SQLite database.

`upgrade_database` is synchronous and runs at start-up, before the event loop does. It backs the
file up when a migration is pending, upgrades inside one transaction, and verifies foreign keys
before committing, so a failed or inconsistent upgrade leaves the database at its old revision.
"""

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, create_engine, event

from mage_infra.db.sqlite import BUSY_TIMEOUT_MS, sqlite_url

logger = logging.getLogger(__name__)

SCRIPT_LOCATION = str(Path(__file__).parent / "migrations")


class MigrationError(Exception):
    """The database could not be brought to the head revision."""


@dataclass(frozen=True)
class MigrationResult:
    from_revision: str | None
    to_revision: str
    backup: Path | None


def utc_now() -> datetime:
    return datetime.now(UTC)


def _config(script_location: str) -> Config:
    config = Config()
    # configparser interpolates `%`, and a path may contain one.
    config.set_main_option("script_location", script_location.replace("%", "%%"))
    return config


def head_revision(script_location: str = SCRIPT_LOCATION) -> str:
    head = ScriptDirectory.from_config(_config(script_location)).get_current_head()
    if head is None:
        raise MigrationError(f"no revisions found in {script_location}")
    return head


def current_revision(path: Path) -> str | None:
    """The revision the file is at, or None if it is missing or was never migrated."""
    if not path.exists():
        return None
    with closing(sqlite3.connect(path)) as connection:
        has_version_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alembic_version'"
        ).fetchone()
        if has_version_table is None:
            return None
        row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    return None if row is None else str(row[0])


def _back_up(path: Path, backups_dir: Path, revision: str | None, now: datetime) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    stem = f"mage-{stamp}-{revision or 'base'}"
    backup = backups_dir / f"{stem}.sqlite3"
    attempt = 0
    while backup.exists():  # never overwrite an earlier backup
        attempt += 1
        backup = backups_dir / f"{stem}-{attempt}.sqlite3"
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(backup)) as target:
        source.backup(target)
    return backup


def _upgrade(path: Path, config: Config) -> None:
    engine = create_engine(sqlite_url(path, driver="pysqlite"))

    @event.listens_for(engine, "connect")
    def _configure_connection(dbapi_connection: sqlite3.Connection, _record: object) -> None:  # pyright: ignore[reportUnusedFunction] -- registered by the decorator
        # Take transaction control from the driver so SQLite DDL joins the transaction. Foreign
        # keys are off, as SQLite recommends for batch migrations, whatever the build's default
        # is; they are checked afterwards.
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys=OFF")
        dbapi_connection.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")

    @event.listens_for(engine, "begin")
    def _begin(connection: Connection) -> None:  # pyright: ignore[reportUnusedFunction] -- registered by the decorator
        connection.exec_driver_sql("BEGIN")

    try:
        with engine.connect() as connection, connection.begin():
            # Alembic leaves an externally begun transaction alone, so the whole upgrade, the
            # version stamp and the foreign-key check commit together or roll back together.
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise MigrationError(f"foreign key check failed after upgrade: {violations!r}")
    finally:
        engine.dispose()


def upgrade_database(
    path: Path,
    backups_dir: Path,
    *,
    script_location: str = SCRIPT_LOCATION,
    clock: Callable[[], datetime] = utc_now,
) -> MigrationResult:
    """Bring the database at `path` to the head revision, backing it up first if that changes it."""
    try:
        config = _config(script_location)
        head = head_revision(script_location)
        current = current_revision(path)
        backup = None
        if path.exists() and current != head:
            backup = _back_up(path, backups_dir, current, clock())
            logger.info("backed up %s to %s before migrating", path, backup)
        _upgrade(path, config)
    except MigrationError:
        raise
    except Exception as exc:  # revision scripts and env.py are arbitrary code
        raise MigrationError(f"could not migrate {path}: {exc}") from exc
    return MigrationResult(from_revision=current, to_revision=head, backup=backup)
