"""`/api/repositories/{id}/…`: Rescan, and the code map by version label: the map, a node, a
search and an excerpt.

The views only read: viewing never starts an index. Each takes the version label the client
holds, and a label that is no longer current answers 409 `index-superseded` naming the current
one, so a client that caches by label never mixes two versions. Node ids are graphify's and may
hold any character, so they are query parameters.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Response
from mage_core import usecases
from mage_core.index.model import VersionLabel
from mage_core.repositories import RepositoryNotFound, RepositoryNotIndexed
from mage_core.usecases.codemap import IndexSuperseded, NodeNotFound
from mage_core.usecases.repositories import index_repository

from mage_engine.api.dependencies import Ports
from mage_engine.api.problems import problem_responses
from mage_engine.api.schemas import (
    CodeMapOut,
    CodeNodeOut,
    ExcerptOut,
    GraphNodeOut,
    code_map_out,
    code_node_out,
    excerpt_out,
    graph_node_out,
)

router = APIRouter(prefix="/repositories", tags=["codemap"])

VersionQuery = Annotated[str, Query(alias="version", min_length=1, max_length=128)]
NodeIdQuery = Annotated[str, Query(min_length=1, max_length=1024)]
_VIEW_PROBLEMS = (RepositoryNotFound, RepositoryNotIndexed, IndexSuperseded)


@router.post(
    "/{repository_id}/index",
    operation_id="indexRepository",
    status_code=202,
    response_class=Response,
    responses=problem_responses(RepositoryNotFound),
)
async def index(repository_id: str, ports: Ports) -> Response:
    """Asks for a fresh index of the repository (Rescan). Its end is announced as
    `repository.index_changed`."""
    await index_repository(ports, repository_id)
    return Response(status_code=202)


@router.get(
    "/{repository_id}/code-map",
    operation_id="getCodeMap",
    responses=problem_responses(*_VIEW_PROBLEMS),
)
async def get_code_map(repository_id: str, version: VersionQuery, ports: Ports) -> CodeMapOut:
    """The repository's code map of `version`."""
    return code_map_out(await usecases.code_map(ports, repository_id, VersionLabel(version)))


@router.get(
    "/{repository_id}/code-node",
    operation_id="getCodeNode",
    responses=problem_responses(*_VIEW_PROBLEMS, NodeNotFound),
)
async def get_code_node(
    repository_id: str, version: VersionQuery, node_id: NodeIdQuery, ports: Ports
) -> CodeNodeOut:
    """A node with what it contains and its relations either way."""
    details = await usecases.node_details(ports, repository_id, VersionLabel(version), node_id)
    return code_node_out(details)


@router.get(
    "/{repository_id}/code-search",
    operation_id="searchCodeNodes",
    responses=problem_responses(*_VIEW_PROBLEMS),
)
async def search_code_nodes(
    repository_id: str,
    version: VersionQuery,
    ports: Ports,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[GraphNodeOut]:
    """At most `limit` nodes whose label matches `q`, best first."""
    found = await usecases.search_nodes(ports, repository_id, VersionLabel(version), q, limit)
    return [graph_node_out(node) for node in found]


@router.get(
    "/{repository_id}/code-excerpt",
    operation_id="getCodeExcerpt",
    responses=problem_responses(*_VIEW_PROBLEMS, NodeNotFound),
)
async def get_code_excerpt(
    repository_id: str,
    version: VersionQuery,
    node_id: NodeIdQuery,
    ports: Ports,
    lines: Annotated[int, Query(ge=1, le=2000)] = 40,
) -> ExcerptOut:
    """At most `lines` lines of the node's file, from the node's line. Only a file the index
    kept is read."""
    found = await usecases.excerpt(
        ports, repository_id, VersionLabel(version), node_id, lines=lines
    )
    return excerpt_out(found)
