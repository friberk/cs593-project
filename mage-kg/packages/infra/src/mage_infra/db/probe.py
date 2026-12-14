"""Health probe for the SQLite database: reachable, and at the schema revision the code expects."""

from mage_core.health import ComponentHealth
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


class SqliteDatabaseProbe:
    """Reports the database down on a schema mismatch; connection errors propagate.

    Probing a database file that does not exist creates an empty one, which then reports
    "schema at base". The engine always migrates before it serves this probe.
    """

    name = "database"

    def __init__(self, engine: AsyncEngine, expected_revision: str) -> None:
        self._engine = engine
        self._expected_revision = expected_revision

    async def check(self) -> ComponentHealth:
        """Connection errors propagate: `check_all` logs them and reports the component down."""
        async with self._engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            has_version_table = (
                await connection.execute(
                    text(
                        "SELECT 1 FROM sqlite_master "
                        "WHERE type = 'table' AND name = 'alembic_version'"
                    )
                )
            ).first()
            revision = (
                (await connection.execute(text("SELECT version_num FROM alembic_version")))
                .scalars()
                .first()
                if has_version_table
                else None
            )
        if revision == self._expected_revision:
            return ComponentHealth(self.name, True)
        return ComponentHealth(
            self.name, False, f"schema at {revision or 'base'}, expected {self._expected_revision}"
        )
