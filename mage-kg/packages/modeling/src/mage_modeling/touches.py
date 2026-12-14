"""What a change touches: for each path, the model's elements that realize it, with the
requirements they satisfy, the cases that verify those and the specifications attached. It reads
the model's facts and judges nothing."""

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from mage_core.index.graph import GraphNode, GraphRelation, LoadedGraph, NodeKind
from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs.names import symbol_token

CALL_RELATIONS: frozenset[str] = frozenset({"calls", "indirect_call"})
"""Graph relation kinds that represent function/method calls."""

type CallersStatus = Literal["not_requested", "computed", "unavailable"]

_CONFIDENCE_PRIORITY: dict[str | None, int] = {
    "EXTRACTED": 3,
    "INFERRED": 2,
    None: 1,
    "AMBIGUOUS": 0,
}


@dataclass(frozen=True)
class Touched:
    """A path and one element that realizes it; `element` is None when the model has none."""

    path: str
    element: str | None
    requirements: tuple[str, ...]
    cases: tuple[str, ...]
    specifications: tuple[str, ...]  # the TLA+ modules attached to the element


@dataclass(frozen=True)
class CallerWitness:
    """One incoming call edge witnessing why a caller reaches a touched path or symbol."""

    source_id: str
    target_id: str
    relation: str
    direction: Literal["caller"]
    confidence: str | None
    source_location: str | None


@dataclass(frozen=True)
class TransitiveCaller:
    """A transitive caller node with its owning SysML elements and one call witness."""

    node_id: str
    label: str
    kind: NodeKind
    file: str | None
    line: int | None
    depth: int
    witness: CallerWitness
    elements: tuple[Touched, ...]


@dataclass(frozen=True)
class TouchesReport:
    """Direct file impacts separated from transitive reverse-call impacts."""

    direct: tuple[Touched, ...]
    transitive_callers: tuple[TransitiveCaller, ...]
    callers_status: CallersStatus


def touches(
    documents: Sequence[SysmlDocument], facts: ModelFacts, paths: Sequence[str]
) -> tuple[Touched, ...]:
    """Each path with the elements of `documents` whose realization patterns match it, in the
    model's order; a path no element realizes is answered once, with no element."""
    names = {document.path for document in documents}
    found: list[Touched] = []
    for path in paths:
        realizing = _realizing_elements(names, facts, path)
        found.extend(realizing)
        if not realizing:
            found.append(Touched(path, None, (), (), ()))
    return tuple(found)


def touches_with_callers(
    documents: Sequence[SysmlDocument],
    facts: ModelFacts,
    paths: Sequence[str],
    *,
    symbols: Sequence[str] = (),
    graph: LoadedGraph | None = None,
    depth: int = 2,
    include_callers: bool = False,
) -> TouchesReport:
    """Compute direct file impacts and, when requested, transitive reverse callers over call
    relations (`calls`, `indirect_call`) up to `depth`, preserving explicit availability status."""
    if depth < 1:
        raise ValueError(f"depth must be >= 1, got {depth}")
    direct = touches(documents, facts, paths)
    if not include_callers:
        return TouchesReport(direct=direct, transitive_callers=(), callers_status="not_requested")
    if graph is None:
        return TouchesReport(direct=direct, transitive_callers=(), callers_status="unavailable")

    names = {document.path for document in documents}
    seeds = _seed_nodes(graph, paths, symbols)
    discovered = _walk_reverse_callers(graph, seeds, depth)
    callers = tuple(
        TransitiveCaller(
            node_id=caller.id,
            label=caller.label,
            kind=caller.kind,
            file=caller.file,
            line=caller.line,
            depth=caller_depth,
            witness=witness,
            elements=_realizing_elements(names, facts, caller.file)
            if caller.file is not None
            else (),
        )
        for caller_depth, caller, witness in sorted(
            discovered.values(),
            key=lambda entry: (
                entry[0],
                entry[1].file or "",
                entry[1].line or 0,
                entry[1].label,
                entry[1].id,
            ),
        )
    )
    return TouchesReport(direct=direct, transitive_callers=callers, callers_status="computed")


def _realizing_elements(names: set[str], facts: ModelFacts, path: str) -> tuple[Touched, ...]:
    return tuple(
        _touched(facts, path, element.qualified_name)
        for element in facts.elements
        if element.document in names and _realizes(element.realizations, path)
    )


def _seed_nodes(
    graph: LoadedGraph, paths: Sequence[str], symbols: Sequence[str]
) -> tuple[str, ...]:
    path_set = set(paths)
    nodes = tuple(graph.nodes)
    if not symbols:
        return tuple(sorted(node.id for node in nodes if node.file in path_set))
    seeds: set[str] = set()
    for target in symbols:
        if "#" in target:
            sym_path, sym_name = target.split("#", 1)
            seeds.update(
                node.id
                for node in nodes
                if node.file == sym_path and _matches_symbol(node, sym_name)
            )
            continue
        scoped = [
            node.id for node in nodes if node.file in path_set and _matches_symbol(node, target)
        ]
        if scoped:
            seeds.update(scoped)
        else:
            seeds.update(node.id for node in nodes if _matches_symbol(node, target))
    return tuple(sorted(seeds))


def _matches_symbol(node: GraphNode, target: str) -> bool:
    if node.id == target or node.label == target:
        return True
    if node.kind == "file":
        return False
    return symbol_token(node.label) == symbol_token(target)


def _walk_reverse_callers(
    graph: LoadedGraph, seed_ids: Sequence[str], max_depth: int
) -> dict[str, tuple[int, GraphNode, CallerWitness]]:
    visited: dict[str, int] = dict.fromkeys(seed_ids, 0)
    discovered: dict[str, tuple[int, GraphNode, CallerWitness]] = {}
    queue: deque[tuple[str, int]] = deque((seed_id, 0) for seed_id in seed_ids)

    while queue:
        current_id, current_depth = queue.popleft()
        if current_depth >= max_depth:
            continue
        _, in_rels = graph.detailed_relations(current_id)
        for rel, caller in in_rels:
            if rel.relation not in CALL_RELATIONS:
                continue
            next_depth = current_depth + 1
            witness = CallerWitness(
                source_id=rel.source,
                target_id=rel.target,
                relation=rel.relation,
                direction="caller",
                confidence=rel.confidence,
                source_location=rel.source_location,
            )
            if caller.id not in visited:
                visited[caller.id] = next_depth
                discovered[caller.id] = (next_depth, caller, witness)
                queue.append((caller.id, next_depth))
            elif caller.id in discovered:
                prev_depth, prev_node, prev_witness = discovered[caller.id]
                if prev_depth == next_depth and _relation_rank(rel) > _confidence_rank(
                    prev_witness.confidence
                ):
                    discovered[caller.id] = (prev_depth, prev_node, witness)
    return discovered


def _confidence_rank(confidence: str | None) -> int:
    key = confidence.upper() if isinstance(confidence, str) else None
    return _CONFIDENCE_PRIORITY.get(key, 1)


def _relation_rank(rel: GraphRelation) -> int:
    return _confidence_rank(rel.confidence)


def _realizes(patterns: Sequence[str], path: str) -> bool:
    for pattern in patterns:
        try:
            if matched(pattern, [path]):
                return True
        except PatternError:  # `pattern-invalid` reports it
            continue
    return False


def _touched(facts: ModelFacts, path: str, element: str) -> Touched:
    """The requirements the element satisfies or a case of it verifies, the cases of it (its
    subject) or that verify what it satisfies, and the specifications attached to it."""
    satisfied = {s.requirement for s in facts.satisfactions if s.by == element}
    its_cases = [case for case in facts.cases if case.subject == element]
    requirements = satisfied | {name for case in its_cases for name in case.verifies}
    cases = {case.qualified_name for case in its_cases} | {
        case.qualified_name for case in facts.cases if satisfied & set(case.verifies)
    }
    specifications = {mark.module for mark in facts.specifications if element in mark.about}
    return Touched(
        path,
        element,
        tuple(sorted(requirements)),
        tuple(sorted(cases)),
        tuple(sorted(specifications)),
    )
