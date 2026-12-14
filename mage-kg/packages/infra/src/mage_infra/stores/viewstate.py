"""The SQLite `CodeMapViewStore`: one saved view per repository.

`put` is one write transaction, an upsert on the repository's key. A repository removed in between
trips the foreign key, which maps to `RepositoryNotFound` with no pre-read.
"""

from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.viewstate import CodeMapView
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError

from mage_infra.db.schema import code_map_views
from mage_infra.db.sqlite import SqliteDatabase, violated_foreign_key


class SqliteCodeMapViewStore:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    async def get(self, repository_id: RepositoryId) -> CodeMapView | None:
        async with self._database.reader.connect() as connection:
            row = (
                await connection.execute(
                    select(
                        code_map_views.c.repository_id,
                        code_map_views.c.document,
                        code_map_views.c.updated_at,
                    ).where(code_map_views.c.repository_id == repository_id)
                )
            ).first()
        return None if row is None else CodeMapView(row.repository_id, row.document, row.updated_at)

    async def put(self, view: CodeMapView) -> None:
        """Raises `RepositoryNotFound` when the repository is gone, with nothing written."""
        upsert = insert(code_map_views).values(
            repository_id=view.repository_id, document=view.document, updated_at=view.updated_at
        )
        try:
            async with self._database.writer.begin() as connection:
                await connection.execute(
                    upsert.on_conflict_do_update(
                        index_elements=["repository_id"],
                        set_={
                            "document": upsert.excluded.document,
                            "updated_at": upsert.excluded.updated_at,
                        },
                    )
                )
        except IntegrityError as error:
            if violated_foreign_key(error):
                raise RepositoryNotFound(view.repository_id) from error
            raise
