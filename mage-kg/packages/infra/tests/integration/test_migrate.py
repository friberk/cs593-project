import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from textwrap import dedent

import pytest
from mage_infra.db.migrate import (
    SCRIPT_LOCATION,
    MigrationError,
    MigrationResult,
    current_revision,
    head_revision,
    upgrade_database,
)

FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

HEAD = head_revision()
"""The package's own head: the revision the tests below upgrade to before a pending one is added."""

PENDING = "9999"
"""A revision the tests add after the package's own head."""


def _fixed_clock() -> datetime:
    return FIXED_NOW


def _revision(revision_id: str, down: str, upgrade_body: str) -> str:
    body = "\n".join(f"    {line}" for line in dedent(upgrade_body).strip().splitlines())
    return (
        "from alembic import op\n\n"
        f'revision = "{revision_id}"\n'
        f'down_revision = "{down}"\n'
        "branch_labels = None\n"
        "depends_on = None\n\n\n"
        f"def upgrade() -> None:\n{body}\n\n\n"
        "def downgrade() -> None:\n    pass\n"
    )


def _scripts_with(folder: Path, revisions: dict[str, str]) -> str:
    """A script directory holding the package's env, template and revisions plus `revisions`."""
    source = Path(SCRIPT_LOCATION)
    (folder / "versions").mkdir(parents=True)
    for name in ("env.py", "script.py.mako"):
        shutil.copy(source / name, folder / name)
    for revision in (source / "versions").glob("[0-9]*.py"):
        shutil.copy(revision, folder / "versions")
    for name, text in revisions.items():
        (folder / "versions" / name).write_text(text)
    return str(folder)


def _tables(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {name for (name,) in rows}


def _widgets() -> dict[str, str]:
    return {
        f"{PENDING}_widgets.py": _revision(PENDING, HEAD, 'op.execute("CREATE TABLE widget (id)")')
    }


def test_head_revision_adds_run_derive_request() -> None:
    assert head_revision() == "0011"


def test_fresh_database_is_migrated_to_head_without_a_backup(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"

    result = upgrade_database(database, backups)

    assert result == MigrationResult(from_revision=None, to_revision=HEAD, backup=None)
    assert current_revision(database) == HEAD
    assert not backups.exists() or list(backups.iterdir()) == []


def test_second_upgrade_is_a_no_op(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)

    result = upgrade_database(database, backups)

    assert result == MigrationResult(from_revision=HEAD, to_revision=HEAD, backup=None)
    assert not backups.exists() or list(backups.iterdir()) == []


def test_pending_migration_backs_up_first(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(tmp_path / "scripts", _widgets())

    result = upgrade_database(database, backups, script_location=scripts, clock=_fixed_clock)

    expected_backup = backups / f"mage-20260102T030405Z-{HEAD}.sqlite3"
    assert result == MigrationResult(
        from_revision=HEAD, to_revision=PENDING, backup=expected_backup
    )
    assert current_revision(database) == PENDING
    assert current_revision(expected_backup) == HEAD
    assert "widget" not in _tables(expected_backup)


def test_failed_migration_raises_and_keeps_the_original_and_the_backup(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(
        tmp_path / "scripts",
        {
            f"{PENDING}_broken.py": _revision(
                PENDING,
                HEAD,
                """
                op.execute("CREATE TABLE half_done (id)")
                op.execute("INSERT INTO no_such_table VALUES (1)")
                """,
            )
        },
    )

    with pytest.raises(MigrationError):
        upgrade_database(database, backups, script_location=scripts, clock=_fixed_clock)

    assert current_revision(database) == HEAD
    assert "half_done" not in _tables(database)
    assert (backups / f"mage-20260102T030405Z-{HEAD}.sqlite3").exists()


def test_foreign_key_violation_after_upgrade_raises_and_rolls_back(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(
        tmp_path / "scripts",
        {
            f"{PENDING}_orphans.py": _revision(
                PENDING,
                HEAD,
                """
                op.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
                op.execute(
                    "CREATE TABLE child (parent_id INTEGER REFERENCES parent (id))"
                )
                op.execute("INSERT INTO child VALUES (42)")
                """,
            )
        },
    )

    with pytest.raises(MigrationError, match="foreign key"):
        upgrade_database(database, backups, script_location=scripts)

    assert current_revision(database) == HEAD


def test_unreadable_file_raises_migration_error(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    database.write_bytes(b"this is not a sqlite database" * 100)

    with pytest.raises(MigrationError) as raised:
        upgrade_database(database, tmp_path / "backups")

    assert raised.value.__cause__ is not None


def test_paths_with_a_space_and_percent(tmp_path: Path) -> None:
    folder = tmp_path / "Application Support 100%25 mage"
    database = folder / "data" / "mage.sqlite3"
    database.parent.mkdir(parents=True)
    backups = folder / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(folder / "scripts 50%", _widgets())

    result = upgrade_database(database, backups, script_location=scripts, clock=_fixed_clock)

    assert result.to_revision == PENDING
    assert result.backup == backups / f"mage-20260102T030405Z-{HEAD}.sqlite3"
    assert current_revision(database) == PENDING


def test_any_error_in_a_revision_is_a_migration_error(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(
        tmp_path / "scripts",
        {
            f"{PENDING}_value_error.py": _revision(
                PENDING,
                HEAD,
                """
                op.execute("CREATE TABLE half_done (id)")
                raise ValueError("revision bug")
                """,
            )
        },
    )

    with pytest.raises(MigrationError) as raised:
        upgrade_database(database, backups, script_location=scripts)

    assert isinstance(raised.value.__cause__, ValueError)
    assert current_revision(database) == HEAD
    assert "half_done" not in _tables(database)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("def upgrade(:\n", id="syntax-error"),
        pytest.param("import no_such_module_for_mage\n", id="missing-import"),
    ],
)
def test_a_broken_revision_file_is_a_migration_error(tmp_path: Path, source: str) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(tmp_path / "scripts", {f"{PENDING}_broken.py": source})

    with pytest.raises(MigrationError):
        upgrade_database(database, backups, script_location=scripts)

    assert current_revision(database) == HEAD


def test_a_backup_never_overwrites_an_existing_one(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(tmp_path / "scripts", _widgets())
    first = upgrade_database(database, backups, script_location=scripts, clock=_fixed_clock)
    assert first.backup is not None
    shutil.copy(first.backup, database)  # back to HEAD, so the same upgrade is pending again

    second = upgrade_database(database, backups, script_location=scripts, clock=_fixed_clock)

    assert first.backup == backups / f"mage-20260102T030405Z-{HEAD}.sqlite3"
    assert second.backup == backups / f"mage-20260102T030405Z-{HEAD}-1.sqlite3"
    assert sorted(path.name for path in backups.iterdir()) == [
        f"mage-20260102T030405Z-{HEAD}-1.sqlite3",
        f"mage-20260102T030405Z-{HEAD}.sqlite3",
    ]


def test_migrations_run_with_foreign_keys_off(tmp_path: Path) -> None:
    database = tmp_path / "mage.sqlite3"
    backups = tmp_path / "backups"
    upgrade_database(database, backups)
    scripts = _scripts_with(
        tmp_path / "scripts",
        {
            f"{PENDING}_probe.py": _revision(
                PENDING,
                HEAD,
                """
                state = op.get_bind().exec_driver_sql("PRAGMA foreign_keys").scalar_one()
                op.execute(f"CREATE TABLE fk_state AS SELECT {state} AS enabled")
                """,
            )
        },
    )

    upgrade_database(database, backups, script_location=scripts)

    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT enabled FROM fk_state").fetchone() == (0,)
