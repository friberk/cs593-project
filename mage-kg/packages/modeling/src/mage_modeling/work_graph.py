"""Pure code-graph context and intra-part call-slice queries for `mage-work` tools.

No IO. Unlike user-facing `mage` MCP queries (which default to `"INFERRED"`), work-tool queries
default `min_confidence="all"` so agents always see every relation the derivation gates enforce.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal, cast

from mage_core.index.graph import (
    CodeGraph,
    GraphNode,
    GraphRelation,
    LoadedGraph,
    NodeKind,
    node_extents,
)

from mage_modeling.specs.names import symbol_token

CALL_RELATIONS: frozenset[str] = frozenset({"calls", "indirect_call"})
_EXIT_KINDS: frozenset[str] = frozenset({"return", "throw", "catch", "end"})

type ConfidenceFilter = Literal["all", "EXTRACTED", "INFERRED", "AMBIGUOUS"]
type ContextDirection = Literal["in", "out", "both"]
type EdgeDirection = Literal["in", "out"]
type WorkQueryStatus = Literal["ok", "not_found", "ambiguous_candidates"]

_CONFIDENCE_RANK: dict[str, int] = {
    "EXTRACTED": 3,
    "INFERRED": 2,
    "AMBIGUOUS": 1,
}
_MIN_CONFIDENCE_RANK: dict[ConfidenceFilter, int] = {
    "all": 0,
    "AMBIGUOUS": 1,
    "INFERRED": 2,
    "EXTRACTED": 3,
}


@dataclass(frozen=True)
class WorkGraphNode:
    node_id: str
    kind: NodeKind
    label: str
    file: str | None
    line: int | None
    depth: int = 0


@dataclass(frozen=True)
class WorkGraphEdge:
    source_id: str
    target_id: str
    relation: str
    direction: EdgeDirection
    confidence: str | None
    confidence_score: float | None
    source_location: str | None


@dataclass(frozen=True)
class WorkGraphContext:
    status: WorkQueryStatus
    target: str
    direction: ContextDirection
    depth: int
    min_confidence: ConfidenceFilter
    candidates: tuple[WorkGraphNode, ...] = ()
    root: WorkGraphNode | None = None
    nodes: tuple[WorkGraphNode, ...] = ()
    edges: tuple[WorkGraphEdge, ...] = ()
    truncated: bool = False
    omitted_count: int = 0
    depth_capped: bool = False
    hidden_edges: int = 0


@dataclass(frozen=True)
class SymbolExitInfo:
    line: int
    description: str


@dataclass(frozen=True)
class SliceNode:
    node_id: str
    kind: NodeKind
    label: str
    file: str | None
    line: int | None
    depth: int
    exits: tuple[SymbolExitInfo, ...] = ()


@dataclass(frozen=True)
class SliceEdge:
    source_id: str
    target_id: str
    relation: str
    depth: int
    confidence: str | None
    confidence_score: float | None
    source_location: str | None


@dataclass(frozen=True)
class OutwardCrossing:
    source_id: str
    source_file: str | None
    source_symbol: str
    target_id: str
    target_file: str | None
    target_symbol: str
    target_part: str | None
    relation: str
    depth: int
    confidence: str | None
    confidence_score: float | None
    source_location: str | None


@dataclass(frozen=True)
class CallSlice:
    status: WorkQueryStatus
    entry_symbol: str
    max_depth: int
    min_confidence: ConfidenceFilter
    candidates: tuple[WorkGraphNode, ...] = ()
    entry: SliceNode | None = None
    internal_helpers: tuple[SliceNode, ...] = ()
    edges: tuple[SliceEdge, ...] = ()
    outward_crossings: tuple[OutwardCrossing, ...] = ()
    truncated: bool = False
    omitted_count: int = 0
    depth_capped: bool = False
    hidden_edges: int = 0


def normalize_confidence(level: str) -> ConfidenceFilter:
    """Normalize a work-tool confidence filter (`all`, `EXTRACTED`, `INFERRED`, `AMBIGUOUS`)."""
    upper = level.strip().upper()
    if upper == "ALL":
        return "all"
    if upper in ("EXTRACTED", "INFERRED", "AMBIGUOUS"):
        return cast("ConfidenceFilter", upper)
    raise ValueError(f"Unsupported confidence threshold: {level!r}")


def _edge_confidence_rank(confidence: str | None) -> int:
    if confidence is None:
        return 1
    return _CONFIDENCE_RANK.get(confidence.upper(), 1)


def _passes_confidence(confidence: str | None, min_rank: int) -> bool:
    if min_rank == 0:
        return True
    return _edge_confidence_rank(confidence) >= min_rank


def _normalize_path(raw: str) -> str:
    cleaned = raw.strip().removeprefix("./").lstrip("/")
    return PurePosixPath(cleaned).as_posix() if cleaned else ""


def _symbol_matches(node: GraphNode, symbol: str) -> bool:
    return (
        node.id == symbol
        or node.label == symbol
        or symbol_token(node.label) == symbol_token(symbol)
    )


def _node_order_key(node: GraphNode) -> tuple[str, int, str, str]:
    return (node.file or "", node.line if node.line is not None else -1, node.label, node.id)


def _sorted_nodes(nodes: Sequence[GraphNode]) -> list[GraphNode]:
    return sorted(nodes, key=_node_order_key)


def _resolve_in_nodes(target: str, nodes: Sequence[GraphNode]) -> list[GraphNode]:
    cleaned = target.strip()
    if not cleaned:
        return []
    exact_id = [n for n in nodes if n.id == cleaned]
    if exact_id:
        return exact_id

    if "#" in cleaned:
        path_part, sym_part = cleaned.split("#", 1)
        path_norm = _normalize_path(path_part)
        non_file = [
            n
            for n in nodes
            if n.file == path_norm and n.kind != "file" and _symbol_matches(n, sym_part)
        ]
        if non_file:
            return _sorted_nodes(non_file)
        file_nodes = [
            n
            for n in nodes
            if n.file == path_norm
            and n.kind == "file"
            and (n.label == sym_part or PurePosixPath(path_norm).name == sym_part)
        ]
        return _sorted_nodes(file_nodes)

    path_norm = _normalize_path(cleaned)
    exact_file = [n for n in nodes if n.kind == "file" and n.file == path_norm]
    if exact_file:
        return _sorted_nodes(exact_file)
    in_file = [n for n in nodes if n.file == path_norm]
    if in_file:
        return _sorted_nodes(in_file)

    tok = symbol_token(cleaned)
    tiers: tuple[list[GraphNode], ...] = (
        [n for n in nodes if n.kind != "file" and n.label == cleaned],
        [n for n in nodes if n.kind != "file" and symbol_token(n.label) == tok],
        [n for n in nodes if n.kind != "file" and symbol_token(n.label).rsplit(".", 1)[-1] == tok],
        [
            n
            for n in nodes
            if n.kind == "file" and n.file is not None and PurePosixPath(n.file).name == path_norm
        ],
    )
    for tier in tiers:
        if tier:
            return _sorted_nodes(tier)
    return []


def _to_work_node(node: GraphNode, depth: int = 0) -> WorkGraphNode:
    return WorkGraphNode(
        node_id=node.id,
        kind=node.kind,
        label=node.label,
        file=node.file,
        line=node.line,
        depth=depth,
    )


def _relation_identity(
    rel: GraphRelation,
) -> tuple[str, str, str, str | None, str | None, float | None]:
    return (
        rel.source,
        rel.target,
        rel.relation,
        rel.source_location,
        rel.confidence,
        rel.confidence_score,
    )


def _hidden_edge_key(rel: GraphRelation) -> tuple[str, str, str, str | None]:
    return (rel.source, rel.target, rel.relation, rel.source_location)


def _incident_relations(
    graph: LoadedGraph, node_id: str, direction: ContextDirection
) -> list[tuple[GraphRelation, GraphNode, EdgeDirection]]:
    out_rels, in_rels = graph.detailed_relations(node_id)
    items: list[tuple[GraphRelation, GraphNode, EdgeDirection]] = []
    if direction in ("out", "both"):
        items.extend((rel, neighbor, "out") for rel, neighbor in out_rels)
    if direction in ("in", "both"):
        items.extend((rel, neighbor, "in") for rel, neighbor in in_rels)
    return items


def _edge_sort_key(edge: WorkGraphEdge) -> tuple[str, str, str, str, str, str, float]:
    return (
        edge.direction,
        edge.relation,
        edge.source_id,
        edge.target_id,
        edge.source_location or "",
        edge.confidence or "",
        edge.confidence_score if edge.confidence_score is not None else -1.0,
    )


def work_graph_context(
    graph: LoadedGraph,
    target: str,
    *,
    direction: ContextDirection = "both",
    depth: int = 1,
    min_confidence: ConfidenceFilter = "all",
    max_nodes: int = 80,
    max_edges: int = 200,
) -> WorkGraphContext:
    """Walk a bounded BFS neighborhood around `target` across all graph relations."""
    if direction not in ("in", "out", "both"):
        raise ValueError(f"direction must be 'in', 'out', or 'both', got {direction!r}")
    if not 1 <= depth <= 3:
        raise ValueError(f"depth must be between 1 and 3, got {depth}")
    if max_nodes < 1:
        raise ValueError(f"max_nodes must be >= 1, got {max_nodes}")
    if max_edges < 0:
        raise ValueError(f"max_edges must be >= 0, got {max_edges}")

    threshold = normalize_confidence(min_confidence)
    min_rank = _MIN_CONFIDENCE_RANK[threshold]

    matches = _resolve_in_nodes(target, list(graph.nodes))
    if not matches:
        return WorkGraphContext(
            status="not_found",
            target=target,
            direction=direction,
            depth=depth,
            min_confidence=threshold,
        )
    if len(matches) > 1:
        return WorkGraphContext(
            status="ambiguous_candidates",
            target=target,
            direction=direction,
            depth=depth,
            min_confidence=threshold,
            candidates=tuple(_to_work_node(n) for n in matches),
        )

    origin = matches[0]
    seen: set[str] = {origin.id}
    depths: dict[str, int] = {origin.id: 0}
    nodes_by_id: dict[str, GraphNode] = {origin.id: origin}
    frontier: list[GraphNode] = [origin]

    seen_rel_ids: set[tuple[str, str, str, str | None, str | None, float | None]] = set()
    hidden_edges_set: set[tuple[str, str, str, str | None]] = set()
    kept_edges: list[WorkGraphEdge] = []
    omitted_node_ids: set[str] = set()
    omitted_edges = 0
    truncated = False
    depth_capped = False

    for current_depth in range(depth):
        if not frontier:
            break
        frontier.sort(key=_node_order_key)
        candidates: list[WorkGraphEdge] = []
        new_neighbors: dict[str, GraphNode] = {}
        for current in frontier:
            for rel, neighbor, edge_dir in _incident_relations(graph, current.id, direction):
                if not _passes_confidence(rel.confidence, min_rank):
                    hidden_edges_set.add(_hidden_edge_key(rel))
                    continue
                rel_key = _relation_identity(rel)
                if rel_key in seen_rel_ids:
                    continue
                seen_rel_ids.add(rel_key)
                candidates.append(
                    WorkGraphEdge(
                        source_id=rel.source,
                        target_id=rel.target,
                        relation=rel.relation,
                        direction=edge_dir,
                        confidence=rel.confidence,
                        confidence_score=rel.confidence_score,
                        source_location=rel.source_location,
                    )
                )
                if neighbor.id not in seen and neighbor.id not in new_neighbors:
                    new_neighbors[neighbor.id] = neighbor

        next_frontier: list[GraphNode] = []
        for neighbor in _sorted_nodes(list(new_neighbors.values())):
            if len(seen) < max_nodes:
                seen.add(neighbor.id)
                depths[neighbor.id] = current_depth + 1
                nodes_by_id[neighbor.id] = neighbor
                next_frontier.append(neighbor)
            else:
                truncated = True
                omitted_node_ids.add(neighbor.id)

        level_edges = sorted(
            (e for e in candidates if e.source_id in seen and e.target_id in seen),
            key=_edge_sort_key,
        )
        for edge in level_edges:
            if len(kept_edges) < max_edges:
                kept_edges.append(edge)
            else:
                truncated = True
                omitted_edges += 1

        frontier = next_frontier

    if frontier:
        for current in frontier:
            for rel, neighbor, _ in _incident_relations(graph, current.id, direction):
                if not _passes_confidence(rel.confidence, min_rank):
                    continue
                if neighbor.id not in seen or _relation_identity(rel) not in seen_rel_ids:
                    depth_capped = True
                    break
            if depth_capped:
                break

    ordered_nodes = tuple(
        _to_work_node(node, depths[node.id])
        for node in sorted(nodes_by_id.values(), key=lambda n: (depths[n.id], *_node_order_key(n)))
    )
    kept_edges.sort(key=_edge_sort_key)
    return WorkGraphContext(
        status="ok",
        target=target,
        direction=direction,
        depth=depth,
        min_confidence=threshold,
        root=_to_work_node(origin, 0),
        nodes=ordered_nodes,
        edges=tuple(kept_edges),
        truncated=truncated,
        omitted_count=len(omitted_node_ids) + omitted_edges,
        depth_capped=depth_capped,
        hidden_edges=len(hidden_edges_set),
    )


def _slice_edge_key(edge: SliceEdge) -> tuple[int, str, str, str, str, str, float]:
    return (
        edge.depth,
        edge.source_id,
        edge.target_id,
        edge.relation,
        edge.source_location or "",
        edge.confidence or "",
        edge.confidence_score if edge.confidence_score is not None else -1.0,
    )


def _crossing_sort_key(c: OutwardCrossing) -> tuple[int, str, str, str, str, str, str]:
    return (
        c.depth,
        c.source_id,
        c.target_file or "",
        c.target_symbol,
        c.target_id,
        c.relation,
        c.source_location or "",
    )


def _exits_for_node(
    node: GraphNode,
    file_exits: Mapping[str, Sequence[tuple[str, int, str]]] | None,
    extents: Mapping[str, tuple[int, int]],
) -> tuple[SymbolExitInfo, ...]:
    if not file_exits or node.file is None:
        return ()
    entries = file_exits.get(node.file)
    if not entries:
        return ()
    node_tok = symbol_token(node.label)
    node_short = node_tok.rsplit(".", 1)[-1]
    extent = extents.get(node.id)
    matched: set[tuple[int, str]] = set()
    for sym, line, desc in entries:
        sym_tok = symbol_token(sym)
        if sym == node.label or sym_tok in (node_tok, node_short):
            matched.add((line, desc))
        elif sym in _EXIT_KINDS and extent is not None and extent[0] <= line < extent[1]:
            text = f"{sym}: {desc}" if desc else sym
            matched.add((line, text))
    return tuple(SymbolExitInfo(line=line, description=desc) for line, desc in sorted(matched))


def work_call_slice(
    graph: LoadedGraph,
    part_files: frozenset[str],
    entry_symbol: str,
    *,
    max_depth: int = 4,
    min_confidence: ConfidenceFilter = "all",
    max_nodes: int = 80,
    max_edges: int = 200,
    part_of_file: Mapping[str, str] | None = None,
    file_exits: Mapping[str, Sequence[tuple[str, int, str]]] | None = None,
) -> CallSlice:
    """Traverse call relations (`calls`, `indirect_call`) inside `part_files`, stopping at the
    part boundary and recording outward crossings plus optional AST/regex exits."""
    if not 1 <= max_depth <= 6:
        raise ValueError(f"max_depth must be between 1 and 6, got {max_depth}")
    if max_nodes < 1:
        raise ValueError(f"max_nodes must be >= 1, got {max_nodes}")
    if max_edges < 0:
        raise ValueError(f"max_edges must be >= 0, got {max_edges}")

    threshold = normalize_confidence(min_confidence)
    min_rank = _MIN_CONFIDENCE_RANK[threshold]

    all_nodes = list(graph.nodes)
    in_part_nodes = [n for n in all_nodes if n.file in part_files]
    matches = _resolve_in_nodes(entry_symbol, in_part_nodes) or _resolve_in_nodes(
        entry_symbol, all_nodes
    )
    if not matches:
        return CallSlice(
            status="not_found",
            entry_symbol=entry_symbol,
            max_depth=max_depth,
            min_confidence=threshold,
        )
    if len(matches) > 1:
        return CallSlice(
            status="ambiguous_candidates",
            entry_symbol=entry_symbol,
            max_depth=max_depth,
            min_confidence=threshold,
            candidates=tuple(_to_work_node(n) for n in matches),
        )

    entry = matches[0]
    seen: set[str] = {entry.id}
    depths: dict[str, int] = {entry.id: 0}
    internal_nodes: dict[str, GraphNode] = {entry.id: entry}
    frontier: list[GraphNode] = [entry] if entry.file in part_files else []

    seen_rel_ids: set[tuple[str, str, str, str | None, str | None, float | None]] = set()
    hidden_edges_set: set[tuple[str, str, str, str | None]] = set()
    kept_edges: list[SliceEdge] = []
    outward_crossings: list[OutwardCrossing] = []
    omitted_node_ids: set[str] = set()
    omitted_edges = 0
    truncated = False
    depth_capped = False

    def total_edges() -> int:
        return len(kept_edges) + len(outward_crossings)

    for current_depth in range(max_depth):
        if not frontier:
            break
        frontier.sort(key=_node_order_key)
        internal_candidates: list[SliceEdge] = []
        boundary_candidates: list[OutwardCrossing] = []
        new_neighbors: dict[str, GraphNode] = {}

        for current in frontier:
            out_rels, _ = graph.detailed_relations(current.id)
            for rel, neighbor in out_rels:
                if rel.relation not in CALL_RELATIONS:
                    continue
                if not _passes_confidence(rel.confidence, min_rank):
                    hidden_edges_set.add(_hidden_edge_key(rel))
                    continue
                rel_key = _relation_identity(rel)
                if rel_key in seen_rel_ids:
                    continue
                seen_rel_ids.add(rel_key)

                if neighbor.file in part_files:
                    internal_candidates.append(
                        SliceEdge(
                            source_id=rel.source,
                            target_id=rel.target,
                            relation=rel.relation,
                            depth=current_depth + 1,
                            confidence=rel.confidence,
                            confidence_score=rel.confidence_score,
                            source_location=rel.source_location,
                        )
                    )
                    if neighbor.id not in seen and neighbor.id not in new_neighbors:
                        new_neighbors[neighbor.id] = neighbor
                else:
                    target_part = (
                        part_of_file.get(neighbor.file)
                        if part_of_file is not None and neighbor.file is not None
                        else None
                    )
                    boundary_candidates.append(
                        OutwardCrossing(
                            source_id=current.id,
                            source_file=current.file,
                            source_symbol=current.label,
                            target_id=neighbor.id,
                            target_file=neighbor.file,
                            target_symbol=neighbor.label,
                            target_part=target_part,
                            relation=rel.relation,
                            depth=current_depth + 1,
                            confidence=rel.confidence,
                            confidence_score=rel.confidence_score,
                            source_location=rel.source_location,
                        )
                    )

        next_frontier: list[GraphNode] = []
        for neighbor in _sorted_nodes(list(new_neighbors.values())):
            if len(seen) < max_nodes:
                seen.add(neighbor.id)
                depths[neighbor.id] = current_depth + 1
                internal_nodes[neighbor.id] = neighbor
                next_frontier.append(neighbor)
            else:
                truncated = True
                omitted_node_ids.add(neighbor.id)

        for edge in sorted(
            (e for e in internal_candidates if e.source_id in seen and e.target_id in seen),
            key=_slice_edge_key,
        ):
            if total_edges() < max_edges:
                kept_edges.append(edge)
            else:
                truncated = True
                omitted_edges += 1

        for crossing in sorted(boundary_candidates, key=_crossing_sort_key):
            if total_edges() < max_edges:
                outward_crossings.append(crossing)
            else:
                truncated = True
                omitted_edges += 1

        frontier = next_frontier

    if frontier:
        for current in frontier:
            out_rels, _ = graph.detailed_relations(current.id)
            for rel, neighbor in out_rels:
                if rel.relation not in CALL_RELATIONS:
                    continue
                if not _passes_confidence(rel.confidence, min_rank):
                    continue
                if neighbor.file not in part_files or neighbor.id not in seen:
                    depth_capped = True
                    break
            if depth_capped:
                break

    extents = node_extents(CodeGraph(tuple(graph.nodes), graph.relations)) if file_exits else {}
    entry_slice = SliceNode(
        node_id=entry.id,
        kind=entry.kind,
        label=entry.label,
        file=entry.file,
        line=entry.line,
        depth=0,
        exits=_exits_for_node(entry, file_exits, extents),
    )
    helpers = tuple(
        SliceNode(
            node_id=node.id,
            kind=node.kind,
            label=node.label,
            file=node.file,
            line=node.line,
            depth=depths[node.id],
            exits=_exits_for_node(node, file_exits, extents),
        )
        for node in sorted(
            (n for n in internal_nodes.values() if n.id != entry.id),
            key=lambda n: (depths[n.id], *_node_order_key(n)),
        )
    )
    kept_edges.sort(key=_slice_edge_key)
    outward_crossings.sort(key=_crossing_sort_key)

    return CallSlice(
        status="ok",
        entry_symbol=entry_symbol,
        max_depth=max_depth,
        min_confidence=threshold,
        entry=entry_slice,
        internal_helpers=helpers,
        edges=tuple(kept_edges),
        outward_crossings=tuple(outward_crossings),
        truncated=truncated,
        omitted_count=len(omitted_node_ids) + omitted_edges,
        depth_capped=depth_capped,
        hidden_edges=len(hidden_edges_set),
    )


def _format_node_loc(file: str | None, line: int | None) -> str:
    if file is None:
        return "external"
    return f"{file}:{line}" if line is not None else file


def _format_candidates(header: str, candidates: Sequence[WorkGraphNode]) -> str:
    lines = [header]
    for candidate in candidates:
        loc = _format_node_loc(candidate.file, candidate.line)
        lines.append(f"- {candidate.label} ({candidate.kind}, {loc}) [id={candidate.node_id}]")
    return "\n".join(lines)


def _format_provenance(
    confidence: str | None, confidence_score: float | None, source_location: str | None
) -> str:
    parts: list[str] = []
    if confidence is not None:
        if confidence_score is not None:
            parts.append(f"{confidence} {confidence_score:.2f}")
        else:
            parts.append(confidence)
    else:
        parts.append("untyped confidence")
    if source_location:
        parts.append(f"@ {source_location}")
    return f" [{', '.join(parts)}]" if parts else ""


def _append_footer(
    lines: list[str],
    *,
    hidden_edges: int,
    truncated: bool,
    omitted_count: int,
    depth_capped: bool,
    depth_limit: int,
) -> None:
    if hidden_edges:
        lines.append(f"Hidden by confidence filter: {hidden_edges} edge(s).")
    if truncated:
        lines.append(f"Truncated: omitted {omitted_count} item(s).")
    if depth_capped:
        lines.append(f"Depth cap reached ({depth_limit}): further relations exist beyond it.")


def render_graph_context(context: WorkGraphContext) -> str:
    """Render `WorkGraphContext` into compact plain text for `mage-work` tools."""
    if context.status == "not_found":
        return f"No graph node matched {context.target!r}."
    if context.status == "ambiguous_candidates":
        return _format_candidates(
            f"Target {context.target!r} matched multiple graph nodes:", context.candidates
        )
    assert context.root is not None
    nodes_by_id = {node.node_id: node for node in context.nodes}
    root_loc = _format_node_loc(context.root.file, context.root.line)
    lines = [
        f"Graph context for {context.root.label} ({context.root.kind}, {root_loc}) "
        f"[direction={context.direction}, depth={context.depth}, "
        f"min_confidence={context.min_confidence}]:"
    ]
    if not context.edges:
        lines.append("Edges: none.")
    else:
        lines.append("Edges:")
        for edge in context.edges:
            src = nodes_by_id.get(edge.source_id)
            dst = nodes_by_id.get(edge.target_id)
            src_txt = (
                f"{src.label} ({_format_node_loc(src.file, src.line)})" if src else edge.source_id
            )
            dst_txt = (
                f"{dst.label} ({_format_node_loc(dst.file, dst.line)})" if dst else edge.target_id
            )
            prov = _format_provenance(edge.confidence, edge.confidence_score, edge.source_location)
            lines.append(f"- [{edge.direction}] {src_txt} --{edge.relation}--> {dst_txt}{prov}")
    _append_footer(
        lines,
        hidden_edges=context.hidden_edges,
        truncated=context.truncated,
        omitted_count=context.omitted_count,
        depth_capped=context.depth_capped,
        depth_limit=context.depth,
    )
    return "\n".join(lines)


def render_call_slice(call_slice: CallSlice) -> str:
    """Render `CallSlice` into compact plain text for `mage-work` tools."""
    if call_slice.status == "not_found":
        return f"No graph node matched entry symbol {call_slice.entry_symbol!r}."
    if call_slice.status == "ambiguous_candidates":
        return _format_candidates(
            f"Entry symbol {call_slice.entry_symbol!r} matched multiple graph nodes:",
            call_slice.candidates,
        )
    assert call_slice.entry is not None
    entry = call_slice.entry
    lines = [
        f"Call slice from {entry.label} ({_format_node_loc(entry.file, entry.line)}) "
        f"[max_depth={call_slice.max_depth}, min_confidence={call_slice.min_confidence}]:"
    ]
    if entry.exits:
        lines.append("Entry exits:")
        for ex in entry.exits:
            lines.append(f"  - line {ex.line}: {ex.description}")
    if call_slice.internal_helpers:
        lines.append("Internal helpers:")
        for helper in call_slice.internal_helpers:
            lines.append(
                f"- [depth {helper.depth}] {helper.label} "
                f"({_format_node_loc(helper.file, helper.line)})"
            )
            for ex in helper.exits:
                lines.append(f"  - line {ex.line}: {ex.description}")
    else:
        lines.append("Internal helpers: none.")

    nodes_by_id = {entry.node_id: entry, **{h.node_id: h for h in call_slice.internal_helpers}}
    if call_slice.edges:
        lines.append("Internal calls:")
        for edge in call_slice.edges:
            src = nodes_by_id.get(edge.source_id)
            dst = nodes_by_id.get(edge.target_id)
            src_txt = src.label if src else edge.source_id
            dst_txt = dst.label if dst else edge.target_id
            prov = _format_provenance(edge.confidence, edge.confidence_score, edge.source_location)
            lines.append(f"- [depth {edge.depth}] {src_txt} --{edge.relation}--> {dst_txt}{prov}")

    if call_slice.outward_crossings:
        lines.append("Outward crossings (part boundary):")
        for crossing in call_slice.outward_crossings:
            dst_loc = _format_node_loc(crossing.target_file, None)
            part_txt = crossing.target_part or "unowned"
            prov = _format_provenance(
                crossing.confidence, crossing.confidence_score, crossing.source_location
            )
            lines.append(
                f"- [depth {crossing.depth}] {crossing.source_symbol} "
                f"--{crossing.relation}--> {crossing.target_symbol} "
                f"({dst_loc}, part={part_txt}){prov}"
            )
    else:
        lines.append("Outward crossings (part boundary): none.")

    _append_footer(
        lines,
        hidden_edges=call_slice.hidden_edges,
        truncated=call_slice.truncated,
        omitted_count=call_slice.omitted_count,
        depth_capped=call_slice.depth_capped,
        depth_limit=call_slice.max_depth,
    )
    return "\n".join(lines)
