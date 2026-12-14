import shutil
import sqlite3
from argparse import Namespace
from contextlib import closing
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from mage_infra.db.migrate import SCRIPT_LOCATION, current_revision, upgrade_database
from mage_infra.db.schema import (
    code_map_views,
    metadata,
    repositories,
    run_events,
    run_steps,
    runs,
)
from mage_infra.db.sqlite import SqliteDatabase, sqlite_url
from sqlalchemy import create_engine, func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

_AT = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


def _differences_from_the_metadata(path: Path) -> list[object]:
    engine = create_engine(sqlite_url(path, driver="pysqlite"))
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"compare_type": True, "compare_server_default": True}
            )
            return list(compare_metadata(context, metadata))
    finally:
        engine.dispose()


def _authoring_config(path: Path) -> Config:
    """What `alembic -c packages/infra/alembic.ini -x db=<path>` builds."""
    config = Config(stdout=StringIO())  # `check` reports on stdout
    config.set_main_option("script_location", SCRIPT_LOCATION.replace("%", "%%"))
    config.cmd_opts = Namespace(x=[f"db={path}"])
    return config


def test_migrated_schema_matches_the_metadata(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    upgrade_database(path, tmp_path / "backups")

    assert _differences_from_the_metadata(path) == []


def test_the_authoring_cli_checks_a_database_against_the_metadata(tmp_path: Path) -> None:
    """`alembic -x db=<path> revision --autogenerate` needs the environment to know the tables."""
    path = tmp_path / "mage.sqlite3"
    upgrade_database(path, tmp_path / "backups")

    command.check(_authoring_config(path))  # raises when the database differs from the metadata


def test_every_reversible_migration_downgrades_to_the_baseline_and_upgrades_again(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    command.downgrade(config, "0001")
    assert _tables(path) == {"alembic_version"}
    assert _indexes(path) == set()
    command.upgrade(config, "head")

    assert current_revision(path) == "0011"
    assert _differences_from_the_metadata(path) == []


def test_migration_0003_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    command.downgrade(config, "0002")
    assert _tables(path) == {
        "alembic_version",
        "repositories",
        "snapshots",
        "runs",
        "run_steps",
        "run_events",
    }
    assert _columns(path, "runs") & {"tree_id", "trigger"} == set()
    assert "ux_runs_active_per_repository" in _indexes(path)  # dropping columns kept the index
    command.upgrade(config, "0008")  # the last head that downgrades

    assert {"tree_nodes", "trees", "observations", "file_stats"} <= _tables(path)
    assert {"tree_id", "trigger"} <= _columns(path, "runs")
    command.upgrade(config, "head")
    assert current_revision(path) == "0011"
    assert _differences_from_the_metadata(path) == []


def _seed_revision_0003(path: Path) -> None:
    """A `sync` run, a `scan` run and a snapshot, as Phase 3 and 0003 left them."""
    config = _authoring_config(path)
    command.upgrade(config, "0003")
    at = "2026-10-28T09:00:00.000000Z"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO repositories (id, name, path, added_at) VALUES ('repo_a', 'a', '/a', ?)",
            (at,),
        )
        connection.execute(
            "INSERT INTO snapshots (id, repository_id, kind, commit_sha, materialised_at,"
            " file_count, total_bytes, skipped) VALUES ('snp_a', 'repo_a', 'commit', 'abc', ?, 1,"
            " 1, '[]')",
            (at,),
        )
        for run_id, kind, status, trigger in (
            ("run_sync", "sync", "succeeded", None),
            ("run_scan", "scan", "succeeded", "manual"),
        ):
            connection.execute(
                "INSERT INTO runs (id, repository_id, kind, status, created_at, snapshot_id,"
                " \"trigger\") VALUES (?, 'repo_a', ?, ?, ?, ?, ?)",
                (run_id, kind, status, at, "snp_a" if kind == "sync" else None, trigger),
            )
            connection.execute(
                "INSERT INTO run_steps (run_id, position, name, status)"
                " VALUES (?, 0, 'list', 'done')",
                (run_id,),
            )
            connection.execute(
                "INSERT INTO run_events (run_id, repository_id, type, payload, at, dedupe_key)"
                " VALUES (?, 'repo_a', 'run.queued', '{}', ?, ?)",
                (run_id, at, f"queued:{run_id}"),
            )
        connection.execute(
            "INSERT INTO run_events (run_id, repository_id, type, payload, at, dedupe_key)"
            " VALUES (NULL, 'repo_a', 'repository.added', '{}', ?, 'added:repo_a')",
            (at,),
        )
        connection.commit()


def _count(path: Path, query: str) -> int:
    with closing(sqlite3.connect(path)) as connection:
        return int(connection.execute(query).fetchone()[0])


def test_migration_0004_deletes_sync_runs_with_their_steps_and_events(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    _seed_revision_0003(path)

    upgrade_database(path, tmp_path / "backups")

    assert _count(path, "SELECT count(*) FROM runs WHERE kind = 'sync'") == 0
    assert _count(path, "SELECT count(*) FROM run_steps WHERE run_id = 'run_sync'") == 0
    assert _count(path, "SELECT count(*) FROM run_events WHERE run_id = 'run_sync'") == 0


def test_migration_0004_keeps_scan_runs_and_repository_events(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    _seed_revision_0003(path)

    command.upgrade(_authoring_config(path), "0004")

    assert _count(path, "SELECT count(*) FROM repositories") == 1
    assert _count(path, "SELECT count(*) FROM runs WHERE id = 'run_scan'") == 1
    assert _count(path, "SELECT count(*) FROM run_steps WHERE run_id = 'run_scan'") == 1
    assert _count(path, "SELECT count(*) FROM run_events WHERE run_id = 'run_scan'") == 1
    assert _count(path, "SELECT count(*) FROM run_events WHERE run_id IS NULL") == 1


def test_migration_0004_drops_the_snapshots_table_and_column(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    _seed_revision_0003(path)

    upgrade_database(path, tmp_path / "backups")

    assert "snapshots" not in _tables(path)
    assert "ix_snapshots_repository_id" not in _indexes(path)
    assert "snapshot_id" not in _columns(path, "runs")
    assert "ux_runs_active_per_repository" in _indexes(path)  # dropping the column kept the index


def test_migration_0004_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    command.downgrade(config, "0003")
    assert "snapshots" in _tables(path)
    assert "ix_snapshots_repository_id" in _indexes(path)
    assert "snapshot_id" in _columns(path, "runs")
    assert "ux_runs_active_per_repository" in _indexes(path)
    command.upgrade(config, "head")

    assert current_revision(path) == "0011"
    assert "snapshots" not in _tables(path)
    assert "snapshot_id" not in _columns(path, "runs")
    assert _differences_from_the_metadata(path) == []


def test_migration_0005_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    command.downgrade(config, "0004")
    assert "indexes" not in _tables(path)
    assert "uq_indexes_tree_id" not in _indexes(path)
    command.upgrade(config, "0008")  # the last head that downgrades

    assert "indexes" in _tables(path)
    assert "uq_indexes_tree_id" in _indexes(path)
    command.upgrade(config, "head")
    assert current_revision(path) == "0011"
    assert _differences_from_the_metadata(path) == []


def test_migration_0006_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    command.downgrade(config, "0005")
    assert "code_map_views" not in _tables(path)
    command.upgrade(config, "head")

    assert current_revision(path) == "0011"
    assert _columns(path, "code_map_views") == {"repository_id", "document", "updated_at"}
    assert _differences_from_the_metadata(path) == []


_MODEL_TABLES = {
    "model_revisions",
    "model_drafts",
    "model_elements",
    "model_findings",
    "model_audit",
    "derive_records",
    "step_cache",
}


def test_migration_0009_drops_the_model_tables_and_their_indexes(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    assert _tables(path) >= _MODEL_TABLES
    command.upgrade(config, "head")

    assert current_revision(path) == "0011"
    assert _MODEL_TABLES & _tables(path) == set()
    assert not {name for name in _indexes(path) if name.startswith(("ix_model", "ux_model"))}
    assert "ix_derive_records_repository_id" not in _indexes(path)
    assert _differences_from_the_metadata(path) == []


def test_migration_0009_is_one_way(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)
    command.upgrade(config, "0009")

    with pytest.raises(NotImplementedError, match="0009 is one-way"):
        command.downgrade(config, "0008")


def test_migration_0009_discards_the_rows_of_the_model_tables(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    command.upgrade(_authoring_config(path), "0008")
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO repositories (id, name, path, added_at) VALUES ('repo_a', 'a', '/a', ?)",
            ("2026-10-28T09:00:00.000000Z",),
        )
        connection.execute(
            "INSERT INTO step_cache (repository_id, digest, value) VALUES ('repo_a', ?, '{}')",
            ("d" * 64,),
        )
        connection.commit()

    upgrade_database(path, tmp_path / "backups")

    assert current_revision(path) == "0011"
    assert _count(path, "SELECT count(*) FROM repositories") == 1
    assert "step_cache" not in _tables(path)


_TREE_TABLES = {"tree_nodes", "trees", "observations", "file_stats", "indexes"}


def test_migration_0010_drops_the_tree_and_index_tables_and_the_runs_tree_column(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0009")
    assert _tables(path) >= _TREE_TABLES
    assert "tree_id" in _columns(path, "runs")
    command.upgrade(config, "head")

    assert current_revision(path) == "0011"
    assert _TREE_TABLES & _tables(path) == set()
    assert "tree_id" not in _columns(path, "runs")
    assert not {name for name in _indexes(path) if name.startswith(("ix_trees", "ix_observations"))}
    assert "uq_indexes_tree_id" not in _indexes(path)
    assert "ux_runs_active_per_repository" in _indexes(path)  # dropping the column kept the index
    assert _differences_from_the_metadata(path) == []


def test_migration_0010_is_one_way(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)
    command.upgrade(config, "0010")

    with pytest.raises(NotImplementedError, match="0010 is one-way"):
        command.downgrade(config, "0009")


def test_migration_0010_deletes_scan_runs_and_the_events_of_the_scan_era_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    """The `scan` kind and the `repository.tree_changed` event type are gone, so no row of either
    may stay to be read back. An index event of the tree era names a tree; a graphify one does
    not."""
    path = tmp_path / "mage.sqlite3"
    _seed_a_phase_4_database(path, "0006")
    at = "2026-10-28T09:00:00.000000Z"
    with closing(sqlite3.connect(path)) as connection:
        for run_id, kind in (("run_scan", "scan"), ("run_derive", "derive")):
            connection.execute(
                "INSERT INTO runs (id, repository_id, kind, status, created_at, tree_id)"
                " VALUES (?, 'repo_a', ?, 'succeeded', ?, 'tre_a')",
                (run_id, kind, at),
            )
            connection.execute(
                "INSERT INTO run_steps (run_id, position, name, status)"
                " VALUES (?, 0, 'list', 'done')",
                (run_id,),
            )
            connection.execute(
                "INSERT INTO run_events (run_id, repository_id, type, payload, at, dedupe_key)"
                " VALUES (?, 'repo_a', 'run.queued', '{}', ?, ?)",
                (run_id, at, f"queued:{run_id}"),
            )
        for event_type, payload in (
            ("repository.tree_changed", '{"tree_id": "tre_a"}'),
            ("repository.index_changed", '{"tree_id": "tre_a", "state": "ready"}'),
            ("repository.index_changed", '{"version_label": "v1", "state": "ready"}'),
            ("repository.added", "{}"),
        ):
            connection.execute(
                "INSERT INTO run_events (run_id, repository_id, type, payload, at, dedupe_key)"
                " VALUES (NULL, 'repo_a', ?, ?, ?, ?)",
                (event_type, payload, at, f"{event_type}:{payload}"),
            )
        connection.commit()

    upgrade_database(path, tmp_path / "backups")

    assert _count(path, "SELECT count(*) FROM repositories") == 1
    assert _count(path, "SELECT count(*) FROM runs WHERE kind = 'scan'") == 0
    assert _count(path, "SELECT count(*) FROM run_steps WHERE run_id = 'run_scan'") == 0
    assert _count(path, "SELECT count(*) FROM run_events WHERE run_id = 'run_scan'") == 0
    assert _count(path, "SELECT count(*) FROM runs WHERE id = 'run_derive'") == 1
    assert _count(path, "SELECT count(*) FROM run_steps WHERE run_id = 'run_derive'") == 1
    assert _count(path, "SELECT count(*) FROM run_events WHERE run_id = 'run_derive'") == 1
    assert (
        _count(path, "SELECT count(*) FROM run_events WHERE type = 'repository.tree_changed'") == 0
    )
    assert _count(path, "SELECT count(*) FROM run_events WHERE run_id IS NULL") == 2
    assert _count(path, "SELECT count(*) FROM run_events WHERE type = 'repository.added'") == 1
    assert _count(path, "SELECT count(*) FROM run_events WHERE payload LIKE '%version_label%'") == 1
    assert _TREE_TABLES & _tables(path) == set()


_GIT_COLUMNS = {"git_commit", "git_branch", "git_dirty"}


_PAYLOAD = b"payload"


def _seed_a_phase_4_database(path: Path, revision: str) -> None:
    """The database as `revision` (0005 or 0006) left it: a row in each table, and two
    observations carrying the old labels."""
    command.upgrade(_authoring_config(path), revision)
    at = "2026-10-28T09:00:00.000000Z"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO repositories (id, name, path, added_at) VALUES ('repo_a', 'a', '/a', ?)",
            (at,),
        )
        connection.execute(
            "INSERT INTO trees (id, repository_id, root_hash, file_count, total_bytes)"
            " VALUES ('tre_a', 'repo_a', ?, 1, 1)",
            ("a" * 64,),
        )
        connection.execute(
            "INSERT INTO tree_nodes (repository_id, hash, body) VALUES ('repo_a', ?, x'00')",
            ("a" * 64,),
        )
        for observation_id, branch, dirty in (("obs_1", "main", 0), ("obs_2", None, None)):
            connection.execute(
                "INSERT INTO observations (id, repository_id, tree_id, observed_at, git_commit,"
                " git_branch, git_dirty, skipped, error_type, error_detail)"
                " VALUES (?, 'repo_a', 'tre_a', ?, ?, ?, ?, '[]', NULL, NULL)",
                (observation_id, at, "1" * 40, branch, dirty),
            )
        connection.execute(
            "INSERT INTO file_stats (repository_id, path, size, mtime_ns, ctime_ns, ino, dev,"
            " mode, hash) VALUES ('repo_a', 'a.py', 1, 1, 1, 1, 1, 33188, ?)",
            ("a" * 64,),
        )
        connection.execute(
            "INSERT INTO indexes (repository_id, tree_id, indexer_version, fidelity, counts,"
            " payload, indexed_at) VALUES ('repo_a', 'tre_a', '1', '{}', '{}', ?, ?)",
            (_PAYLOAD, at),
        )
        connection.commit()


def test_migration_0007_upgrades_downgrades_and_upgrades_again(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)

    command.upgrade(config, "0008")
    assert _GIT_COLUMNS & _columns(path, "observations") == set()
    command.downgrade(config, "0006")
    assert _columns(path, "observations") >= _GIT_COLUMNS
    command.upgrade(config, "0008")  # the last head that downgrades

    assert _GIT_COLUMNS & _columns(path, "observations") == set()
    command.upgrade(config, "head")
    assert _differences_from_the_metadata(path) == []


def test_migration_0007_keeps_every_observation_and_the_observation_indexes(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mage.sqlite3"
    _seed_a_phase_4_database(path, "0006")

    command.upgrade(_authoring_config(path), "0008")

    assert _count(path, "SELECT count(*) FROM observations") == 2
    assert _count(path, "SELECT count(*) FROM observations WHERE tree_id = 'tre_a'") == 2
    assert {"ix_observations_repository_id_id", "ix_observations_tree_id"} <= _indexes(path)
    assert _GIT_COLUMNS & _columns(path, "observations") == set()


def test_downgrading_0007_restores_the_git_columns_empty(tmp_path: Path) -> None:
    path = tmp_path / "mage.sqlite3"
    _seed_a_phase_4_database(path, "0006")
    command.upgrade(_authoring_config(path), "0008")

    command.downgrade(_authoring_config(path), "0006")

    assert _columns(path, "observations") >= _GIT_COLUMNS
    assert _count(path, "SELECT count(*) FROM observations") == 2
    assert _count(path, "SELECT count(*) FROM observations WHERE git_commit IS NOT NULL") == 0


def test_upgrade_from_0004_backs_up_first(tmp_path: Path) -> None:
    previous = tmp_path / "previous scripts"
    (previous / "versions").mkdir(parents=True)
    for name in ("env.py", "script.py.mako"):
        shutil.copy(Path(SCRIPT_LOCATION) / name, previous / name)
    for revision in Path(SCRIPT_LOCATION, "versions").glob("[0-9]*.py"):
        if revision.name[:4] <= "0004":
            shutil.copy(revision, previous / "versions")
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups, script_location=str(previous))

    result = upgrade_database(database, backups, clock=lambda: _AT)

    expected_backup = backups / "mage-20261028T090000Z-0004.sqlite3"
    assert (result.from_revision, result.to_revision) == ("0004", "0011")
    assert result.backup == expected_backup
    assert current_revision(expected_backup) == "0004"
    assert "indexes" not in _tables(expected_backup)
    assert _TREE_TABLES & _tables(database) == set()


def test_a_populated_0005_database_upgrades_to_head_keeping_its_repositories(
    tmp_path: Path,
) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    _seed_a_phase_4_database(database, "0005")

    result = upgrade_database(database, backups, clock=lambda: _AT)

    expected_backup = backups / "mage-20261028T090000Z-0005.sqlite3"
    assert (result.from_revision, result.to_revision) == ("0005", "0011")
    assert result.backup == expected_backup
    assert expected_backup.is_file()
    assert current_revision(expected_backup) == "0005"
    assert _count(expected_backup, "SELECT count(*) FROM trees") == 1
    assert current_revision(database) == "0011"
    assert _count(database, "SELECT count(*) FROM repositories") == 1
    assert _TREE_TABLES & _tables(database) == set()
    assert "code_map_views" in _tables(database)
    assert _count(database, "SELECT count(*) FROM code_map_views") == 0
    assert _differences_from_the_metadata(database) == []


def test_upgrade_from_0008_backs_up_first(tmp_path: Path) -> None:
    previous = tmp_path / "previous scripts"
    (previous / "versions").mkdir(parents=True)
    for name in ("env.py", "script.py.mako"):
        shutil.copy(Path(SCRIPT_LOCATION) / name, previous / name)
    for revision in Path(SCRIPT_LOCATION, "versions").glob("[0-9]*.py"):
        if revision.name[:4] <= "0008":
            shutil.copy(revision, previous / "versions")
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups, script_location=str(previous))

    result = upgrade_database(database, backups, clock=lambda: _AT)

    expected_backup = backups / "mage-20261028T090000Z-0008.sqlite3"
    assert (result.from_revision, result.to_revision) == ("0008", "0011")
    assert result.backup == expected_backup
    assert current_revision(expected_backup) == "0008"
    assert _tables(expected_backup) >= _MODEL_TABLES
    assert _MODEL_TABLES & _tables(database) == set()


def test_upgrade_from_0002_backs_up_first(tmp_path: Path) -> None:
    previous = tmp_path / "previous scripts"
    (previous / "versions").mkdir(parents=True)
    for name in ("env.py", "script.py.mako"):
        shutil.copy(Path(SCRIPT_LOCATION) / name, previous / name)
    for revision in ("0001_baseline.py", "0002_repositories_snapshots_runs.py"):
        shutil.copy(Path(SCRIPT_LOCATION) / "versions" / revision, previous / "versions")
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups, script_location=str(previous))

    result = upgrade_database(database, backups, clock=lambda: _AT)

    expected_backup = backups / "mage-20261028T090000Z-0002.sqlite3"
    assert (result.from_revision, result.to_revision) == ("0002", "0011")
    assert result.backup == expected_backup
    assert current_revision(expected_backup) == "0002"
    assert current_revision(database) == "0011"
    assert _tables(expected_backup) & _TREE_TABLES == set()
    assert _TREE_TABLES & _tables(database) == set()


def _tables(path: Path) -> set[str]:
    """The tables that were created on purpose (SQLite keeps its own, such as `sqlite_sequence`)."""
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
        return {name for (name,) in rows}


def _indexes(path: Path) -> set[str]:
    """The indexes that were created on purpose (SQLite's own `sqlite_autoindex_*` are left out)."""
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
        )
        return {name for (name,) in rows}


def _columns(path: Path, table: str) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


async def _add_repository(connection: AsyncConnection, repository_id: str) -> None:
    await connection.execute(
        insert(repositories).values(
            id=repository_id, name=repository_id, path=f"/work/{repository_id}", added_at=_AT
        )
    )


async def _add_run(
    connection: AsyncConnection, run_id: str, repository_id: str, status: str
) -> None:
    await connection.execute(
        insert(runs).values(
            id=run_id,
            repository_id=repository_id,
            kind="derive",
            status=status,
            created_at=_AT,
        )
    )


async def _add_event(
    connection: AsyncConnection, key: str, *, run_id: str | None, repository_id: str
) -> int:
    result = await connection.execute(
        insert(run_events)
        .values(
            run_id=run_id,
            repository_id=repository_id,
            type="step.progress",
            payload={"done": 1},
            at=_AT,
            dedupe_key=key,
        )
        .returning(run_events.c.id)
    )
    return result.scalar_one()


async def test_one_active_run_per_repository_is_enforced_by_the_index(
    migrated_database: SqliteDatabase,
) -> None:
    async with migrated_database.writer.begin() as connection:
        await _add_repository(connection, "repo_a")
        await _add_repository(connection, "repo_b")
        await _add_run(connection, "run_1", "repo_a", "running")
        await _add_run(connection, "run_2", "repo_a", "succeeded")  # finished runs are not limited
        await _add_run(connection, "run_3", "repo_a", "failed")
        await _add_run(connection, "run_4", "repo_b", "queued")  # another repository's own run

    with pytest.raises(IntegrityError, match=r"UNIQUE constraint failed: runs\.repository_id"):
        async with migrated_database.writer.begin() as connection:
            await _add_run(connection, "run_5", "repo_a", "queued")


async def test_removing_a_repository_cascades_to_runs_steps_and_their_events(
    migrated_database: SqliteDatabase,
) -> None:
    async with migrated_database.writer.begin() as connection:
        for repository_id in ("repo_a", "repo_b"):
            await _add_repository(connection, repository_id)
            run_id = f"run_{repository_id}"
            await _add_run(connection, run_id, repository_id, "running")
            await connection.execute(
                insert(run_steps).values(run_id=run_id, position=0, name="list", status="running")
            )
            await _add_event(
                connection, f"progress:{run_id}", run_id=run_id, repository_id=repository_id
            )
            await _add_event(
                connection, f"added:{repository_id}", run_id=None, repository_id=repository_id
            )

    async with migrated_database.writer.begin() as connection:
        await connection.execute(text("DELETE FROM repositories WHERE id = 'repo_a'"))

    async with migrated_database.reader.connect() as connection:
        remaining = {
            table.name: (
                await connection.execute(select(func.count()).select_from(table))
            ).scalar_one()
            for table in (repositories, runs, run_steps)
        }
        kept_events = (
            (await connection.execute(select(run_events.c.dedupe_key).order_by(run_events.c.id)))
            .scalars()
            .all()
        )
    assert remaining == {"repositories": 1, "runs": 1, "run_steps": 1}
    # repository events hold the repository id as plain text, so they outlive the repository
    assert kept_events == ["added:repo_a", "progress:run_repo_b", "added:repo_b"]


async def test_event_ids_are_never_reused_after_deletes(
    migrated_database: SqliteDatabase,
) -> None:
    async with migrated_database.writer.begin() as connection:
        await _add_repository(connection, "repo_a")
        await _add_run(connection, "run_1", "repo_a", "running")
        first = await _add_event(connection, "k1", run_id="run_1", repository_id="repo_a")
        second = await _add_event(connection, "k2", run_id="run_1", repository_id="repo_a")

    async with migrated_database.writer.begin() as connection:
        await connection.execute(text("DELETE FROM runs WHERE id = 'run_1'"))  # takes its events
    async with migrated_database.writer.begin() as connection:
        third = await _add_event(connection, "k3", run_id=None, repository_id="repo_a")

    assert (first, second) == (1, 2)
    assert third == 3


async def test_removing_a_repository_cascades_to_its_code_map_view(
    migrated_database: SqliteDatabase,
) -> None:
    async with migrated_database.writer.begin() as connection:
        for repository_id in ("repo_a", "repo_b"):
            await _add_repository(connection, repository_id)
            await connection.execute(
                insert(code_map_views).values(
                    repository_id=repository_id, document='{"version":1}', updated_at=_AT
                )
            )

    async with migrated_database.writer.begin() as connection:
        await connection.execute(text("DELETE FROM repositories WHERE id = 'repo_a'"))

    async with migrated_database.reader.connect() as connection:
        kept = (await connection.execute(select(code_map_views.c.repository_id))).scalars().all()
    assert kept == ["repo_b"]


def _assert_active_run_index_enforced(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        # Non-active runs are not limited by the partial unique index; rollback keeps row counts.
        connection.execute(
            "INSERT INTO runs (id, repository_id, kind, status, created_at)"
            " VALUES ('run_extra_done', 'repo_a', 'derive', 'succeeded',"
            " '2026-10-28T09:00:00.000000Z')"
        )
        connection.rollback()
        with pytest.raises(
            sqlite3.IntegrityError, match=r"UNIQUE constraint failed: runs\.repository_id"
        ):
            connection.execute(
                "INSERT INTO runs (id, repository_id, kind, status, created_at)"
                " VALUES ('run_dup', 'repo_a', 'derive', 'queued', '2026-10-28T09:00:00.000000Z')"
            )


def test_migration_0011_upgrades_downgrades_and_upgrades_again_preserving_active_index(
    tmp_path: Path,
) -> None:
    path = tmp_path / "mage.sqlite3"
    config = _authoring_config(path)
    command.upgrade(config, "0010")
    at = "2026-10-28T09:00:00.000000Z"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO repositories (id, name, path, added_at) VALUES ('repo_a', 'a', '/a', ?)",
            (at,),
        )
        connection.execute(
            "INSERT INTO repositories (id, name, path, added_at) VALUES ('repo_b', 'b', '/b', ?)",
            (at,),
        )
        connection.execute(
            "INSERT INTO runs (id, repository_id, kind, status, created_at, trigger)"
            " VALUES ('run_active', 'repo_a', 'derive', 'running', ?, 'manual')",
            (at,),
        )
        connection.execute(
            "INSERT INTO runs (id, repository_id, kind, status, created_at, trigger)"
            " VALUES ('run_done', 'repo_a', 'derive', 'succeeded', ?, 'manual')",
            (at,),
        )
        connection.execute(
            "INSERT INTO runs (id, repository_id, kind, status, created_at, trigger)"
            " VALUES ('run_b', 'repo_b', 'derive', 'queued', ?, 'manual')",
            (at,),
        )
        connection.execute(
            "INSERT INTO run_steps (run_id, position, name, status)"
            " VALUES ('run_active', 0, 'system', 'succeeded')"
        )
        connection.commit()

    command.upgrade(config, "0011")
    assert current_revision(path) == "0011"
    assert {"request", "planned_steps"} <= _columns(path, "runs")
    assert {"inherited", "seed_version"} <= _columns(path, "run_steps")
    assert "ux_runs_active_per_repository" in _indexes(path)
    assert _count(path, "SELECT count(*) FROM runs") == 3
    assert _count(path, "SELECT count(*) FROM run_steps") == 1
    assert _differences_from_the_metadata(path) == []
    _assert_active_run_index_enforced(path)

    command.downgrade(config, "0010")
    assert current_revision(path) == "0010"
    assert {"request", "planned_steps"} & _columns(path, "runs") == set()
    assert {"inherited", "seed_version"} & _columns(path, "run_steps") == set()
    assert "ux_runs_active_per_repository" in _indexes(path)
    assert _count(path, "SELECT count(*) FROM runs") == 3
    assert _count(path, "SELECT count(*) FROM run_steps") == 1
    _assert_active_run_index_enforced(path)

    command.upgrade(config, "0011")
    assert current_revision(path) == "0011"
    assert {"request", "planned_steps"} <= _columns(path, "runs")
    assert {"inherited", "seed_version"} <= _columns(path, "run_steps")
    assert "ux_runs_active_per_repository" in _indexes(path)
    assert _count(path, "SELECT count(*) FROM runs") == 3
    assert _count(path, "SELECT count(*) FROM run_steps") == 1
    assert _differences_from_the_metadata(path) == []
    _assert_active_run_index_enforced(path)
