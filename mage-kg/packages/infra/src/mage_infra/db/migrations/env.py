"""Alembic environment for the engine's SQLite database.

Two ways in, and no environment variables:
- `upgrade_database` hands over an open connection in `config.attributes["connection"]`;
- the authoring CLI passes the database file with `-x db=<path>`
  (`uv run alembic -c packages/infra/alembic.ini -x db=<path> revision -m "…"`).
"""

from pathlib import Path

from alembic import context
from mage_infra.db.schema import metadata
from mage_infra.db.sqlite import sqlite_url
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection

# What `alembic revision --autogenerate` and `alembic check` compare the database against. The
# revisions themselves are hand-written and never import the schema.
target_metadata = metadata


def _run_migrations(connection: Connection) -> None:
    # SQLite cannot alter most things in place, so batch mode recreates tables instead.
    context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection: Connection | None = context.config.attributes.get("connection")
    if connection is not None:
        _run_migrations(connection)
        return
    # Authoring path only (`alembic -x db=<path>`): no backup, no foreign-key check, and DDL is not
    # transactional. The engine always migrates through `upgrade_database`.
    database = context.get_x_argument(as_dictionary=True).get("db")
    if database is None:
        raise RuntimeError("pass the database file with `-x db=<path>`")
    engine = create_engine(sqlite_url(Path(database), driver="pysqlite"))
    try:
        with engine.begin() as connection:
            _run_migrations(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported")
run_migrations_online()
