from pathlib import Path

from mage_infra.db.sqlite import checkpoint, create_database_engine, sqlite_url
from sqlalchemy import text


async def _pragma(path: Path, name: str) -> object:
    engine = create_database_engine(path)
    try:
        async with engine.connect() as connection:
            return (await connection.execute(text(f"PRAGMA {name}"))).scalar_one()
    finally:
        await engine.dispose()


async def test_connections_use_wal_normal_sync_foreign_keys_and_busy_timeout(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mage.sqlite3"

    assert await _pragma(path, "journal_mode") == "wal"
    assert await _pragma(path, "synchronous") == 1  # NORMAL
    assert await _pragma(path, "foreign_keys") == 1
    assert await _pragma(path, "busy_timeout") == 5000


async def test_works_in_a_folder_with_a_space_and_percent(tmp_path: Path) -> None:
    folder = tmp_path / "Application Support 100%25 mage"
    folder.mkdir()
    path = folder / "mage.sqlite3"
    engine = create_database_engine(path)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY)"))
            await connection.execute(text("INSERT INTO t VALUES (1)"))
        async with engine.connect() as connection:
            count = (await connection.execute(text("SELECT count(*) FROM t"))).scalar_one()
    finally:
        await engine.dispose()

    assert count == 1
    assert path.exists()


async def test_pragmas_hold_on_every_pooled_connection(tmp_path: Path) -> None:
    engine = create_database_engine(tmp_path / "mage.sqlite3")
    try:
        async with engine.connect() as first, engine.connect() as second:
            for connection in (first, second):
                foreign_keys = (await connection.execute(text("PRAGMA foreign_keys"))).scalar_one()
                busy_timeout = (await connection.execute(text("PRAGMA busy_timeout"))).scalar_one()
                assert (foreign_keys, busy_timeout) == (1, 5000)
    finally:
        await engine.dispose()


def test_sqlite_url_keeps_the_path_verbatim() -> None:
    path = Path("/data/Application Support/100%25/mage.sqlite3")

    assert sqlite_url(path).database == str(path)
    assert sqlite_url(path).drivername == "sqlite+aiosqlite"
    assert sqlite_url(path, driver="pysqlite").drivername == "sqlite+pysqlite"


async def test_checkpoint_truncates_the_wal(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    engine = create_database_engine(path)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY)"))
            await connection.execute(text("INSERT INTO t VALUES (1)"))
        wal = path.with_name(path.name + "-wal")
        assert wal.stat().st_size > 0

        checkpoint(path)

        assert not wal.exists() or wal.stat().st_size == 0
    finally:
        await engine.dispose()
