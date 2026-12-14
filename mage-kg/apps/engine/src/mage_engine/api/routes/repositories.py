"""`/api/repositories`: add, list, get and remove repositories, read in place."""

from fastapi import APIRouter, Response
from mage_core import usecases
from mage_core.browse import DirectoryUnreadable, NotADirectory, PathNotFound
from mage_core.repositories import FolderNotAllowed, RepositoryAlreadyAdded, RepositoryNotFound
from mage_core.viewstate import CodeMapViewTooLarge

from mage_engine.api.dependencies import Ports
from mage_engine.api.problems import problem_responses
from mage_engine.api.schemas import (
    AddRepositoryIn,
    CodeMapViewDocument,
    RepositoryOut,
    repository_out,
)

router = APIRouter(prefix="/repositories", tags=["repositories"])


@router.get("", operation_id="listRepositories")
async def list_repositories(ports: Ports) -> list[RepositoryOut]:
    """Every repository with its index and newest run. Viewing starts no index."""
    views = await usecases.list_repositories(ports)
    return [repository_out(view) for view in views]


@router.post(
    "",
    operation_id="addRepository",
    status_code=201,
    responses=problem_responses(
        DirectoryUnreadable,
        PathNotFound,
        NotADirectory,
        FolderNotAllowed,
        RepositoryAlreadyAdded,
    ),
)
async def add_repository(body: AddRepositoryIn, ports: Ports) -> RepositoryOut:
    """Adds the folder at `path`, read in place (any folder; git optional), starts watching it
    and asks for its first index."""
    return repository_out(await usecases.add_repository(ports, body.path))


@router.get(
    "/{repository_id}",
    operation_id="getRepository",
    responses=problem_responses(RepositoryNotFound),
)
async def get_repository(repository_id: str, ports: Ports) -> RepositoryOut:
    """The repository with its index and newest run. Viewing starts no index."""
    return repository_out(await usecases.get_repository(ports, repository_id))


@router.delete(
    "/{repository_id}",
    operation_id="removeRepository",
    status_code=204,
    responses=problem_responses(RepositoryNotFound),
)
async def remove_repository(repository_id: str, ports: Ports) -> None:
    """Stops watching and indexing the repository, cancels its runs, then forgets it, its history
    and its index. The folder on disk is never touched."""
    await usecases.remove_repository(ports, repository_id)


@router.get(
    "/{repository_id}/code-map-view",
    operation_id="getCodeMapView",
    response_model=CodeMapViewDocument,
    responses={
        204: {"description": "No view is saved for this repository."},
        **problem_responses(RepositoryNotFound),
    },
)
async def get_code_map_view(repository_id: str, ports: Ports) -> Response:
    """The repository's saved code map view, exactly as it was stored, or 204 when none is saved."""
    view = await usecases.code_map_view(ports, repository_id)
    if view is None:
        return Response(status_code=204)
    return Response(view.document, media_type="application/json")


@router.put(
    "/{repository_id}/code-map-view",
    operation_id="saveCodeMapView",
    status_code=204,
    responses=problem_responses(RepositoryNotFound, CodeMapViewTooLarge),
)
async def save_code_map_view(repository_id: str, body: CodeMapViewDocument, ports: Ports) -> None:
    """Replaces the repository's saved code map view. The engine checks the integer `version` and
    that the compact encoding is at most 1 MiB; the rest is the web client's own."""
    await usecases.save_code_map_view(ports, repository_id, body.model_dump(mode="json"))
