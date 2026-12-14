"""The code map's views, by repository and version label: the map itself, a node, a search and an
excerpt. They read only: viewing never starts an index.

Each serves the repository's current graph, and only for the version label asked: a label that
is no longer current is `IndexSuperseded` (naming the current one), so a client keyed by the
label never mixes two versions. A repository whose graph is not loaded is `RepositoryNotIndexed`.
"""

from dataclasses import dataclass
from typing import Literal

from mage_core.errors import DomainError
from mage_core.index.excerpt import Excerpt, FileUnreadable
from mage_core.index.graph import CodeMap, GraphNode, NodeDetails
from mage_core.index.model import VersionLabel
from mage_core.repositories import (
    Repository,
    RepositoryId,
    RepositoryNotFound,
    RepositoryNotIndexed,
)
from mage_core.usecases.ports import AppPorts

EXCERPT_LINES = 40
"""How many lines an excerpt holds unless asked for another number."""


@dataclass(eq=False)
class IndexSuperseded(DomainError):
    repository_id: RepositoryId
    asked: VersionLabel
    current: VersionLabel


@dataclass(eq=False)
class NodeNotFound(DomainError):
    """`unknown`: the graph has no such node; `no-source`: it has, but no file the index kept
    holds it (an external, a file the walk left out, a file gone since)."""

    repository_id: RepositoryId
    node_id: str
    reason: Literal["unknown", "no-source"]


async def code_map(ports: AppPorts, repository_id: RepositoryId, version: VersionLabel) -> CodeMap:
    """The repository's code map of `version`. Raises `RepositoryNotFound`,
    `RepositoryNotIndexed` and `IndexSuperseded`."""
    await _repository(ports, repository_id)
    found = await ports.graphs.code_map(repository_id)
    if found is None:
        raise RepositoryNotIndexed(repository_id)
    if found.version_label != version:
        raise IndexSuperseded(repository_id, version, found.version_label)
    return found


async def node_details(
    ports: AppPorts, repository_id: RepositoryId, version: VersionLabel, node_id: str
) -> NodeDetails:
    """The node with what it contains and its relations either way. Raises what `code_map`
    raises, and `NodeNotFound` (`unknown`)."""
    await _current(ports, repository_id, version)
    details = await ports.graphs.node(repository_id, node_id)
    await _current(ports, repository_id, version)  # the graph was not replaced meanwhile
    if details is None:
        raise NodeNotFound(repository_id, node_id, "unknown")
    return details


async def search_nodes(
    ports: AppPorts, repository_id: RepositoryId, version: VersionLabel, text: str, limit: int
) -> tuple[GraphNode, ...]:
    """At most `limit` nodes whose label matches `text`, best first (graphify's scoring). Raises
    what `code_map` raises."""
    await _current(ports, repository_id, version)
    found = await ports.graphs.search(repository_id, text, limit=limit)
    await _current(ports, repository_id, version)
    return found


async def excerpt(
    ports: AppPorts,
    repository_id: RepositoryId,
    version: VersionLabel,
    node_id: str,
    *,
    lines: int = EXCERPT_LINES,
) -> Excerpt:
    """At most `lines` lines of the node's file, from the node's line (a file's from its first).

    Only a file the index of `version` kept is read, through `FileReader`, which refuses a path
    that leaves the repository's folder: a file the walk left out (a `.env`) is never read.
    Raises what `node_details` raises, and `NodeNotFound` (`no-source`) for a node with no such
    file, or whose file can no longer be read."""
    repository = await _current(ports, repository_id, version)
    node = (await node_details(ports, repository_id, version, node_id)).node
    index = await ports.indexes.get(repository_id)
    if index is None:
        raise RepositoryNotIndexed(repository_id)
    if index.version_label != version:
        raise IndexSuperseded(repository_id, version, index.version_label)
    if node.file is None or node.file not in index.kept:
        raise NodeNotFound(repository_id, node_id, "no-source")
    try:
        text = await ports.files.read_text(repository.path, node.file)
    except FileUnreadable:
        raise NodeNotFound(repository_id, node_id, "no-source") from None
    start = node.line or 1
    shown = text.splitlines(keepends=True)[start - 1 : start - 1 + lines]
    return Excerpt(node.file, start, "".join(shown))


async def _repository(ports: AppPorts, repository_id: RepositoryId) -> Repository:
    repository = await ports.repositories.get(repository_id)
    if repository is None:
        raise RepositoryNotFound(repository_id)
    return repository


async def _current(
    ports: AppPorts, repository_id: RepositoryId, version: VersionLabel
) -> Repository:
    """The repository, once its loaded graph is of `version`."""
    repository = await _repository(ports, repository_id)
    current = await ports.graphs.version(repository_id)
    if current is None:
        raise RepositoryNotIndexed(repository_id)
    if current != version:
        raise IndexSuperseded(repository_id, version, current)
    return repository
