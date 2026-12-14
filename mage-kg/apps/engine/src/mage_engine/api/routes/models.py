"""`/api/repositories/{id}/derive` and `/model`: start "Derive models", and read the published
model and its views.

A derivation is a run of kind `derive` (watch it on `/api/runs` and the event stream; cancel it
there). A request made while one runs answers that run: it waits, and one more run starts when
the active one ends. The model is read, never started: 204 before any derivation published one.
The views are read too: they are rendered from the published model on every request, and so is
the trace of its specifications: the published trace file, walked from one node.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from mage_core import usecases
from mage_core.repositories import RepositoryNotFound, RepositoryNotIndexed
from mage_core.runs import DeriveRequest
from mage_core.sysml import ViewNotRendered
from mage_core.usecases.derive import (
    DeriveBaselineUnavailable,
    DeriveNoDrift,
    DeriveRequestInvalid,
)
from mage_core.usecases.trace import TraceNotFound
from mage_core.usecases.views import ModelNotPublished
from mage_infra.mcp import conformance_service
from mage_infra.mcp.schemas import ConformanceReportOutput

from mage_engine.api.dependencies import Ports
from mage_engine.api.problems import problem_responses
from mage_engine.api.schemas import (
    CheckConformanceIn,
    ModelOut,
    ModelViewItemOut,
    ModelViewOut,
    RunOut,
    StartDerive,
    TraceOut,
    model_out,
    model_view_items_out,
    model_view_out,
    run_out,
    trace_out,
)
from mage_engine.api.traces import model_trace

router = APIRouter(prefix="/repositories", tags=["models"])

ViewNameQuery = Annotated[str, Query(min_length=1, max_length=1024)]
TraceStartQuery = Annotated[str, Query(alias="from", min_length=1, max_length=1024)]


@router.post(
    "/{repository_id}/derive",
    operation_id="startDerive",
    status_code=202,
    response_model=RunOut,
    responses={
        204: {"description": "No drifted parts to refresh."},
        **problem_responses(
            RepositoryNotFound,
            RepositoryNotIndexed,
            DeriveRequestInvalid,
            DeriveBaselineUnavailable,
        ),
    },
)
async def start_derive(
    repository_id: str, ports: Ports, body: StartDerive | None = None
) -> RunOut | Response:
    """Starts "Derive models" and answers its run. While a derivation is active it answers that
    run instead, and one more starts once it has ended. Returns 204 when `scope="drifted"` finds
    nothing to refresh."""
    request = (
        None
        if body is None
        else DeriveRequest(
            until=body.until,
            include_views=body.include_views,
            no_resume=body.no_resume,
            no_cache=body.no_cache,
            scope=body.scope,
            parts=tuple(body.parts),
        )
    )
    try:
        run = await usecases.start_derive(ports, repository_id, request)
    except DeriveNoDrift:
        return Response(status_code=204)
    return run_out(run)


@router.get(
    "/{repository_id}/model",
    operation_id="getModel",
    response_model=ModelOut,
    responses={
        204: {"description": "No model is published for this repository yet."},
        **problem_responses(RepositoryNotFound),
    },
)
async def get_model(repository_id: str, ports: Ports) -> ModelOut | Response:
    """The latest published model: its version, whether the code has changed since (`stale`), the
    code it leaves unassigned, and its files as SysML text."""
    view = await usecases.published_model(ports, repository_id)
    if view is None:
        return Response(status_code=204)
    return model_out(view)


@router.get(
    "/{repository_id}/model/views",
    operation_id="listModelViews",
    response_model=list[ModelViewItemOut],
    responses={
        204: {"description": "No model is published for this repository yet."},
        **problem_responses(RepositoryNotFound),
    },
)
async def list_model_views(repository_id: str, ports: Ports) -> list[ModelViewItemOut] | Response:
    """The views of the latest published model, by qualified name."""
    names = await usecases.model_views(ports, repository_id)
    if names is None:
        return Response(status_code=204)
    return model_view_items_out(names)


@router.get(
    "/{repository_id}/model/view",
    operation_id="getModelView",
    responses=problem_responses(RepositoryNotFound, ModelNotPublished, ViewNotRendered),
)
async def get_model_view(repository_id: str, name: ViewNameQuery, ports: Ports) -> ModelViewOut:
    """One view of the latest published model, rendered as data. `name` is the view's qualified
    name (it holds `::`, so it is a query parameter). Each node carries the realization patterns
    of the model element it draws, so that a client can go from a drawn element to the code."""
    return model_view_out(await usecases.model_view(ports, repository_id, name))


@router.get(
    "/{repository_id}/model/trace",
    operation_id="getModelTrace",
    response_model=TraceOut,
    responses={
        204: {"description": "The published model has no trace (no specification pass ran)."},
        **problem_responses(RepositoryNotFound, ModelNotPublished, TraceNotFound),
    },
)
async def get_model_trace(
    repository_id: str,
    start: TraceStartQuery,
    direction: Literal["down", "up"],
    ports: Ports,
) -> TraceOut | Response:
    """The part of the published specifications' trace reached from `from`. `from` is a node's id
    or its name: a requirement's or an element's qualified name (it holds `::`, so it is a query
    parameter), `<path>#<symbol>` for a symbol of the code, or `<Module>.<name>`. Down follows a
    requirement to the properties that state it, the variables they read, the actions that write
    them, and the elements of the model and the code they are tied to; up follows a symbol back
    to the requirements that rest on it."""
    reached = await model_trace(ports, repository_id, start=start, direction=direction)
    if reached is None:
        return Response(status_code=204)
    return trace_out(reached)


@router.post(
    "/{repository_id}/conformance",
    operation_id="checkConformance",
    responses=problem_responses(RepositoryNotFound, ModelNotPublished),
)
async def check_conformance(
    repository_id: str,
    ports: Ports,
    body: CheckConformanceIn | None = None,
) -> ConformanceReportOutput:
    """Check working-tree code conformance against the repository's currently published model."""
    paths = None if body is None else body.paths
    return await conformance_service.check_conformance(ports, repository_id, paths=paths)
