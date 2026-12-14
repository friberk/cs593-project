from datetime import UTC, datetime, timedelta, timezone

import pytest
from mage_core.repositories import Repository, RepositoryStore
from mage_core.testing.repositories import RepositoryStoreContract
from mage_infra.db.sqlite import SqliteDatabase
from mage_infra.stores.repositories import SqliteRepositoryStore


@pytest.fixture
def store(migrated_database: SqliteDatabase) -> RepositoryStore:
    return SqliteRepositoryStore(migrated_database)


class TestSqliteRepositoryStoreContract(RepositoryStoreContract):
    @pytest.fixture
    def store(self, migrated_database: SqliteDatabase) -> RepositoryStore:
        return SqliteRepositoryStore(migrated_database)


async def test_added_at_round_trips_to_the_microsecond_in_utc(store: RepositoryStore) -> None:
    two_hours_ahead = timezone(timedelta(hours=2))
    repository = Repository(
        "repo_a", "alpha", "/work/alpha", datetime(2026, 10, 28, 11, 0, 0, 654321, two_hours_ahead)
    )

    await store.add(repository)
    read = await store.get("repo_a")

    assert read is not None
    assert read == repository  # the same instant
    assert read.added_at.tzinfo is UTC
    assert read.added_at.microsecond == 654321
