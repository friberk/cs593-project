"""The SQLite `RepositoryStore`."""

from typing import Any

from mage_core.repositories import (
    Repository,
    RepositoryAlreadyAdded,
    RepositoryId,
    RepositoryNotFound,
)
from sqlalchemy import ColumnElement, Row, delete, insert, select, text
from sqlalchemy.exc import IntegrityError

from mage_infra.db.schema import repositories
from mage_infra.db.sqlite import SqliteDatabase, violated_unique

_COLUMNS = (repositories.c.id, repositories.c.name, repositories.c.path, repositories.c.added_at)


def _repository(row: Row[*tuple[Any, ...]]) -> Repository:
    return Repository(id=row.id, name=row.name, path=row.path, added_at=row.added_at)


class SqliteRepositoryStore:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    async def add(self, repository: Repository) -> None:
        async with self._database.writer.begin() as connection:
            try:
                await connection.execute(
                    insert(repositories).values(
                        id=repository.id,
                        name=repository.name,
                        path=repository.path,
                        added_at=repository.added_at,
                    )
                )
            except IntegrityError as error:
                if not violated_unique(error, "repositories.path"):
                    raise
                existing = await connection.scalar(
                    select(repositories.c.id).where(repositories.c.path == repository.path)
                )
                # The unique index tripped in this write transaction, which still holds the write
                # lock, so the repository that owns the path is there to be found.
                assert existing is not None
                raise RepositoryAlreadyAdded(existing, repository.path) from error

    async def get(self, repository_id: RepositoryId) -> Repository | None:
        return await self._first(repositories.c.id == repository_id)

    async def get_by_path(self, path: str) -> Repository | None:
        return await self._first(repositories.c.path == path)

    async def list_all(self) -> list[Repository]:
        async with self._database.reader.connect() as connection:
            # rowid is the order of insertion
            result = await connection.execute(select(*_COLUMNS).order_by(text("rowid")))
            return [_repository(row) for row in result]

    async def remove(self, repository_id: RepositoryId) -> None:
        async with self._database.writer.begin() as connection:
            result = await connection.execute(
                delete(repositories).where(repositories.c.id == repository_id)
            )
            if result.rowcount == 0:
                raise RepositoryNotFound(repository_id)

    async def _first(self, condition: ColumnElement[bool]) -> Repository | None:
        async with self._database.reader.connect() as connection:
            row = (await connection.execute(select(*_COLUMNS).where(condition))).first()
            return None if row is None else _repository(row)
