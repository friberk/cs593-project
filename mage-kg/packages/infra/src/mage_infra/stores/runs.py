"""The SQLite `RunStore`.

A run is one row of `runs` and one row of `run_steps` per declared step, read and written together.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, cast

from mage_core.repositories import RepositoryNotFound
from mage_core.runs import (
    DeriveRequest,
    DeriveScope,
    Run,
    RunAlreadyActive,
    RunAlreadyExists,
    RunError,
    RunId,
    RunNotFound,
    RunStatus,
    RunStep,
    StepStatus,
)
from sqlalchemy import ColumnElement, Row, delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from mage_infra.db.schema import run_steps, runs
from mage_infra.db.sqlite import SqliteDatabase, violated_foreign_key, violated_unique

_ACTIVE = [RunStatus.QUEUED.value, RunStatus.RUNNING.value]


def _error(row: Row[*tuple[Any, ...]]) -> RunError | None:
    return None if row.error_type is None else RunError(row.error_type, row.error_detail)


def _request(raw: Mapping[str, Any]) -> DeriveRequest:
    raw_scope = raw.get("scope")
    raw_parts = raw.get("parts")
    parts_seq = cast(Sequence[Any], raw_parts) if raw_parts is not None else ()
    return DeriveRequest(
        until=str(raw["until"]),
        include_views=bool(raw["include_views"]),
        no_resume=bool(raw["no_resume"]),
        no_cache=bool(raw["no_cache"]),
        scope=cast(DeriveScope, "full" if raw_scope is None else str(raw_scope)),
        parts=tuple(str(part) for part in parts_seq),
    )


def _step(row: Row[*tuple[Any, ...]]) -> RunStep:
    return RunStep(
        name=row.name,
        status=StepStatus(row.status),
        done=row.done,
        total=row.total,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error=_error(row),
        inherited=bool(row.inherited),
        seed_version=row.seed_version,
    )


def _run(row: Row[*tuple[Any, ...]], steps: Sequence[RunStep]) -> Run:
    return Run(
        id=row.id,
        repository_id=row.repository_id,
        kind=row.kind,
        status=RunStatus(row.status),
        steps=tuple(steps),
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error=_error(row),
        trigger=row.trigger,
        request=_request(row.request),
    )


def _run_values(run: Run) -> dict[str, Any]:
    """Every column of the run's own row but its id."""
    return {
        "repository_id": run.repository_id,
        "kind": run.kind,
        "status": run.status.value,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "trigger": run.trigger,
        "request": {
            "until": run.request.until,
            "include_views": run.request.include_views,
            "no_resume": run.request.no_resume,
            "no_cache": run.request.no_cache,
            "scope": run.request.scope,
            "parts": list(run.request.parts),
        },
        "planned_steps": list(run.planned_steps),
        "error_type": None if run.error is None else run.error.type,
        "error_detail": None if run.error is None else run.error.detail,
    }


def _step_values(run: Run) -> list[dict[str, Any]]:
    return [
        {
            "run_id": run.id,
            "position": position,
            "name": step.name,
            "status": step.status.value,
            "done": step.done,
            "total": step.total,
            "started_at": step.started_at,
            "finished_at": step.finished_at,
            "error_type": None if step.error is None else step.error.type,
            "error_detail": None if step.error is None else step.error.detail,
            "inherited": step.inherited,
            "seed_version": step.seed_version,
        }
        for position, step in enumerate(run.steps)
    ]


async def _steps_by_run(
    connection: AsyncConnection, run_ids: Sequence[RunId]
) -> dict[RunId, list[RunStep]]:
    result = await connection.execute(
        select(run_steps)
        .where(run_steps.c.run_id.in_(run_ids))
        .order_by(run_steps.c.run_id, run_steps.c.position)
    )
    steps: dict[RunId, list[RunStep]] = defaultdict(list)
    for row in result:
        steps[row.run_id].append(_step(row))
    return steps


class SqliteRunStore:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    async def add(self, run: Run) -> None:
        async with self._database.writer.begin() as connection:
            try:
                await connection.execute(insert(runs).values(id=run.id, **_run_values(run)))
            except IntegrityError as error:
                if violated_unique(error, "runs.repository_id"):
                    # The partial index: another run is active, and the read that names it is in
                    # the same write transaction, so it is still the active one.
                    active = await connection.scalar(
                        select(runs.c.id).where(
                            runs.c.repository_id == run.repository_id, runs.c.status.in_(_ACTIVE)
                        )
                    )
                    assert active is not None  # the index tripped, so some run holds it
                    raise RunAlreadyActive(run.repository_id, active) from error
                if violated_unique(error, "runs.id"):
                    raise RunAlreadyExists(run.id) from error
                if violated_foreign_key(error):  # the repository was removed in between
                    raise RepositoryNotFound(run.repository_id) from error
                raise
            if run.steps:
                await connection.execute(insert(run_steps), _step_values(run))

    async def get(self, run_id: RunId) -> Run | None:
        found = await self._where(runs.c.id == run_id)
        return found[0] if found else None

    async def list_all(self, *, repository_id: str | None = None, limit: int = 50) -> list[Run]:
        condition = None if repository_id is None else runs.c.repository_id == repository_id
        return await self._where(condition, newest_first=True, limit=limit)

    async def active(self) -> list[Run]:
        return await self._where(runs.c.status.in_(_ACTIVE))

    async def latest_succeeded(self, repository_id: str) -> Run | None:
        found = await self._where(
            (runs.c.repository_id == repository_id) & (runs.c.status == RunStatus.SUCCEEDED.value),
            newest_first=True,
            limit=1,
        )
        return found[0] if found else None

    async def save(self, run: Run) -> None:
        async with self._database.writer.begin() as connection:
            result = await connection.execute(
                update(runs).where(runs.c.id == run.id).values(**_run_values(run))
            )
            if result.rowcount == 0:
                raise RunNotFound(run.id)
            await connection.execute(delete(run_steps).where(run_steps.c.run_id == run.id))
            if run.steps:
                await connection.execute(insert(run_steps), _step_values(run))

    async def _where(
        self,
        condition: ColumnElement[bool] | None,
        *,
        newest_first: bool = False,
        limit: int | None = None,
    ) -> list[Run]:
        query = select(runs)
        if condition is not None:
            query = query.where(condition)
        order = (
            (runs.c.created_at.desc(), runs.c.id.desc())
            if newest_first
            else (runs.c.created_at, runs.c.id)
        )
        query = query.order_by(*order).limit(limit)
        async with self._database.reader.connect() as connection:
            rows = (await connection.execute(query)).all()
            steps = await _steps_by_run(connection, [row.id for row in rows])
        return [_run(row, steps[row.id]) for row in rows]
