"""Graph functions over a dependency graph: cycles, levels and cone hashes.

`analyse` is pure and canonical: its result depends only on the graph's ids, edges and content
hashes, never on the order they arrive in or on rustworkx's node indices. This is the only module
that imports rustworkx, and nothing rustworkx-shaped leaves it.
"""

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import rustworkx as rx

_CONE_VERSION = "magetk-cone-v1"


@dataclass(frozen=True, slots=True)
class GraphAnalysis:
    """What `analyse` finds. A component is named by its smallest member.

    `sccs` lists the components of two or more nodes (members sorted, components sorted by name);
    `component_of` maps every node to its component's name (a node alone is its own); `levels` and
    `cone_hashes` map every node to its component's longest-path level and cone hash.
    """

    sccs: tuple[tuple[str, ...], ...]
    component_of: Mapping[str, str]
    levels: Mapping[str, int]
    cone_hashes: Mapping[str, str]


def analyse(
    nodes: Iterable[str],
    edges: Iterable[tuple[str, str]],
    content_hashes: Mapping[str, str],
) -> GraphAnalysis:
    """Analyse the graph whose edge `a -> b` means `a` depends on `b`.

    Self-loops are ignored and a repeated edge counts once. An edge naming an unknown node, or a
    node without a content hash (or one that is empty or holds a newline), raises `ValueError`.

    A component's level is 0 when it depends on nothing, else 1 plus the highest level among what it
    depends on. Its cone hash covers its members' content hashes and the cone hashes of what it
    depends on (never ids), so it survives relabelling.
    """
    ordered = sorted(set(nodes))
    known = set(ordered)
    for node in ordered:
        if node not in content_hashes:
            raise ValueError(f"node {node!r} has no content hash")
        if not content_hashes[node] or "\n" in content_hashes[node]:
            # the cone hash joins hashes with newlines, so each must be non-empty and one line
            raise ValueError(f"node {node!r} has a content hash that is empty or holds a newline")
    dependencies: set[tuple[str, str]] = set()
    for source, target in edges:
        for end in (source, target):
            if end not in known:
                raise ValueError(f"edge {source!r} -> {target!r} names unknown node {end!r}")
        if source != target:
            dependencies.add((source, target))

    index = {node: position for position, node in enumerate(ordered)}
    graph: rx.PyDiGraph[str, None] = rx.PyDiGraph()
    graph.add_nodes_from(ordered)
    graph.add_edges_from_no_data(
        [(index[source], index[target]) for source, target in sorted(dependencies)]
    )

    groups = sorted(
        (sorted(ordered[position] for position in group))
        for group in rx.strongly_connected_components(graph)
    )
    component_of = {member: group[0] for group in groups for member in group}
    sccs = tuple(tuple(group) for group in groups if len(group) > 1)

    names = [group[0] for group in groups]
    position_of = {name: position for position, name in enumerate(names)}
    condensation: rx.PyDiGraph[str, None] = rx.PyDiGraph()
    condensation.add_nodes_from(names)
    component_edges = {
        (component_of[source], component_of[target])
        for source, target in dependencies
        if component_of[source] != component_of[target]
    }
    condensation.add_edges_from_no_data(
        [(position_of[source], position_of[target]) for source, target in sorted(component_edges)]
    )

    level_of: dict[str, int] = {}
    cone_of: dict[str, str] = {}
    members_of = {group[0]: group for group in groups}
    # dependencies come after their dependants in topological order, so walk it backwards
    for position in reversed(rx.topological_sort(condensation)):
        name = names[position]
        depends_on = sorted(
            names[successor] for successor in condensation.successor_indices(position)
        )
        level_of[name] = 1 + max(level_of[other] for other in depends_on) if depends_on else 0
        parts = [
            "\n".join(sorted(content_hashes[member] for member in members_of[name])),
            "\n".join(sorted(cone_of[other] for other in depends_on)),
        ]
        cone_of[name] = hashlib.sha256(
            (_CONE_VERSION + "\n" + "\n".join(parts)).encode()
        ).hexdigest()

    return GraphAnalysis(
        sccs=sccs,
        component_of=component_of,
        levels={node: level_of[component_of[node]] for node in ordered},
        cone_hashes={node: cone_of[component_of[node]] for node in ordered},
    )
