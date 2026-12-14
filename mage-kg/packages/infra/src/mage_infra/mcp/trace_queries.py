"""Shared trace query facade for both the engine HTTP routes and `mage` MCP `trace`.

Captures and pins a single `PublishedModel` snapshot per query (never calling `models.current()` a
second time), delegates core specification trace walks (`model_trace`), extended traceability walks
(`traceability_walk`, including legacy `crosses-stated` filtering via pinned `ModelFacts`), and
call-only bounded frontier BFS walks (`call_walk`)."""

from collections.abc import Callable, Sequence

from mage_core.index.graph import GraphNode, LoadedGraph
from mage_core.modelstore import PublishedModel
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.sysml import ModelFacts
from mage_core.usecases import AppPorts, published_trace_text
from mage_core.usecases.trace import TraceNotFound
from mage_core.usecases.views import ModelNotPublished
from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs.names import symbol_token
from mage_modeling.specs.trace import (
    CallDirection,
    CallWalkResult,
    ConfidenceLevel,
    Direction,
    Trace,
    TraceabilityDirection,
    trace_from_json,
    walk,
    walk_calls,
    walk_traceability,
)


async def _resolve_published(
    ports: AppPorts,
    repository_id: RepositoryId,
    published: PublishedModel | None,
) -> PublishedModel:
    if published is not None:
        return published
    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    current = await ports.models.current(repository_id)
    if current is None:
        raise ModelNotPublished(repository_id)
    return current


async def model_trace(
    ports: AppPorts,
    repository_id: RepositoryId,
    *,
    start: str,
    direction: Direction,
    published: PublishedModel | None = None,
) -> Trace | None:
    """The part of the published model's trace reached from `start` (a node id, or a requirement's
    or element's qualified name, `<path>#<symbol>`, `<Module>.<name>`), or `None` when the
    published version has no trace. Uses a single pinned `PublishedModel` snapshot.
    Raises `RepositoryNotFound`, `ModelNotPublished` and `TraceNotFound`."""
    pinned = await _resolve_published(ports, repository_id, published)
    text = await published_trace_text(ports, repository_id, published=pinned)
    if text is None:
        return None
    reached = walk(trace_from_json(text), start, direction)
    if not reached.nodes:
        raise TraceNotFound(repository_id, start)
    return reached


async def traceability_walk(
    ports: AppPorts,
    repository_id: RepositoryId,
    *,
    start: str,
    direction: TraceabilityDirection = "both",
    published: PublishedModel | None = None,
    facts: ModelFacts | None = None,
) -> Trace | None:
    """Extended traceability walk across all 13 relations (`states-not-specified`, `crosses-symbol`,
    `crosses-file`, `crosses-stated`, `answers`, `free-choice`, and the core 7 relations).

    Uses a single pinned `PublishedModel` snapshot, loading `ModelFacts` from `pinned.documents`
    when needed to filter legacy `crosses-stated` edges lacking `pair` metadata. Returns `None`
    when the published version has no trace; raises `RepositoryNotFound`, `ModelNotPublished`,
    and `TraceNotFound`."""
    pinned = await _resolve_published(ports, repository_id, published)
    text = await published_trace_text(ports, repository_id, published=pinned)
    if text is None:
        return None
    parsed = trace_from_json(text)
    resolved_facts = facts
    if resolved_facts is None and any(
        e.relation == "crosses-stated" and e.pair is None for e in parsed.edges
    ):
        resolved_facts = await ports.sysml.facts(pinned.documents)
    reached = walk_traceability(parsed, start, direction, facts=resolved_facts)
    if not reached.nodes:
        raise TraceNotFound(repository_id, start)
    return reached


def resolve_call_starts(loaded_graph: LoadedGraph, start: str) -> tuple[str, ...]:
    """Resolve `start` (a node id, `<path>#<symbol>`, `<path>`, or symbol name) into sorted
    graph node ids present in `loaded_graph`."""
    if loaded_graph.node(start) is not None:
        return (start,)
    if "#" in start:
        path, symbol = start.split("#", 1)
        matches = [
            node
            for node in loaded_graph.nodes
            if node.file == path and (symbol_token(node.label) == symbol or node.label == symbol)
        ]
    else:
        file_symbols = [
            node for node in loaded_graph.nodes if node.file == start and node.kind != "file"
        ]
        if file_symbols:
            matches = file_symbols
        else:
            file_nodes = [node for node in loaded_graph.nodes if node.file == start]
            matches = file_nodes or [
                node
                for node in loaded_graph.nodes
                if symbol_token(node.label) == start or node.label == start
            ]
    matches.sort(key=lambda n: (n.file or "", n.line if n.line is not None else -1, n.label, n.id))
    return tuple(node.id for node in matches)


def _part_owner_lookup(facts: ModelFacts) -> Callable[[GraphNode], tuple[str, ...]]:
    part_defs = tuple(
        (element.qualified_name, element.realizations)
        for element in facts.elements
        if element.kind == "part def" and element.realizations
    )
    cache: dict[str, tuple[str, ...]] = {}

    def owners(node: GraphNode) -> tuple[str, ...]:
        if node.file is None:
            return ()
        cached = cache.get(node.file)
        if cached is not None:
            return cached
        found: list[str] = []
        for qname, patterns in part_defs:
            for pattern in patterns:
                try:
                    if matched(pattern, [node.file]):
                        found.append(qname)
                        break
                except PatternError:
                    continue
        result = tuple(sorted(set(found)))
        cache[node.file] = result
        return result

    return owners


async def call_walk(
    ports: AppPorts,
    repository_id: RepositoryId,
    *,
    start_ids: Sequence[str],
    direction: CallDirection,
    max_depth: int = 3,
    min_confidence: ConfidenceLevel = "INFERRED",
    max_nodes: int = 200,
    max_edges: int = 500,
    loaded_graph: LoadedGraph | None = None,
    published: PublishedModel | None = None,
    facts: ModelFacts | None = None,
) -> CallWalkResult | None:
    """Bounded frontier BFS over call relations (`calls`, `indirect_call`) using `loaded_graph`
    (or the repository's live `GraphSnapshot` when `loaded_graph` is omitted), attaching owning
    SysML parts from `facts` or `published` when available. Returns `None` when no graph snapshot
    is loaded; raises `RepositoryNotFound`."""
    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    graph = loaded_graph
    if graph is None:
        snap = await ports.graphs.snapshot(repository_id)
        if snap is None:
            return None
        graph = snap.loaded_graph
    resolved_facts = facts
    if resolved_facts is None:
        pinned = published if published is not None else await ports.models.current(repository_id)
        if pinned is not None:
            resolved_facts = await ports.sysml.facts(pinned.documents)
    owner_fn = _part_owner_lookup(resolved_facts) if resolved_facts is not None else None
    return walk_calls(
        graph,
        start_ids,
        direction,
        max_depth=max_depth,
        min_confidence=min_confidence,
        max_nodes=max_nodes,
        max_edges=max_edges,
        part_owner_fn=owner_fn,
    )
