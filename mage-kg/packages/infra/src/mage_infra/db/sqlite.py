"""SQLite engine factory and WAL checkpoint.

URLs are built with `URL.create`, never by string formatting: repository paths (for
`<repo>/.mage/history.sqlite3`) and `--data-dir` overrides can contain spaces or `%`, and must
reach the driver verbatim.
"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import URL, Connection, event
from sqlalchemy.dialects.sqlite.aiosqlite import AsyncAdapt_aiosqlite_connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

BUSY_TIMEOUT_MS = 5000


def sqlite_url(path: Path, *, driver: Literal["aiosqlite", "pysqlite"] = "aiosqlite") -> URL:
    return URL.create(f"sqlite+{driver}", database=str(path))


def create_database_engine(path: Path) -> AsyncEngine:
    """An async engine whose every connection runs in WAL mode with foreign keys enforced."""
    engine = create_async_engine(sqlite_url(path))

    @event.listens_for(engine.sync_engine, "connect")
    def _set_pragmas(dbapi_connection: AsyncAdapt_aiosqlite_connection, _record: object) -> None:  # pyright: ignore[reportUnusedFunction] -- registered by the decorator
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        finally:
            cursor.close()

    return engine


def violated_unique(error: IntegrityError, column: str) -> bool:
    """Whether `error` broke the unique constraint or unique index on `column` (`table.column`).

    SQLite names the columns in its message and has no other way to say which one failed.
    """
    return f"UNIQUE constraint failed: {column}" in str(error.orig)


def violated_foreign_key(error: IntegrityError) -> bool:
    """Whether `error` is a foreign-key violation (SQLite does not say which key)."""
    return "FOREIGN KEY constraint failed" in str(error.orig)


def checkpoint(path: Path) -> None:
    """Fold the WAL back into the main file and empty it (done at engine shutdown)."""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


@dataclass
class SqliteDatabase:
    """The engine's one database, opened twice.

    Reads go through `reader`, whose transactions are deferred (`BEGIN`): everything read inside one
    `connect()` block is one snapshot of the database, and a reader never blocks a writer (WAL) or
    takes the write lock. Every write goes through `writer`, whose transactions `BEGIN IMMEDIATE`:
    a writer takes the write lock when its transaction starts, so a second writer waits for it (up
    to the busy timeout) instead of failing with `SQLITE_BUSY`, and a transaction that reads before
    it writes reads the state its write will follow.
    """

    reader: AsyncEngine
    writer: AsyncEngine

    async def dispose(self) -> None:
        try:
            await self.reader.dispose()
        finally:
            await self.writer.dispose()


def _begin_transactions_with(engine: AsyncEngine, statement: str) -> AsyncEngine:
    """Every transaction `engine` begins starts with `statement`.

    SQLAlchemy's documented recipe for controlling SQLite transactions ourselves: the driver stops
    emitting its own BEGIN, which it only does before a write and so never before a read.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _take_over_transactions(  # pyright: ignore[reportUnusedFunction] -- registered by the decorator
        dbapi_connection: AsyncAdapt_aiosqlite_connection, _record: object
    ) -> None:
        dbapi_connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _begin(connection: Connection) -> None:  # pyright: ignore[reportUnusedFunction] -- registered by the decorator
        connection.exec_driver_sql(statement)

    return engine


def open_sqlite(path: Path) -> SqliteDatabase:
    return SqliteDatabase(
        reader=_begin_transactions_with(create_database_engine(path), "BEGIN"),
        writer=_begin_transactions_with(create_database_engine(path), "BEGIN IMMEDIATE"),
    )
