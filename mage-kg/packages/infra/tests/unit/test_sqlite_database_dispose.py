from typing import cast

import pytest
from mage_infra.db.sqlite import SqliteDatabase
from sqlalchemy.ext.asyncio import AsyncEngine


class _Engine:
    """Stands in for an `AsyncEngine`: it records that it was disposed, and may fail doing so."""

    def __init__(self, error: Exception | None = None) -> None:
        self.disposed = False
        self._error = error

    async def dispose(self) -> None:
        self.disposed = True
        if self._error is not None:
            raise self._error


async def test_the_writer_is_disposed_even_if_disposing_the_reader_fails() -> None:
    reader = _Engine(RuntimeError("the reader would not close"))
    writer = _Engine()
    database = SqliteDatabase(reader=cast(AsyncEngine, reader), writer=cast(AsyncEngine, writer))

    with pytest.raises(RuntimeError, match="the reader would not close"):
        await database.dispose()

    assert writer.disposed
