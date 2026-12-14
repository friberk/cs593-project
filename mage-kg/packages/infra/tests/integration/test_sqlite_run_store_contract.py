import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from mage_core.repositories import RepositoryNotFound
from mage_core.runs import (
    DECLARED_STEPS,
    DeriveRequest,
    Run,
    RunAlreadyActive,
    RunStatus,
    RunStore,
    StepStatus,
)
from mage_core.testing.runs import RunStoreContract
from mage_infra.db.migrate import SCRIPT_LOCATION, upgrade_database
from mage_infra.db.sqlite import SqliteDatabase, open_sqlite
from mage_infra.stores.repositories import SqliteRepositoryStore
from mage_infra.stores.runs import SqliteRunStore
from sqlalchemy import Connection, event

_AT = datetime(2026, 10, 28, 9, 0, 0, 123456, tzinfo=UTC)


class TestSqliteRunStoreContract(RunStoreContract):
    @pytest.fixture
    def store(self, migrated_database: SqliteDatabase) -> RunStore:
        return SqliteRunStore(migrated_database)

    @pytest.fixture
    def seed_repository(
        self, insert_repository: Callable[[str], Awaitable[None]]
    ) -> Callable[[str], Awaitable[None]]:
        return insert_repository


@pytest.fixture
def store(migrated_database: SqliteDatabase) -> RunStore:
    return SqliteRunStore(migrated_database)


async def test_adding_a_run_of_a_removed_repository_raises_repository_not_found(
    migrated_database: SqliteDatabase,
    store: RunStore,
    insert_repository: Callable[[str], Awaitable[None]],
) -> None:
    await insert_repository("repo_a")
    await SqliteRepositoryStore(migrated_database).remove("repo_a")  # while a run was being queued

    with pytest.raises(RepositoryNotFound) as raised:
        await store.add(Run.new("run_1", "repo_a", "derive", _AT, trigger="manual"))

    assert raised.value.repository_id == "repo_a"
    assert await store.get("run_1") is None


async def test_get_never_returns_a_run_mixed_from_two_commits(
    migrated_database: SqliteDatabase,
    store: RunStore,
    insert_repository: Callable[[str], Awaitable[None]],
) -> None:
    await insert_repository("repo_a")
    queued = Run.new("run_1", "repo_a", "derive", _AT, trigger="manual")
    await store.add(queued)
    path = migrated_database.reader.url.database
    assert path is not None
    commits_pending = [True]

    def start_the_run_once_its_row_has_been_read(
        _connection: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        """A save lands between the reader's read of the run row and its read of the steps."""
        if commits_pending and "FROM runs" in statement:
            commits_pending.clear()
            with closing(sqlite3.connect(path)) as other:
                other.execute("UPDATE runs SET status = 'running' WHERE id = 'run_1'")
                other.execute("UPDATE run_steps SET status = 'running' WHERE run_id = 'run_1'")
                other.commit()

    event.listen(
        migrated_database.reader.sync_engine,
        "after_cursor_execute",
        start_the_run_once_its_row_has_been_read,
    )

    during_the_save = await store.get("run_1")
    after_the_save = await store.get("run_1")

    assert during_the_save == queued  # the version before the save, steps included
    assert after_the_save is not None
    assert after_the_save.status is RunStatus.RUNNING  # the save did land
    assert {step.status for step in after_the_save.steps} == {StepStatus.RUNNING}


async def test_every_time_of_a_run_round_trips_to_the_microsecond_in_utc(
    store: RunStore, insert_repository: Callable[[str], Awaitable[None]]
) -> None:
    await insert_repository("repo_a")
    two_hours_ahead = timezone(timedelta(hours=2))

    def at(second: int) -> datetime:
        return datetime(2026, 10, 28, 11, 0, second, 654321 + second, two_hours_ahead)

    run = Run.new("run_1", "repo_a", "derive", at(0), trigger="manual")
    await store.add(run)
    finished = (
        run.start(at(1))
        .start_step("system", at(2))
        .finish_step("system", at(3))
        .start_step("structure", at(4))
        .finish_step("structure", at(5))
        .start_step("behavior", at(6))
        .finish_step("behavior", at(7))
        .start_step("verification", at(8))
        .finish_step("verification", at(9))
        .start_step("requirements", at(10))
        .finish_step("requirements", at(11))
        .start_step("specification", at(12))
        .finish_step("specification", at(13))
        .start_step("verdicts", at(14))
        .finish_step("verdicts", at(15))
        .start_step("views", at(16))
        .finish_step("views", at(17))
        .succeed(at(18))
    )
    await store.save(finished)

    read = await store.get("run_1")

    assert read == finished
    assert read is not None
    times = [read.created_at, read.started_at, read.finished_at]
    for step in read.steps:
        times += [step.started_at, step.finished_at]
    assert all(time is not None and time.tzinfo is UTC for time in times)
    assert [time.microsecond for time in times if time is not None] == [
        654321,  # created
        654322,  # started
        654339,  # finished
        *range(654323, 654339),  # each step's start and end
    ]


async def test_runs_created_at_the_same_time_list_newest_id_first(
    store: RunStore, insert_repository: Callable[[str], Awaitable[None]]
) -> None:
    for repository_id in ("repo_a", "repo_b", "repo_c"):
        await insert_repository(repository_id)
    runs = [
        Run.new(f"run_{n}", f"repo_{repo}", "derive", _AT, trigger="manual")
        for n, repo in ((1, "a"), (3, "b"), (2, "c"))
    ]
    for run in runs:
        await store.add(run)

    assert [run.id for run in await store.list_all()] == ["run_3", "run_2", "run_1"]


async def test_concurrent_adds_for_one_repository_let_one_win_and_name_it(
    store: RunStore, insert_repository: Callable[[str], Awaitable[None]]
) -> None:
    await insert_repository("repo_a")
    candidates = [Run.new(f"run_{n}", "repo_a", "derive", _AT, trigger="manual") for n in range(5)]

    outcomes = await asyncio.gather(*(store.add(run) for run in candidates), return_exceptions=True)

    winners = [run for run, outcome in zip(candidates, outcomes, strict=True) if outcome is None]
    assert len(winners) == 1
    refusals = [outcome for outcome in outcomes if outcome is not None]
    assert all(
        isinstance(refusal, RunAlreadyActive) and refusal.run_id == winners[0].id
        for refusal in refusals
    )
    assert await store.list_all() == winners


async def test_derive_request_planned_steps_and_inherited_metadata_survive_reopen(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mage.sqlite3"
    upgrade_database(path, tmp_path / "backups")
    request = DeriveRequest(until="structure", include_views=True, no_resume=False, no_cache=True)
    run = Run.new("run_1", "repo_a", "derive", _AT, trigger="manual", request=request)

    first_db = open_sqlite(path)
    try:
        async with first_db.writer.begin() as connection:
            await connection.exec_driver_sql(
                "INSERT INTO repositories (id, name, path, added_at)"
                " VALUES ('repo_a', 'repo_a', '/work/repo_a', '2026-10-28T08:00:00.000000Z')"
            )
        first_store = SqliteRunStore(first_db)
        await first_store.add(run)
        progressed = (
            run.start(_AT + timedelta(seconds=1))
            .inherit_step("system", _AT + timedelta(seconds=2), seed_version="seed_commit_1")
            .start_step("structure", _AT + timedelta(seconds=3))
            .finish_step("structure", _AT + timedelta(seconds=4))
        )
        await first_store.save(progressed)
    finally:
        await first_db.dispose()

    reopened_db = open_sqlite(path)
    try:
        reopened = await SqliteRunStore(reopened_db).get("run_1")
    finally:
        await reopened_db.dispose()

    assert reopened == progressed
    assert reopened is not None
    assert reopened.request == request
    assert reopened.planned_steps == ("system", "structure", "views@structure")
    assert reopened.step("system").inherited is True
    assert reopened.step("system").seed_version == "seed_commit_1"
    assert reopened.step("structure").inherited is False
    assert reopened.step("structure").seed_version is None


async def test_pre_0011_migrated_run_reads_back_with_0011_defaults(tmp_path: Path) -> None:
    from argparse import Namespace

    from alembic import command
    from alembic.config import Config

    path = tmp_path / "mage.sqlite3"
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION.replace("%", "%%"))
    config.cmd_opts = Namespace(x=[f"db={path}"])
    command.upgrade(config, "0010")
    at = "2026-10-28T09:00:00.000000Z"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO repositories (id, name, path, added_at)"
            " VALUES ('repo_a', 'repo_a', '/work/repo_a', ?)",
            (at,),
        )
        connection.execute(
            "INSERT INTO runs (id, repository_id, kind, status, created_at, trigger)"
            " VALUES ('run_legacy', 'repo_a', 'derive', 'succeeded', ?, 'manual')",
            (at,),
        )
        for position, step in enumerate(DECLARED_STEPS["derive"]):
            connection.execute(
                "INSERT INTO run_steps (run_id, position, name, status)"
                " VALUES ('run_legacy', ?, ?, 'succeeded')",
                (position, step),
            )
        connection.commit()

    upgrade_database(path, tmp_path / "backups")

    db = open_sqlite(path)
    try:
        read = await SqliteRunStore(db).get("run_legacy")
    finally:
        await db.dispose()

    assert read is not None
    assert read.request == DeriveRequest()
    assert read.planned_steps == DECLARED_STEPS["derive"]
    assert all(not step.inherited and step.seed_version is None for step in read.steps)
