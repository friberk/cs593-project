import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path

import pytest
from mage_infra.db.sqlite import SqliteDatabase, open_sqlite
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "mage.sqlite3"


@pytest.fixture
async def database(path: Path) -> AsyncIterator[SqliteDatabase]:
    """A database holding table `t` with the one row `1`."""
    database = open_sqlite(path)
    try:
        async with database.writer.begin() as connection:
            await connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY)"))
            await connection.execute(text("INSERT INTO t VALUES (1)"))
        yield database
    finally:
        await database.dispose()


def _begin_immediate_without_waiting(path: Path) -> None:
    """Takes the write lock as another process would, and fails at once if it is not free."""
    with closing(sqlite3.connect(path, timeout=0)) as other:
        other.execute("BEGIN IMMEDIATE")


async def test_writer_transactions_begin_immediate(database: SqliteDatabase, path: Path) -> None:
    async with database.writer.begin():
        # the write lock is taken by BEGIN itself, before the transaction has written anything
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            _begin_immediate_without_waiting(path)

    _begin_immediate_without_waiting(path)  # and it is free again once the transaction ended


async def test_concurrent_writers_wait_instead_of_failing_busy(database: SqliteDatabase) -> None:
    first_has_written = asyncio.Event()
    release_first = asyncio.Event()

    async def append_next_id(connection: AsyncConnection) -> None:
        # Reads before it writes, as a store does. Without the write lock taken up front, a second
        # writer either reads a stale maximum and collides on the primary key, or (with a deferred
        # BEGIN) fixes a read snapshot that the first writer's commit makes stale, and fails at once
        # with "database is locked", whatever the busy timeout.
        newest = (await connection.execute(text("SELECT max(id) FROM t"))).scalar_one()
        await connection.execute(text("INSERT INTO t VALUES (:id)"), {"id": newest + 1})

    async def first() -> None:
        async with database.writer.begin() as connection:
            await append_next_id(connection)
            first_has_written.set()
            await release_first.wait()

    async def second() -> None:
        async with database.writer.begin() as connection:
            await append_next_id(connection)

    async with asyncio.timeout(10):
        first_task = asyncio.create_task(first())
        await first_has_written.wait()
        second_task = asyncio.create_task(second())
        finished, _ = await asyncio.wait({second_task}, timeout=0.2)
        assert not finished  # the second writer waits for the first
        release_first.set()
        await asyncio.gather(first_task, second_task)

    async with database.reader.connect() as connection:
        rows = (await connection.execute(text("SELECT id FROM t ORDER BY id"))).scalars().all()
    assert rows == [1, 2, 3]


async def test_readers_are_not_blocked_by_an_open_write(database: SqliteDatabase) -> None:
    async with database.writer.begin() as writer:
        await writer.execute(text("INSERT INTO t VALUES (2)"))

        async with asyncio.timeout(1), database.reader.connect() as reader:
            count = (await reader.execute(text("SELECT count(*) FROM t"))).scalar_one()

    assert count == 1  # the reader sees what was committed, and did not wait for the write


async def test_a_reader_sees_one_snapshot_per_connection(
    database: SqliteDatabase, path: Path
) -> None:
    async with database.reader.connect() as reader:
        before = (await reader.execute(text("SELECT count(*) FROM t"))).scalar_one()
        with closing(sqlite3.connect(path)) as other:  # a writer commits between the two reads
            other.execute("INSERT INTO t VALUES (2)")
            other.commit()
        after = (await reader.execute(text("SELECT count(*) FROM t"))).scalar_one()

    assert (before, after) == (1, 1)


async def test_a_reader_never_holds_the_write_lock(database: SqliteDatabase, path: Path) -> None:
    async with database.reader.connect() as reader:
        await reader.execute(text("SELECT count(*) FROM t"))  # the reader's transaction is open

        _begin_immediate_without_waiting(path)


async def test_works_in_a_folder_with_a_space_and_percent(tmp_path: Path) -> None:
    folder = tmp_path / "Application Support 100%25 mage"
    folder.mkdir()
    database = open_sqlite(folder / "mage.sqlite3")
    try:
        async with database.writer.begin() as connection:
            await connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY)"))
            await connection.execute(text("INSERT INTO t VALUES (1)"))
        async with database.reader.connect() as connection:
            count = (await connection.execute(text("SELECT count(*) FROM t"))).scalar_one()
    finally:
        await database.dispose()

    assert count == 1
    assert (folder / "mage.sqlite3").exists()
