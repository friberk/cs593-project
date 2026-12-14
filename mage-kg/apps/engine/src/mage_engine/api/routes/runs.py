"""Runs: list them, cancel one."""

from typing import Annotated

from fastapi import APIRouter, Query
from mage_core import usecases
from mage_core.runs import RunNotCancellable, RunNotFound

from mage_engine.api.dependencies import Ports
from mage_engine.api.problems import problem_responses
from mage_engine.api.schemas import RunOut, run_out

router = APIRouter(tags=["runs"])


@router.get("/runs", operation_id="listRuns", responses=problem_responses())
async def list_runs(
    ports: Ports,
    repository_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunOut]:
    """Runs newest first, of one repository when `repository_id` is given."""
    return [
        run_out(run)
        for run in await usecases.list_runs(ports, repository_id=repository_id, limit=limit)
    ]


@router.post(
    "/runs/{run_id}/cancel",
    operation_id="cancelRun",
    status_code=202,
    responses=problem_responses(RunNotFound, RunNotCancellable),
)
async def cancel_run(run_id: str, ports: Ports) -> RunOut:
    """Records the run cancelled at once. A job of steps stops at its next progress report; a
    derivation is stopped with all its part jobs, and the request that waited for it, if any,
    starts."""
    return run_out(await usecases.cancel_run(ports, run_id))
