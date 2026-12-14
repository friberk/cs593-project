"""Pure bidirectional code <-> model projections (`inspect_code_projection`,
`inspect_model_projection`). No IO."""

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from mage_core.index.graph import CodeGraph, GraphNode, LoadedGraph, NodeKind, node_extents
from mage_core.specs import SpecFile
from mage_core.sysml import (
    Case,
    DirectedFeature,
    ElementKind,
    Joining,
    ModelElement,
    ModelFacts,
    SysmlDocument,
)

from mage_modeling.documents import is_document
from mage_modeling.findings import INITIAL, Findings, ModelFindingsReport
from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs.holds import occurrences
from mage_modeling.specs.names import short_name, symbol_token
from mage_modeling.specs.published import published_verdicts
from mage_modeling.specs.tags import SpecTags, read_tags
from mage_modeling.specs.trace import Trace
from mage_modeling.specs.verdicts import Verdict
from mage_modeling.ties import parts_with_pieces

CALL_RELATIONS: frozenset[str] = frozenset({"calls", "indirect_call"})

type ConfidenceLevel = Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"]
type SourceFileStatus = Literal["verified", "source_changed", "source_unavailable"]
type SourceMatchStatus = Literal[
    "exact", "ambiguous", "document", "source_changed", "source_unavailable"
]
type ProjectionStatus = Literal["ok", "not_found", "ambiguous_candidates"]
type ModelGraphStatus = Literal["ok", "unavailable", "no_model"]
type TraceStatus = Literal["ok", "not_yet_published"]
type RealizationsStatus = Literal["ok", "unavailable"]

_CONFIDENCE_RANK: dict[str, int] = {
    "EXTRACTED": 3,
    "INFERRED": 2,
    "AMBIGUOUS": 1,
}


def normalize_confidence(level: str) -> ConfidenceLevel:
    """Normalize a confidence threshold (`EXTRACTED`, `INFERRED`, `AMBIGUOUS`, or `all`)."""
    upper = level.strip().upper()
    if upper == "ALL":
        return "AMBIGUOUS"
    if upper == "EXTRACTED":
        return "EXTRACTED"
    if upper == "INFERRED":
        return "INFERRED"
    if upper == "AMBIGUOUS":
        return "AMBIGUOUS"
    raise ValueError(f"Unsupported confidence threshold: {level!r}")


def _edge_confidence_rank(confidence: str | None) -> int:
    if confidence is None:
        return 2  # legacy graphs without provenance pass default INFERRED gate
    return _CONFIDENCE_RANK.get(confidence.upper(), 2)


# --- shared projection records -----------------------------------------------------------------


@dataclass(frozen=True)
class CodeCandidate:
    node_id: str
    kind: NodeKind
    label: str
    file: str | None
    line: int | None


@dataclass(frozen=True)
class CodeNeighbor:
    node_id: str
    kind: NodeKind
    label: str
    file: str | None
    line: int | None
    depth: int
    source_id: str
    target_id: str
    relation: str
    confidence: str | None
    confidence_score: float | None
    source_location: str | None


@dataclass(frozen=True)
class DirectSymbolTie:
    tie_kind: Literal[
        "way_in",
        "exit",
        "exit_not_modelled",
        "code",
        "one_at_a_time",
        "test_outcome",
        "spec_exit_not_modelled",
        "source",
    ]
    owner: str
    path: str
    symbol: str
    quote: str | None = None
    line: int | None = None
    step: str | None = None
    reason: str | None = None
    match: SourceMatchStatus | None = None
    spec_element: str | None = None


@dataclass(frozen=True)
class RealizationOwner:
    qualified_name: str
    kind: ElementKind
    document: str
    matched_patterns: tuple[str, ...]


@dataclass(frozen=True)
class LinkedAction:
    qualified_name: str
    kind: ElementKind
    document: str
    via: str


@dataclass(frozen=True)
class LinkedRequirement:
    qualified_name: str
    kind: ElementKind
    document: str
    doc: str | None
    link_kind: str


@dataclass(frozen=True)
class LinkedVerificationCase:
    qualified_name: str
    document: str
    subject: str | None
    verifies: tuple[str, ...]
    link_kind: str


@dataclass(frozen=True)
class LinkedSpecification:
    module: str
    path: str
    document: str
    about: tuple[str, ...]


@dataclass(frozen=True)
class CounterexampleSummary:
    step_count: int
    actions: tuple[str, ...]


@dataclass(frozen=True)
class LinkedVerdict:
    part: str
    module: str
    config: str
    property: str
    scenario: str
    assumptions: tuple[str, ...]
    result: Literal["holds", "violated", "unchecked"]
    states: int
    deadline: float | None
    counterexample: CounterexampleSummary | None


@dataclass(frozen=True)
class SourceExcerpt:
    path: str
    status: SourceFileStatus
    start_line: int | None
    end_line: int | None
    text: str | None


@dataclass(frozen=True)
class CodeProjection:
    status: ProjectionStatus
    target: str
    candidates: tuple[CodeCandidate, ...] = ()
    live_version: str | None = None
    live_node: CodeCandidate | None = None
    callers: tuple[CodeNeighbor, ...] = ()
    callees: tuple[CodeNeighbor, ...] = ()
    ambiguous_edges_hidden: int = 0
    stale: bool | None = None
    model_code_version: str | None = None
    model_graph_status: ModelGraphStatus = "no_model"
    frozen_node: CodeCandidate | None = None
    direct_symbol_ties: tuple[DirectSymbolTie, ...] = ()
    file_realization_owners: tuple[RealizationOwner, ...] = ()
    actions: tuple[LinkedAction, ...] = ()
    requirements: tuple[LinkedRequirement, ...] = ()
    verification_cases: tuple[LinkedVerificationCase, ...] = ()
    specifications: tuple[LinkedSpecification, ...] = ()
    verdicts: tuple[LinkedVerdict, ...] = ()
    source_excerpt: SourceExcerpt | None = None


# --- model projection records ------------------------------------------------------------------


@dataclass(frozen=True)
class ModelCandidate:
    qualified_name: str
    kind: str
    document: str
    is_definition: bool
    conjugated: bool = False
    module: str | None = None


@dataclass(frozen=True)
class PortInfo:
    port: str
    definition: str
    conjugated: bool
    display_type: str


@dataclass(frozen=True)
class RealizationFiles:
    status: RealizationsStatus
    patterns: tuple[str, ...]
    all_files: tuple[str, ...] = ()
    own_files: tuple[str, ...] = ()
    overlapping_children: tuple[tuple[str, tuple[str, ...]], ...] = ()
    code_files: tuple[str, ...] = ()
    test_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class BackingCrossingEdge:
    relation: Literal["crosses-symbol", "crosses-file", "crosses-stated"]
    sender: str
    receiver: str
    joining: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ModelProjection:
    status: ProjectionStatus
    query: str
    candidates: tuple[ModelCandidate, ...] = ()
    element: ModelCandidate | None = None
    doc: str | None = None
    is_definition: bool | None = None
    conjugated: bool = False
    port_typing: PortInfo | None = None
    owned_ports: tuple[PortInfo, ...] = ()
    directed_features: tuple[DirectedFeature, ...] = ()
    realizations: RealizationFiles = RealizationFiles("unavailable", ())
    symbol_ties: tuple[DirectSymbolTie, ...] = ()
    crossings: tuple[BackingCrossingEdge, ...] = ()
    trace_status: TraceStatus = "not_yet_published"
    joinings: tuple[Joining, ...] = ()
    specifications: tuple[LinkedSpecification, ...] = ()
    verdicts: tuple[LinkedVerdict, ...] = ()
    findings: ModelFindingsReport | None = None
    source_excerpts: tuple[SourceExcerpt, ...] = ()
    stale: bool | None = None
    live_version: str | None = None
    model_code_version: str | None = None


# --- inspect_code_projection -------------------------------------------------------------------


def inspect_code_projection(
    target: str,
    live_graph: LoadedGraph | None,
    *,
    live_version: str | None = None,
    frozen_graph: LoadedGraph | None = None,
    model_code_version: str | None = None,
    facts: ModelFacts | None = None,
    documents: Sequence[SysmlDocument] = (),
    spec_files: Sequence[SpecFile] = (),
    spec_tags: Mapping[str, SpecTags] | None = None,
    verdicts: Sequence[Verdict] | None = None,
    texts: Mapping[str, str] | None = None,
    source_statuses: Mapping[str, SourceFileStatus] | None = None,
    frozen_code: frozenset[str] = frozenset(),
    frozen_tests: frozenset[str] = frozenset(),
    depth: int = 1,
    min_confidence: str = "INFERRED",
    include_source: bool = False,
) -> CodeProjection:
    """Resolve a code target and project live-index call neighbors separately from
    frozen-graph model ties, realization owners, SysML links, and TLC verdicts."""
    if not 1 <= depth <= 3:
        raise ValueError(f"depth must be between 1 and 3, got {depth}")
    threshold = normalize_confidence(min_confidence)
    stale = (
        live_version != model_code_version
        if live_version is not None and model_code_version is not None
        else None
    )
    active_graph = live_graph or frozen_graph
    if active_graph is None:
        return CodeProjection(
            status="not_found",
            target=target,
            live_version=live_version,
            stale=stale,
            model_code_version=model_code_version,
            model_graph_status="no_model" if facts is None else "unavailable",
        )

    matches = _resolve_code_target(target, active_graph)
    if not matches:
        return CodeProjection(
            status="not_found",
            target=target,
            live_version=live_version,
            stale=stale,
            model_code_version=model_code_version,
            model_graph_status=_model_graph_status(facts, frozen_graph),
        )
    if len(matches) > 1:
        return CodeProjection(
            status="ambiguous_candidates",
            target=target,
            candidates=tuple(_code_candidate(node) for node in matches),
            live_version=live_version,
            stale=stale,
            model_code_version=model_code_version,
            model_graph_status=_model_graph_status(facts, frozen_graph),
        )

    node = matches[0]
    live_candidate = _code_candidate(node) if live_graph is not None else None
    callers, callees, hidden_ambiguous = (
        _walk_call_neighbors(live_graph, node.id, depth, threshold)
        if live_graph is not None
        else ((), (), 0)
    )
    excerpt = _node_excerpt(node, active_graph, texts, source_statuses) if include_source else None

    graph_status = _model_graph_status(facts, frozen_graph)
    if facts is None or frozen_graph is None:
        return CodeProjection(
            status="ok",
            target=target,
            live_version=live_version,
            live_node=live_candidate,
            callers=callers,
            callees=callees,
            ambiguous_edges_hidden=hidden_ambiguous,
            stale=stale,
            model_code_version=model_code_version,
            model_graph_status=graph_status,
            source_excerpt=excerpt,
        )

    frozen_match = _match_in_frozen(node, frozen_graph)
    frozen_candidate = _code_candidate(frozen_match) if frozen_match is not None else None
    merged_tags = _collect_spec_tags(spec_tags, spec_files, facts)
    all_verdicts = _collect_verdicts(verdicts, documents, spec_files)

    if frozen_match is None:
        return CodeProjection(
            status="ok",
            target=target,
            live_version=live_version,
            live_node=live_candidate,
            callers=callers,
            callees=callees,
            ambiguous_edges_hidden=hidden_ambiguous,
            stale=stale,
            model_code_version=model_code_version,
            model_graph_status=graph_status,
            frozen_node=None,
            source_excerpt=excerpt,
        )

    return _join_frozen_model(
        target=target,
        live_version=live_version,
        live_node=live_candidate,
        callers=callers,
        callees=callees,
        ambiguous_edges_hidden=hidden_ambiguous,
        stale=stale,
        model_code_version=model_code_version,
        frozen_graph=frozen_graph,
        frozen_node=frozen_match,
        frozen_candidate=frozen_candidate,
        facts=facts,
        tags_by_module=merged_tags,
        verdicts=all_verdicts,
        texts=texts,
        source_statuses=source_statuses,
        frozen_code=frozen_code,
        frozen_tests=frozen_tests,
        excerpt=excerpt,
    )


def _model_graph_status(
    facts: ModelFacts | None, frozen_graph: LoadedGraph | None
) -> ModelGraphStatus:
    if facts is None:
        return "no_model"
    if frozen_graph is None:
        return "unavailable"
    return "ok"


def _code_candidate(node: GraphNode) -> CodeCandidate:
    return CodeCandidate(
        node_id=node.id,
        kind=node.kind,
        label=node.label,
        file=node.file,
        line=node.line,
    )


def _resolve_code_target(target: str, graph: LoadedGraph) -> list[GraphNode]:
    nodes = list(graph.nodes)
    cleaned = target.strip()
    exact_id = [n for n in nodes if n.id == cleaned]
    if exact_id:
        return exact_id

    if "#" in cleaned:
        path_part, sym_part = cleaned.split("#", 1)
        path_norm = path_part.removeprefix("./")
        non_file = [
            n
            for n in nodes
            if n.file == path_norm and n.kind != "file" and _symbol_matches(n, sym_part)
        ]
        if non_file:
            return _sort_candidates(non_file)
        file_nodes = [
            n
            for n in nodes
            if n.file == path_norm
            and n.kind == "file"
            and (n.label == sym_part or PurePosixPath(path_norm).name == sym_part)
        ]
        return _sort_candidates(file_nodes)

    path_norm = cleaned.removeprefix("./")
    exact_file = [n for n in nodes if n.kind == "file" and n.file == path_norm]
    if exact_file:
        return _sort_candidates(exact_file)
    in_file = [n for n in nodes if n.file == path_norm]
    if in_file:
        return _sort_candidates(in_file)

    tok = symbol_token(cleaned)
    tiers: list[list[GraphNode]] = [
        [n for n in nodes if n.kind != "file" and n.label == cleaned],
        [n for n in nodes if n.kind != "file" and symbol_token(n.label) == tok],
        [n for n in nodes if n.kind != "file" and symbol_token(n.label).rsplit(".", 1)[-1] == tok],
        [
            n
            for n in nodes
            if n.kind == "file" and n.file is not None and PurePosixPath(n.file).name == path_norm
        ],
    ]
    for tier in tiers:
        if tier:
            return _sort_candidates(tier)
    return []


def _symbol_matches(node: GraphNode, symbol: str) -> bool:
    return (
        node.id == symbol
        or node.label == symbol
        or symbol_token(node.label) == symbol_token(symbol)
    )


def _sort_candidates(nodes: Sequence[GraphNode]) -> list[GraphNode]:
    return sorted(nodes, key=lambda n: (n.file or "", n.line or 0, n.label, n.id))


def _match_in_frozen(node: GraphNode, frozen_graph: LoadedGraph) -> GraphNode | None:
    if frozen_graph.node(node.id) is not None:
        return frozen_graph.node(node.id).node  # type: ignore[union-attr]
    tok = symbol_token(node.label)
    matches = [
        candidate
        for candidate in frozen_graph.nodes
        if candidate.file == node.file
        and candidate.kind == node.kind
        and (
            node.kind == "file"
            or candidate.label == node.label
            or symbol_token(candidate.label) == tok
        )
    ]
    return _sort_candidates(matches)[0] if matches else None


def _walk_call_neighbors(
    graph: LoadedGraph,
    origin_id: str,
    max_depth: int,
    threshold: ConfidenceLevel,
) -> tuple[tuple[CodeNeighbor, ...], tuple[CodeNeighbor, ...], int]:
    min_rank = _CONFIDENCE_RANK[threshold]
    hidden_edges: set[tuple[str, str, str, str | None]] = set()

    def walk(direction: Literal["callers", "callees"]) -> tuple[CodeNeighbor, ...]:
        visited: set[str] = {origin_id}
        queue: deque[tuple[str, int]] = deque([(origin_id, 0)])
        collected: list[CodeNeighbor] = []
        while queue:
            current, d = queue.popleft()
            if d >= max_depth:
                continue
            out_rels, in_rels = graph.detailed_relations(current)
            rels = in_rels if direction == "callers" else out_rels
            for rel, neighbor in rels:
                if rel.relation not in CALL_RELATIONS:
                    continue
                if _edge_confidence_rank(rel.confidence) < min_rank:
                    if (rel.confidence or "").upper() == "AMBIGUOUS":
                        hidden_edges.add(
                            (rel.source, rel.target, rel.relation, rel.source_location)
                        )
                    continue
                if neighbor.id == origin_id:
                    continue
                next_depth = d + 1
                collected.append(
                    CodeNeighbor(
                        node_id=neighbor.id,
                        kind=neighbor.kind,
                        label=neighbor.label,
                        file=neighbor.file,
                        line=neighbor.line,
                        depth=next_depth,
                        source_id=rel.source,
                        target_id=rel.target,
                        relation=rel.relation,
                        confidence=rel.confidence,
                        confidence_score=rel.confidence_score,
                        source_location=rel.source_location,
                    )
                )
                if neighbor.id not in visited:
                    visited.add(neighbor.id)
                    queue.append((neighbor.id, next_depth))
        return tuple(
            sorted(
                collected,
                key=lambda n: (
                    n.depth,
                    n.file or "",
                    n.line or 0,
                    n.label,
                    n.node_id,
                    n.source_location or "",
                ),
            )
        )

    callers = walk("callers")
    callees = walk("callees")
    return callers, callees, len(hidden_edges)


def _join_frozen_model(
    *,
    target: str,
    live_version: str | None,
    live_node: CodeCandidate | None,
    callers: tuple[CodeNeighbor, ...],
    callees: tuple[CodeNeighbor, ...],
    ambiguous_edges_hidden: int,
    stale: bool | None,
    model_code_version: str | None,
    frozen_graph: LoadedGraph,
    frozen_node: GraphNode,
    frozen_candidate: CodeCandidate | None,
    facts: ModelFacts,
    tags_by_module: Mapping[str, SpecTags],
    verdicts: Sequence[Verdict],
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
    frozen_code: frozenset[str],
    frozen_tests: frozenset[str],
    excerpt: SourceExcerpt | None,
) -> CodeProjection:
    path = frozen_node.file or ""
    symbol = "" if frozen_node.kind == "file" else symbol_token(frozen_node.label)
    is_file = frozen_node.kind == "file"

    extents = _graph_extents(frozen_graph)
    node_extent = extents.get(frozen_node.id)

    direct_ties: list[DirectSymbolTie] = []
    tied_action_names: set[str] = set()
    tied_spec_modules: set[str] = set()
    tied_spec_elements: set[tuple[str, str]] = set()
    source_req_names: set[str] = set()
    source_case_names: set[str] = set()

    ways_by_owner: dict[str, list[tuple[str, str]]] = {}
    for way in facts.way_ins:
        way_path, way_sym = way.path.strip(), way.symbol.strip()
        ways_by_owner.setdefault(way.owner, []).append((way_path, way_sym))
        if way_path == path and (is_file or way_sym == symbol):
            tied_action_names.add(way.owner)
            direct_ties.append(DirectSymbolTie("way_in", way.owner, way_path, way_sym))

    for exit_tie in facts.exit_ties:
        matched_way = _match_exit_way(ways_by_owner.get(exit_tie.owner, ()), exit_tie.symbol)
        if (
            matched_way is not None
            and matched_way[0] == path
            and (is_file or matched_way[1] == symbol)
        ):
            tied_action_names.add(exit_tie.owner)
            direct_ties.append(
                DirectSymbolTie(
                    "exit",
                    exit_tie.owner,
                    matched_way[0],
                    matched_way[1],
                    line=exit_tie.line,
                    step=exit_tie.step,
                )
            )

    for left_out in facts.exits_not_modelled:
        matched_way = _match_exit_way(ways_by_owner.get(left_out.owner, ()), left_out.symbol)
        if (
            matched_way is not None
            and matched_way[0] == path
            and (is_file or matched_way[1] == symbol)
        ):
            tied_action_names.add(left_out.owner)
            direct_ties.append(
                DirectSymbolTie(
                    "exit_not_modelled",
                    left_out.owner,
                    matched_way[0],
                    matched_way[1],
                    line=left_out.line,
                    reason=left_out.reason,
                )
            )

    element_kinds = {e.qualified_name: e for e in facts.elements}
    for module, tags in sorted(tags_by_module.items()):
        for spec_elem, ties in tags.code.items():
            for tie in ties:
                if tie.path == path and (is_file or tie.symbol == symbol):
                    tied_spec_modules.add(module)
                    tied_spec_elements.add((module, spec_elem))
                    for model_tie in tags.model.get(spec_elem, ()):
                        el = element_kinds.get(model_tie.text)
                        if el is not None and el.kind in ("action def", "action"):
                            tied_action_names.add(el.qualified_name)
                    direct_ties.append(
                        DirectSymbolTie(
                            "code",
                            module,
                            tie.path,
                            tie.symbol,
                            quote=tie.quote,
                            line=tie.line,
                            spec_element=spec_elem,
                        )
                    )
        for var, (tie, reason) in tags.one_at_a_time.items():
            if tie.path == path and (is_file or tie.symbol == symbol):
                tied_spec_modules.add(module)
                direct_ties.append(
                    DirectSymbolTie(
                        "one_at_a_time",
                        module,
                        tie.path,
                        tie.symbol,
                        quote=tie.quote,
                        line=tie.line,
                        reason=reason,
                        spec_element=var,
                    )
                )
        for outcome in tags.tests:
            if outcome.path == path and (is_file or outcome.symbol == symbol):
                tied_spec_modules.add(module)
                direct_ties.append(
                    DirectSymbolTie(
                        "test_outcome",
                        module,
                        outcome.path,
                        outcome.symbol,
                        quote=outcome.quote,
                        line=outcome.line,
                        spec_element=f"Outcome_{outcome.outcome}",
                    )
                )
        for tie, reason in tags.exit_not_modelled:
            if tie.path == path and (is_file or tie.symbol == symbol):
                tied_spec_modules.add(module)
                direct_ties.append(
                    DirectSymbolTie(
                        "spec_exit_not_modelled",
                        module,
                        tie.path,
                        tie.symbol,
                        quote=tie.quote,
                        line=tie.line,
                        reason=reason,
                    )
                )

    for el in facts.elements:
        for src in el.sources:
            src_path = src.path.strip()
            if src_path != path:
                continue
            match_status = _classify_source_match(
                src_path,
                src.quote,
                texts=texts,
                source_statuses=source_statuses,
                frozen_code=frozen_code,
                frozen_tests=frozen_tests,
            )
            if not is_file and node_extent is not None and match_status in ("exact", "ambiguous"):
                hits = (
                    occurrences(src.quote, texts[src_path]) if texts and src_path in texts else []
                )
                first, end = node_extent
                if not any(first <= s and last < end for s, last in hits):
                    continue
            if el.kind in ("requirement def", "requirement"):
                source_req_names.add(el.qualified_name)
            elif el.kind == "verification def":
                source_case_names.add(el.qualified_name)
            direct_ties.append(
                DirectSymbolTie(
                    "source",
                    el.qualified_name,
                    src_path,
                    symbol,
                    quote=src.quote,
                    match=match_status,
                )
            )

    owners = _file_realization_owners(facts, path) if path else ()
    owner_names = {o.qualified_name for o in owners}

    actions = tuple(
        sorted(
            (
                LinkedAction(
                    el.qualified_name,
                    el.kind,
                    el.document,
                    via="direct_symbol_tie",
                )
                for name in tied_action_names
                if (el := element_kinds.get(name)) is not None
            ),
            key=lambda a: a.qualified_name,
        )
    )

    req_links: dict[str, tuple[ModelElement, str]] = {}
    for name in sorted(source_req_names):
        if (el := element_kinds.get(name)) is not None:
            req_links[name] = (el, "source")
    for module, spec_elem in tied_spec_elements:
        tags = tags_by_module.get(module)
        if tags is None:
            continue
        for req_tie in tags.requirement.get(spec_elem, ()):
            if (el := element_kinds.get(req_tie.text)) is not None:
                req_links.setdefault(el.qualified_name, (el, "spec_property"))
    for sat in facts.satisfactions:
        if sat.by in owner_names and (el := element_kinds.get(sat.requirement)) is not None:
            req_links.setdefault(el.qualified_name, (el, "satisfies"))
    for case in facts.cases:
        if case.kind == "verification" and (
            case.qualified_name in owner_names or case.subject in owner_names
        ):
            for req_name in case.verifies:
                if (el := element_kinds.get(req_name)) is not None:
                    req_links.setdefault(el.qualified_name, (el, "verifies"))

    requirements = tuple(
        LinkedRequirement(el.qualified_name, el.kind, el.document, el.doc, link_kind)
        for _, (el, link_kind) in sorted(req_links.items())
    )

    req_names = set(req_links)
    case_links: dict[str, tuple[Case, str]] = {}
    for case in facts.cases:
        if case.kind != "verification":
            continue
        if case.qualified_name in owner_names:
            case_links[case.qualified_name] = (case, "realizes")
        elif case.qualified_name in source_case_names:
            case_links[case.qualified_name] = (case, "source")
        elif case.subject in owner_names:
            case_links[case.qualified_name] = (case, "subject")
        elif req_names & set(case.verifies):
            case_links[case.qualified_name] = (case, "verifies")
    verification_cases = tuple(
        LinkedVerificationCase(c.qualified_name, c.document, c.subject, c.verifies, lk)
        for _, (c, lk) in sorted(case_links.items())
    )

    linked_about = owner_names | tied_action_names | set(case_links)
    specs = tuple(
        sorted(
            {
                LinkedSpecification(mark.module, mark.path, mark.document, mark.about)
                for mark in facts.specifications
                if mark.module in tied_spec_modules or (linked_about & set(mark.about))
            },
            key=lambda s: (s.module, s.path),
        )
    )
    spec_modules = {s.module for s in specs} | tied_spec_modules
    linked_verdicts = _filter_verdicts(verdicts, modules=spec_modules, parts=owner_names)

    return CodeProjection(
        status="ok",
        target=target,
        live_version=live_version,
        live_node=live_node,
        callers=callers,
        callees=callees,
        ambiguous_edges_hidden=ambiguous_edges_hidden,
        stale=stale,
        model_code_version=model_code_version,
        model_graph_status="ok",
        frozen_node=frozen_candidate,
        direct_symbol_ties=tuple(
            sorted(
                direct_ties,
                key=lambda t: (t.tie_kind, t.owner, t.path, t.symbol, t.line or 0),
            )
        ),
        file_realization_owners=owners,
        actions=actions,
        requirements=requirements,
        verification_cases=verification_cases,
        specifications=specs,
        verdicts=linked_verdicts,
        source_excerpt=excerpt,
    )


def _match_exit_way(ways: Sequence[tuple[str, str]], symbol: str) -> tuple[str, str] | None:
    named = [way for way in ways if way[1] == symbol] if symbol else list(ways)
    return named[0] if len(named) == 1 else None


def _file_realization_owners(facts: ModelFacts, path: str) -> tuple[RealizationOwner, ...]:
    owners: list[RealizationOwner] = []
    for element in facts.elements:
        hits: list[str] = []
        for pattern in element.realizations:
            try:
                if matched(pattern, [path]):
                    hits.append(pattern)
            except PatternError:
                continue
        if hits:
            owners.append(
                RealizationOwner(
                    element.qualified_name, element.kind, element.document, tuple(hits)
                )
            )
    return tuple(sorted(owners, key=lambda o: o.qualified_name))


def _graph_extents(graph: LoadedGraph) -> dict[str, tuple[int, int]]:
    return node_extents(CodeGraph(tuple(graph.nodes), graph.relations))


def _node_excerpt(
    node: GraphNode,
    graph: LoadedGraph,
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
) -> SourceExcerpt | None:
    if node.file is None:
        return None
    status = _file_status(node.file, texts, source_statuses)
    extents = _graph_extents(graph)
    first, end = extents.get(node.id, (node.line or 1, 10**9))
    if status != "verified" or texts is None or node.file not in texts:
        return SourceExcerpt(node.file, status, first if node.line else None, None, None)
    lines = texts[node.file].splitlines()
    if node.kind == "file":
        start_line = 1
        end_line = len(lines)
    else:
        start_line = max(1, first)
        end_line = min(len(lines), max(start_line, end - 1))
    snippet = "\n".join(lines[start_line - 1 : end_line])
    return SourceExcerpt(node.file, "verified", start_line, end_line, snippet)


# --- inspect_model_projection ------------------------------------------------------------------


def inspect_model_projection(
    element: str,
    facts: ModelFacts,
    *,
    documents: Sequence[SysmlDocument] = (),
    frozen_kept: frozenset[str] | None = None,
    frozen_code: frozenset[str] | None = None,
    frozen_tests: frozenset[str] | None = None,
    frozen_graph: LoadedGraph | None = None,
    spec_files: Sequence[SpecFile] = (),
    spec_tags: Mapping[str, SpecTags] | None = None,
    verdicts: Sequence[Verdict] | None = None,
    trace: Trace | None = None,
    findings_report: ModelFindingsReport | None = None,
    texts: Mapping[str, str] | None = None,
    source_statuses: Mapping[str, SourceFileStatus] | None = None,
    live_version: str | None = None,
    model_code_version: str | None = None,
    include_source: bool = False,
) -> ModelProjection:
    """Resolve a SysML element or `spec:<Module>.<name>` target against `ModelFacts`,
    distinguishing definitions vs usages, conjugated ports, and overlapping realizations."""
    stale = (
        live_version != model_code_version
        if live_version is not None and model_code_version is not None
        else None
    )
    merged_tags = _collect_spec_tags(spec_tags, spec_files, facts)
    all_verdicts = _collect_verdicts(verdicts, documents, spec_files)
    cleaned = element.strip()

    if cleaned.startswith("spec:"):
        return _inspect_spec_target(
            cleaned,
            facts=facts,
            merged_tags=merged_tags,
            verdicts=all_verdicts,
            trace=trace,
            findings_report=findings_report,
            frozen_kept=frozen_kept,
            frozen_code=frozen_code or frozenset(),
            frozen_tests=frozen_tests or frozenset(),
            texts=texts,
            source_statuses=source_statuses,
            include_source=include_source,
            stale=stale,
            live_version=live_version,
            model_code_version=model_code_version,
        )

    queried_conjugated = cleaned.startswith("~")
    lookup = cleaned.removeprefix("~")
    matches = _resolve_model_element(lookup, facts)
    if not matches:
        return ModelProjection(
            status="not_found",
            query=element,
            trace_status="ok" if trace is not None else "not_yet_published",
            stale=stale,
            live_version=live_version,
            model_code_version=model_code_version,
        )
    if len(matches) > 1:
        port_map = {p.port: p for p in facts.ports}
        return ModelProjection(
            status="ambiguous_candidates",
            query=element,
            candidates=tuple(
                _model_candidate(
                    m,
                    conjugated=port_map[m.qualified_name].conjugated
                    if m.qualified_name in port_map
                    else False,
                )
                for m in matches
            ),
            trace_status="ok" if trace is not None else "not_yet_published",
            stale=stale,
            live_version=live_version,
            model_code_version=model_code_version,
        )

    resolved = matches[0]
    port_map = {p.port: p for p in facts.ports}
    is_def = resolved.kind.endswith(" def")
    usage_typing = port_map.get(resolved.qualified_name)
    is_conjugated = queried_conjugated or (usage_typing.conjugated if usage_typing else False)
    candidate = _model_candidate(resolved, conjugated=is_conjugated)

    port_typing = (
        PortInfo(
            usage_typing.port,
            usage_typing.definition,
            usage_typing.conjugated,
            f"~{usage_typing.definition}" if usage_typing.conjugated else usage_typing.definition,
        )
        if usage_typing is not None
        else None
    )

    owned_ports: list[PortInfo] = []
    if resolved.kind == "port def":
        owned_ports = [
            PortInfo(
                p.port,
                p.definition,
                p.conjugated,
                f"~{p.definition}" if p.conjugated else p.definition,
            )
            for p in facts.ports
            if p.definition == resolved.qualified_name and (not queried_conjugated or p.conjugated)
        ]
    else:
        prefix = f"{resolved.qualified_name}::"
        owned_ports = [
            PortInfo(
                p.port,
                p.definition,
                p.conjugated,
                f"~{p.definition}" if p.conjugated else p.definition,
            )
            for p in facts.ports
            if p.port.startswith(prefix)
        ]

    directed = tuple(d for d in facts.directed if d.owner == resolved.qualified_name)
    realizations = _resolve_realizations(
        resolved,
        facts,
        documents=documents,
        frozen_kept=frozen_kept,
        frozen_code=frozen_code,
        frozen_tests=frozen_tests,
    )

    code_set = frozen_code or frozenset()
    test_set = frozen_tests or frozenset()
    symbol_ties, related_specs = _model_symbol_ties(
        resolved,
        facts,
        merged_tags,
        texts=texts,
        source_statuses=source_statuses,
        frozen_code=code_set,
        frozen_tests=test_set,
    )
    del frozen_graph

    spec_modules = {s.module for s in related_specs}
    crossings = (
        _extract_crossings_for_model(resolved.qualified_name, facts, trace, spec_modules)
        if trace is not None
        else ()
    )
    joinings = tuple(
        j
        for j in facts.joinings
        if resolved.qualified_name
        in {j.qualified_name, j.owner, j.ends[0], j.ends[1], j.ports[0], j.ports[1]}
    )
    linked_verdicts = _filter_verdicts(
        all_verdicts,
        modules=spec_modules,
        parts={resolved.qualified_name},
        req_usages=_requirement_usages_of(facts, resolved),
    )
    filtered_findings = _filter_findings_for_element(
        findings_report,
        resolved,
        facts,
        spec_modules=spec_modules,
    )
    excerpts = _excerpts_for_ties(symbol_ties, texts, source_statuses) if include_source else ()

    return ModelProjection(
        status="ok",
        query=element,
        element=candidate,
        doc=resolved.doc,
        is_definition=is_def,
        conjugated=is_conjugated,
        port_typing=port_typing,
        owned_ports=tuple(sorted(owned_ports, key=lambda p: p.port)),
        directed_features=directed,
        realizations=realizations,
        symbol_ties=symbol_ties,
        crossings=crossings,
        trace_status="ok" if trace is not None else "not_yet_published",
        joinings=joinings,
        specifications=related_specs,
        verdicts=linked_verdicts,
        findings=filtered_findings,
        source_excerpts=excerpts,
        stale=stale,
        live_version=live_version,
        model_code_version=model_code_version,
    )


def _model_candidate(
    element: ModelElement, *, conjugated: bool = False, module: str | None = None
) -> ModelCandidate:
    return ModelCandidate(
        qualified_name=element.qualified_name,
        kind=element.kind,
        document=element.document,
        is_definition=element.kind.endswith(" def"),
        conjugated=conjugated,
        module=module,
    )


def _resolve_model_element(query: str, facts: ModelFacts) -> list[ModelElement]:
    exact = [e for e in facts.elements if e.qualified_name == query]
    if exact:
        return exact
    by_short = [e for e in facts.elements if short_name(e.qualified_name) == query]
    if by_short:
        return sorted(by_short, key=lambda e: (not e.kind.endswith(" def"), e.qualified_name))
    lower = query.lower()
    ci_exact = [e for e in facts.elements if e.qualified_name.lower() == lower]
    if ci_exact:
        return sorted(ci_exact, key=lambda e: (not e.kind.endswith(" def"), e.qualified_name))
    ci_short = [e for e in facts.elements if short_name(e.qualified_name).lower() == lower]
    return sorted(ci_short, key=lambda e: (not e.kind.endswith(" def"), e.qualified_name))


def _resolve_realizations(
    element: ModelElement,
    facts: ModelFacts,
    *,
    documents: Sequence[SysmlDocument],
    frozen_kept: frozenset[str] | None,
    frozen_code: frozenset[str] | None,
    frozen_tests: frozenset[str] | None,
) -> RealizationFiles:
    patterns = element.realizations
    if frozen_kept is None:
        return RealizationFiles(status="unavailable", patterns=patterns)

    matched_all = _match_patterns(patterns, frozen_kept)
    own = set(matched_all)
    overlapping: list[tuple[str, tuple[str, ...]]] = []

    if element.kind == "part def":
        children = _child_part_defs(element.qualified_name, facts, documents)
        by_name = {e.qualified_name: e for e in facts.elements}
        for child in sorted(children):
            child_el = by_name.get(child)
            if child_el is None:
                continue
            child_files = _match_patterns(child_el.realizations, frozen_kept)
            overlap = sorted(matched_all & child_files)
            if overlap:
                overlapping.append((child, tuple(overlap)))
                own -= child_files

    code_files = tuple(sorted(matched_all & frozen_code)) if frozen_code is not None else ()
    test_files = tuple(sorted(matched_all & frozen_tests)) if frozen_tests is not None else ()
    return RealizationFiles(
        status="ok",
        patterns=patterns,
        all_files=tuple(sorted(matched_all)),
        own_files=tuple(sorted(own)),
        overlapping_children=tuple(overlapping),
        code_files=code_files,
        test_files=test_files,
    )


def _child_part_defs(
    parent_def: str, facts: ModelFacts, documents: Sequence[SysmlDocument]
) -> set[str]:
    children: set[str] = set()
    ref_map = dict(facts.references)
    prefix = f"{parent_def}::"
    for el in facts.elements:
        if el.kind == "part" and el.qualified_name.startswith(prefix):
            target_def = ref_map.get(el.qualified_name)
            if target_def is not None and target_def != parent_def:
                children.add(target_def)
    model_files = (
        frozenset(d.path for d in documents)
        if documents
        else frozenset(e.document for e in facts.elements)
    )
    if model_files:
        children.update(parts_with_pieces(facts, model_files).get(parent_def, ()))
    return children


def _match_patterns(patterns: Sequence[str], files: frozenset[str]) -> set[str]:
    out: set[str] = set()
    for pattern in patterns:
        try:
            out |= matched(pattern, files)
        except PatternError:
            continue
    return out


def _model_symbol_ties(
    element: ModelElement,
    facts: ModelFacts,
    tags_by_module: Mapping[str, SpecTags],
    *,
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
    frozen_code: frozenset[str],
    frozen_tests: frozenset[str],
) -> tuple[tuple[DirectSymbolTie, ...], tuple[LinkedSpecification, ...]]:
    ties: list[DirectSymbolTie] = []
    qname = element.qualified_name

    # Actions associated with this element
    action_names: set[str] = set()
    if element.kind == "action def":
        action_names.add(qname)
    elif element.kind == "part def":
        action_names.update(
            p.action for p in facts.performs if p.performer == qname and p.action is not None
        )
        action_names.update(
            e.qualified_name
            for e in facts.elements
            if e.kind == "action def" and e.document == element.document
        )

    ways_by_owner: dict[str, list[tuple[str, str]]] = {}
    for w in facts.way_ins:
        ways_by_owner.setdefault(w.owner, []).append((w.path.strip(), w.symbol.strip()))
        if w.owner in action_names:
            ties.append(DirectSymbolTie("way_in", w.owner, w.path.strip(), w.symbol.strip()))

    for exit_tie in facts.exit_ties:
        if exit_tie.owner in action_names:
            matched_way = _match_exit_way(ways_by_owner.get(exit_tie.owner, ()), exit_tie.symbol)
            ties.append(
                DirectSymbolTie(
                    "exit",
                    exit_tie.owner,
                    matched_way[0] if matched_way else "",
                    matched_way[1] if matched_way else exit_tie.symbol,
                    line=exit_tie.line,
                    step=exit_tie.step,
                )
            )

    for left_out in facts.exits_not_modelled:
        if left_out.owner in action_names:
            matched_way = _match_exit_way(ways_by_owner.get(left_out.owner, ()), left_out.symbol)
            ties.append(
                DirectSymbolTie(
                    "exit_not_modelled",
                    left_out.owner,
                    matched_way[0] if matched_way else "",
                    matched_way[1] if matched_way else left_out.symbol,
                    line=left_out.line,
                    reason=left_out.reason,
                )
            )

    # @Mage::Source ties on element (or definition for requirement usage)
    source_owners = [element]
    if element.kind == "requirement":
        ref_map = dict(facts.references)
        def_name = ref_map.get(qname)
        if def_name is not None:
            def_el = next((e for e in facts.elements if e.qualified_name == def_name), None)
            if def_el is not None:
                source_owners.append(def_el)

    for owner in source_owners:
        for src in owner.sources:
            src_path = src.path.strip()
            match_status = _classify_source_match(
                src_path,
                src.quote,
                texts=texts,
                source_statuses=source_statuses,
                frozen_code=frozen_code,
                frozen_tests=frozen_tests,
            )
            ties.append(
                DirectSymbolTie(
                    "source",
                    owner.qualified_name,
                    src_path,
                    "",
                    quote=src.quote,
                    match=match_status,
                )
            )

    # Specifications & @code ties
    linked_specs = tuple(
        sorted(
            (
                LinkedSpecification(m.module, m.path, m.document, m.about)
                for m in facts.specifications
                if qname in m.about or bool(action_names & set(m.about))
            ),
            key=lambda s: (s.module, s.path),
        )
    )
    spec_modules = {s.module for s in linked_specs}
    target_names = {qname, *action_names}
    for module, tags in sorted(tags_by_module.items()):
        for spec_el, model_ties in tags.model.items():
            if module in spec_modules or any(mt.text in target_names for mt in model_ties):
                for code_tie in tags.code.get(spec_el, ()):
                    ties.append(
                        DirectSymbolTie(
                            "code",
                            module,
                            code_tie.path,
                            code_tie.symbol,
                            quote=code_tie.quote,
                            line=code_tie.line,
                            spec_element=spec_el,
                        )
                    )
        if module in spec_modules:
            for outcome in tags.tests:
                ties.append(
                    DirectSymbolTie(
                        "test_outcome",
                        module,
                        outcome.path,
                        outcome.symbol,
                        quote=outcome.quote,
                        line=outcome.line,
                        spec_element=f"Outcome_{outcome.outcome}",
                    )
                )

    return tuple(dict.fromkeys(ties)), linked_specs


def _inspect_spec_target(
    query: str,
    *,
    facts: ModelFacts,
    merged_tags: Mapping[str, SpecTags],
    verdicts: Sequence[Verdict],
    trace: Trace | None,
    findings_report: ModelFindingsReport | None,
    frozen_kept: frozenset[str] | None,
    frozen_code: frozenset[str],
    frozen_tests: frozenset[str],
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
    include_source: bool,
    stale: bool | None,
    live_version: str | None,
    model_code_version: str | None,
) -> ModelProjection:
    spec_ref = query.removeprefix("spec:")
    if "." in spec_ref:
        module, spec_el = spec_ref.split(".", 1)
    else:
        module, spec_el = spec_ref, None

    tags = merged_tags.get(module)
    marks = [m for m in facts.specifications if m.module == module]
    mod_verdicts = [v for v in verdicts if v.module == module]
    exists = (
        tags is not None
        or bool(marks)
        or bool(mod_verdicts)
        or (
            trace is not None
            and any(n.id in {f"spec:{module}", f"spec:{spec_ref}"} for n in trace.nodes)
        )
    )
    if spec_el is not None and tags is not None:
        known_in_tags = (
            spec_el in tags.model
            or spec_el in tags.code
            or spec_el in tags.requirement
            or spec_el in tags.unstated
            or spec_el in tags.files
            or spec_el in tags.shared
            or any(v.property == spec_el for v in mod_verdicts)
            or (trace is not None and any(n.id == f"spec:{module}.{spec_el}" for n in trace.nodes))
        )
        exists = known_in_tags

    if not exists:
        return ModelProjection(
            status="not_found",
            query=query,
            trace_status="ok" if trace is not None else "not_yet_published",
            stale=stale,
            live_version=live_version,
            model_code_version=model_code_version,
        )

    ties: list[DirectSymbolTie] = []
    if tags is not None:
        items = (
            [(spec_el, tags.code.get(spec_el, ()))]
            if spec_el is not None
            else sorted(tags.code.items())
        )
        for el_name, code_ties in items:
            for tie in code_ties:
                ties.append(
                    DirectSymbolTie(
                        "code",
                        module,
                        tie.path,
                        tie.symbol,
                        quote=tie.quote,
                        line=tie.line,
                        spec_element=el_name,
                    )
                )
        if spec_el is None:
            for var, (tie, reason) in sorted(tags.one_at_a_time.items()):
                ties.append(
                    DirectSymbolTie(
                        "one_at_a_time",
                        module,
                        tie.path,
                        tie.symbol,
                        quote=tie.quote,
                        line=tie.line,
                        reason=reason,
                        spec_element=var,
                    )
                )

    linked_specs = tuple(LinkedSpecification(m.module, m.path, m.document, m.about) for m in marks)
    crossings = _extract_crossings_for_spec(module, spec_el, trace) if trace is not None else ()
    filtered_verdicts = _filter_verdicts(
        verdicts,
        modules={module},
        properties={spec_el} if spec_el is not None else None,
    )
    candidate = ModelCandidate(
        qualified_name=f"spec:{spec_ref}",
        kind="spec",
        document=marks[0].document if marks else "",
        is_definition=False,
        conjugated=False,
        module=module,
    )
    del frozen_kept, frozen_code, frozen_tests
    excerpts = _excerpts_for_ties(ties, texts, source_statuses) if include_source else ()
    return ModelProjection(
        status="ok",
        query=query,
        element=candidate,
        is_definition=False,
        realizations=RealizationFiles("unavailable" if marks else "ok", ()),
        symbol_ties=tuple(ties),
        crossings=crossings,
        trace_status="ok" if trace is not None else "not_yet_published",
        specifications=linked_specs,
        verdicts=filtered_verdicts,
        findings=findings_report,
        source_excerpts=excerpts,
        stale=stale,
        live_version=live_version,
        model_code_version=model_code_version,
    )


def _extract_crossings_for_model(
    qname: str,
    facts: ModelFacts,
    trace: Trace,
    spec_modules: set[str],
) -> tuple[BackingCrossingEdge, ...]:
    relevant_joinings = {
        j.qualified_name
        for j in facts.joinings
        if qname in {j.qualified_name, j.owner, j.ends[0], j.ends[1], j.ports[0], j.ports[1]}
    }
    all_crossings = _extract_all_crossings(trace)
    found = [
        c
        for c in all_crossings
        if _spec_node_module(c.sender) in spec_modules
        or _spec_node_module(c.receiver) in spec_modules
        or c.joining in relevant_joinings
    ]
    return tuple(found)


def _extract_crossings_for_spec(
    module: str, spec_el: str | None, trace: Trace
) -> tuple[BackingCrossingEdge, ...]:
    target_node = f"spec:{module}.{spec_el}" if spec_el is not None else None
    all_crossings = _extract_all_crossings(trace)
    if target_node is not None:
        return tuple(
            c for c in all_crossings if c.sender == target_node or c.receiver == target_node
        )
    return tuple(
        c
        for c in all_crossings
        if _spec_node_module(c.sender) == module or _spec_node_module(c.receiver) == module
    )


def _extract_all_crossings(trace: Trace) -> list[BackingCrossingEdge]:
    nodes = {n.id: n for n in trace.nodes}
    out: list[BackingCrossingEdge] = []
    stated_in: dict[str, list[str]] = {}
    stated_out: dict[str, list[str]] = {}
    for edge in trace.edges:
        if edge.relation in ("crosses-symbol", "crosses-file"):
            out.append(BackingCrossingEdge(edge.relation, edge.source, edge.target))
        elif edge.relation == "crosses-stated":
            if edge.target.startswith("model:"):
                stated_in.setdefault(edge.target, []).append(edge.source)
            elif edge.source.startswith("model:"):
                stated_out.setdefault(edge.source, []).append(edge.target)

    for joining_id in sorted(set(stated_in) & set(stated_out)):
        joining_node = nodes.get(joining_id)
        joining_name = joining_id.removeprefix("model:")
        reason = _extract_stated_reason(joining_node.detail if joining_node else "")
        for sender in stated_in[joining_id]:
            for receiver in stated_out[joining_id]:
                out.append(
                    BackingCrossingEdge(
                        "crosses-stated",
                        sender,
                        receiver,
                        joining=joining_name,
                        reason=reason,
                    )
                )
    return sorted(
        out, key=lambda c: (c.relation, c.sender, c.receiver, c.joining or "", c.reason or "")
    )


def _extract_stated_reason(detail: str) -> str | None:
    marker = "not in the code graph: "
    if marker not in detail:
        return detail or None
    return detail.split(marker, 1)[1].split(";", 1)[0].strip() or None


def _spec_node_module(node_id: str) -> str:
    return node_id.removeprefix("spec:").split(".", 1)[0]


def _collect_spec_tags(
    spec_tags: Mapping[str, SpecTags] | None,
    spec_files: Sequence[SpecFile],
    facts: ModelFacts,
) -> dict[str, SpecTags]:
    merged: dict[str, SpecTags] = {}
    if spec_tags:
        part_to_module = {mark.about[0]: mark.module for mark in facts.specifications if mark.about}
        for key, tags in spec_tags.items():
            module = part_to_module.get(key, key)
            merged[module] = tags
    for file in spec_files:
        name = PurePosixPath(file.path).name
        if name.endswith("Fill.tla") and name != "Fill.tla":
            module = name.removesuffix("Fill.tla")
            merged.setdefault(module, read_tags(file.text, file.path))
    return merged


def _collect_verdicts(
    verdicts: Sequence[Verdict] | None,
    documents: Sequence[SysmlDocument],
    spec_files: Sequence[SpecFile],
) -> tuple[Verdict, ...]:
    if verdicts is not None:
        return tuple(verdicts)
    if documents:
        return published_verdicts(documents, spec_files)
    return ()


def _filter_verdicts(
    verdicts: Sequence[Verdict],
    *,
    modules: set[str],
    parts: set[str] | None = None,
    properties: set[str] | None = None,
    req_usages: set[str] | None = None,
) -> tuple[LinkedVerdict, ...]:
    del req_usages
    kept = [
        v
        for v in verdicts
        if (v.module in modules or (parts is not None and v.part in parts))
        and (properties is None or v.property in properties)
    ]
    sorted_verdicts = sorted(kept, key=lambda v: (v.module, v.property, v.config, v.scenario))
    return tuple(_linked_verdict(v) for v in sorted_verdicts)


def _linked_verdict(v: Verdict) -> LinkedVerdict:
    actions = tuple(step.action for step in v.trace if step.action != INITIAL)
    ce = (
        CounterexampleSummary(step_count=len(v.trace), actions=actions)
        if v.trace or v.result == "violated"
        else None
    )
    return LinkedVerdict(
        part=v.part,
        module=v.module,
        config=v.config,
        property=v.property,
        scenario=v.scenario,
        assumptions=v.assumptions,
        result=v.result,
        states=v.states,
        deadline=v.deadline,
        counterexample=ce,
    )


def _requirement_usages_of(facts: ModelFacts, element: ModelElement) -> set[str]:
    if element.kind == "requirement":
        return {element.qualified_name}
    if element.kind != "requirement def":
        return set()
    return {usage for usage, definition in facts.references if definition == element.qualified_name}


def _filter_findings_for_element(
    report: ModelFindingsReport | None,
    element: ModelElement,
    facts: ModelFacts,
    *,
    spec_modules: set[str],
) -> ModelFindingsReport | None:
    if report is None:
        return None
    f = report.findings
    qname = element.qualified_name
    req_names = {qname} | _requirement_usages_of(facts, element)
    filtered = Findings(
        unsatisfied=tuple(x for x in f.unsatisfied if x in req_names),
        unverified=tuple(x for x in f.unverified if x in req_names),
        verifying_nothing=tuple(x for x in f.verifying_nothing if x == qname),
        unreached=tuple(x for x in f.unreached if x == qname),
        violated=tuple(v for v in f.violated if v.part == qname or v.requirement in req_names),
        unchecked=tuple(u for u in f.unchecked if u.part == qname),
        not_specified=tuple(n for n in f.not_specified if n.leaf == qname),
        unstated_requirements=tuple(x for x in f.unstated_requirements if x in req_names),
        unseen=tuple(x for x in f.unseen if x.startswith(f"{qname}: ")),
        not_expressible=tuple(x for x in f.not_expressible if qname in x),
        exits_not_modelled=tuple(e for e in f.exits_not_modelled if e.module in spec_modules),
        ways_in_untied=tuple(x for x in f.ways_in_untied if x.startswith(f"{qname}: ")),
        unobserved=tuple(x for x in f.unobserved if x.startswith(f"{qname}: ")),
        open_obligations=tuple(x for x in f.open_obligations if qname in x),
        not_kept=tuple(pair for pair in f.not_kept if pair[0] == qname),
    )
    return ModelFindingsReport(findings=filtered, statuses=dict(report.statuses))


def _file_status(
    path: str,
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
) -> SourceFileStatus:
    if source_statuses is not None:
        status = source_statuses.get(path, "source_unavailable")
        if status == "verified" and (texts is None or path not in texts):
            return "source_unavailable"
        return status
    return "source_unavailable"


def _classify_source_match(
    path: str,
    quote: str,
    *,
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
    frozen_code: frozenset[str],
    frozen_tests: frozenset[str],
) -> SourceMatchStatus:
    status = _file_status(path, texts, source_statuses)
    if status == "source_changed":
        return "source_changed"
    if status == "source_unavailable" or texts is None or path not in texts:
        return "source_unavailable"

    hits = occurrences(quote, texts[path])
    if len(hits) > 1:
        return "ambiguous"
    if len(hits) == 0:
        return "source_unavailable"
    if path not in frozen_code and path not in frozen_tests and is_document(path):
        return "document"
    return "exact"


def _excerpts_for_ties(
    ties: Iterable[DirectSymbolTie],
    texts: Mapping[str, str] | None,
    source_statuses: Mapping[str, SourceFileStatus] | None,
) -> tuple[SourceExcerpt, ...]:
    excerpts: list[SourceExcerpt] = []
    seen: set[tuple[str, str | None]] = set()
    for tie in ties:
        if not tie.path or (tie.path, tie.quote) in seen:
            continue
        seen.add((tie.path, tie.quote))
        status = _file_status(tie.path, texts, source_statuses)
        if status != "verified" or texts is None or tie.path not in texts:
            excerpts.append(SourceExcerpt(tie.path, status, tie.line, tie.line, None))
            continue
        text = texts[tie.path]
        if tie.quote:
            hits = occurrences(tie.quote, text)
            if hits:
                first, last = hits[0]
                lines = text.splitlines()
                excerpts.append(
                    SourceExcerpt(
                        tie.path,
                        "verified",
                        first,
                        last,
                        "\n".join(lines[first - 1 : last]),
                    )
                )
                continue
        excerpts.append(SourceExcerpt(tie.path, "verified", tie.line, tie.line, None))
    return tuple(excerpts)
