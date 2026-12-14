from collections.abc import Awaitable, Callable

import pytest
from mage_core.repositories import RepositoryNotFound
from mage_core.testing.viewstate import CodeMapViewStoreContract, Seed, a_view
from mage_core.viewstate import CodeMapViewStore
from mage_infra.db.schema import code_map_views
from mage_infra.db.sqlite import SqliteDatabase
from mage_infra.stores.viewstate import SqliteCodeMapViewStore
from sqlalchemy import func, select, text


class TestSqliteCodeMapViewStoreContract(CodeMapViewStoreContract):
    @pytest.fixture
    def store(self, migrated_database: SqliteDatabase) -> CodeMapViewStore:
        return SqliteCodeMapViewStore(migrated_database)

    @pytest.fixture
    def seed_repository(self, insert_repository: Callable[[str], Awaitable[None]]) -> Seed:
        return insert_repository

    @pytest.fixture
    def remove_repository(self, migrated_database: SqliteDatabase) -> Seed:
        async def remove(repository_id: str) -> None:
            async with migrated_database.writer.begin() as connection:
                await connection.execute(
                    text("DELETE FROM repositories WHERE id = :id"), {"id": repository_id}
                )

        return remove


async def test_a_second_put_updates_the_one_row_in_place(
    migrated_database: SqliteDatabase, insert_repository: Callable[[str], Awaitable[None]]
) -> None:
    store = SqliteCodeMapViewStore(migrated_database)
    await insert_repository("repo_a")
    await store.put(a_view(document='{"version":1}'))

    await store.put(a_view(document='{"version":2}', minute=5))

    async with migrated_database.reader.connect() as connection:
        rows = (await connection.execute(select(code_map_views.c.document))).scalars().all()
    assert rows == ['{"version":2}']


async def test_a_put_for_an_unknown_repository_leaves_no_row(
    migrated_database: SqliteDatabase,
) -> None:
    store = SqliteCodeMapViewStore(migrated_database)

    with pytest.raises(RepositoryNotFound):
        await store.put(a_view("repo_gone"))

    async with migrated_database.reader.connect() as connection:
        count = (
            await connection.execute(select(func.count()).select_from(code_map_views))
        ).scalar_one()
    assert count == 0
