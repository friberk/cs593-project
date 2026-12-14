"""The engine's tables, as SQLAlchemy Core.

This is the schema Alembic's `compare_metadata` checks the migrations against; the migrations are
hand-written and never import this module. Times are ISO 8601 UTC text (`UtcDateTime`), so they sort
as text and round-trip to the microsecond.

Removing a repository cascades in SQLite to its runs, steps and their events, and to its code map
view. `run_events.repository_id` is plain text, so `repository.added` and `repository.removed`
events outlive the repository they name.
"""

from datetime import UTC, datetime
from typing import override

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Dialect,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    false,
    text,
)
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """A timezone-aware `datetime`, stored as `2026-10-28T09:00:00.123456Z`.

    Any offset is accepted and converted to UTC; a naive datetime is refused, because its zone is
    unknown.
    """

    impl = Text
    cache_ok = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(f"a naive datetime has no zone, so it cannot be stored: {value!r}")
        return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value)


metadata = MetaData()

repositories = Table(
    "repositories",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("path", Text, nullable=False, unique=True),
    Column("added_at", UtcDateTime, nullable=False),
)

runs = Table(
    "runs",
    metadata,
    Column("id", Text, primary_key=True),
    Column(
        "repository_id",
        Text,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("kind", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Column("started_at", UtcDateTime),
    Column("finished_at", UtcDateTime),
    Column("error_type", Text),
    Column("error_detail", Text),
    Column("trigger", Text),
    Column(
        "request",
        JSON,
        nullable=False,
        server_default=text(
            '\'{"until": "views", "include_views": true, "no_resume": false, "no_cache": false}\''
        ),
    ),
    Column(
        "planned_steps",
        JSON,
        nullable=False,
        server_default=text(
            '\'["system", "structure", "behavior", "verification", "requirements", '
            '"specification", "verdicts", "views"]\''
        ),
    ),
    Index("ix_runs_repository_id", "repository_id"),
    # At most one active run per repository.
    Index(
        "ux_runs_active_per_repository",
        "repository_id",
        unique=True,
        sqlite_where=text("status IN ('queued', 'running')"),
    ),
)

run_steps = Table(
    "run_steps",
    metadata,
    Column(
        "run_id",
        Text,
        ForeignKey("runs.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("position", Integer, primary_key=True),
    Column("name", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("done", Integer),
    Column("total", Integer),
    Column("started_at", UtcDateTime),
    Column("finished_at", UtcDateTime),
    Column("error_type", Text),
    Column("error_detail", Text),
    Column("inherited", Boolean, nullable=False, server_default=false()),
    Column("seed_version", Text, nullable=True),
)

run_events = Table(
    "run_events",
    metadata,
    # AUTOINCREMENT: an id is never reused, even after the rows holding the newest ids are deleted.
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", Text, ForeignKey("runs.id", ondelete="CASCADE")),
    Column("repository_id", Text, nullable=False),
    Column("type", Text, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Column("dedupe_key", Text, nullable=False, unique=True),
    Index("ix_run_events_run_id", "run_id"),
    sqlite_autoincrement=True,
)

code_map_views = Table(
    "code_map_views",
    metadata,
    # One saved code map view per repository, removed with it.
    Column(
        "repository_id",
        Text,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # The compact JSON text, exactly as the route serves it.
    Column("document", Text, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)
