from collections.abc import Mapping
from dataclasses import dataclass

from hypothesis import given
from hypothesis import strategies as st
from mage_core.graphs import analyse

_MAX_NODES = 30


@dataclass(frozen=True)
class _Graph:
    nodes: list[str]
    edges: list[tuple[str, str]]
    hashes: dict[str, str]


@st.composite
def _graphs(draw: st.DrawFn) -> _Graph:
    count = draw(st.integers(min_value=0, max_value=_MAX_NODES))
    nodes = [f"n{position:02d}" for position in range(count)]
    if not nodes:
        return _Graph([], [], {})
    node = st.sampled_from(nodes)
    # self-loops and repeated edges are allowed: the function must ignore them
    edges = draw(st.lists(st.tuples(node, node), max_size=3 * count))
    hashes = {name: draw(st.text("abc", min_size=1, max_size=3)) for name in nodes}
    return _Graph(nodes, edges, hashes)


def _tarjan(graph: _Graph) -> set[frozenset[str]]:
    """A plain recursive Tarjan, the reference the library is held to."""
    successors: dict[str, set[str]] = {name: set() for name in graph.nodes}
    for source, target in graph.edges:
        successors[source].add(target)
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    found: set[frozenset[str]] = set()

    def visit(name: str) -> None:
        index[name] = low[name] = len(index)
        stack.append(name)
        on_stack.add(name)
        for other in sorted(successors[name]):
            if other not in index:
                visit(other)
                low[name] = min(low[name], low[other])
            elif other in on_stack:
                low[name] = min(low[name], index[other])
        if low[name] == index[name]:
            members: set[str] = set()
            while True:
                top = stack.pop()
                on_stack.discard(top)
                members.add(top)
                if top == name:
                    break
            found.add(frozenset(members))

    for name in graph.nodes:
        if name not in index:
            visit(name)
    return found


def _reaching(graph: _Graph, changed: str) -> set[str]:
    """Every node that depends on `changed`, directly or not (and `changed` itself)."""
    dependants: dict[str, set[str]] = {name: set() for name in graph.nodes}
    for source, target in graph.edges:
        dependants[target].add(source)
    seen = {changed}
    pending = [changed]
    while pending:
        for other in dependants[pending.pop()]:
            if other not in seen:
                seen.add(other)
                pending.append(other)
    return seen


def _as_ordered(mapping: Mapping[str, object]) -> list[tuple[str, object]]:
    return list(mapping.items())


@given(_graphs(), st.data())
def test_results_do_not_depend_on_input_order(graph: _Graph, data: st.DataObject) -> None:
    # repeated edges change nothing either
    nodes = data.draw(st.permutations(graph.nodes))
    edges = data.draw(st.permutations(graph.edges + graph.edges[:2]))

    expected = analyse(graph.nodes, graph.edges, graph.hashes)
    actual = analyse(nodes, edges, graph.hashes)

    assert actual == expected
    assert _as_ordered(actual.component_of) == _as_ordered(expected.component_of)
    assert _as_ordered(actual.levels) == _as_ordered(expected.levels)
    assert _as_ordered(actual.cone_hashes) == _as_ordered(expected.cone_hashes)


@given(_graphs(), st.data())
def test_relabelling_maps_every_result(graph: _Graph, data: st.DataObject) -> None:
    new_names = data.draw(st.permutations(graph.nodes))
    rename = dict(zip(graph.nodes, new_names, strict=True))
    relabelled = _Graph(
        nodes=[rename[name] for name in graph.nodes],
        edges=[(rename[source], rename[target]) for source, target in graph.edges],
        hashes={rename[name]: value for name, value in graph.hashes.items()},
    )

    before = analyse(graph.nodes, graph.edges, graph.hashes)
    after = analyse(relabelled.nodes, relabelled.edges, relabelled.hashes)

    mapped_sccs = sorted(tuple(sorted(rename[member] for member in scc)) for scc in before.sccs)
    assert list(after.sccs) == mapped_sccs
    for name in graph.nodes:
        group = [
            member
            for member in graph.nodes
            if before.component_of[member] == before.component_of[name]
        ]
        assert after.component_of[rename[name]] == min(rename[member] for member in group)
        assert after.levels[rename[name]] == before.levels[name]
        assert after.cone_hashes[rename[name]] == before.cone_hashes[name]


@given(_graphs())
def test_sccs_match_a_reference_implementation(graph: _Graph) -> None:
    result = analyse(graph.nodes, graph.edges, graph.hashes)

    reference = _tarjan(graph)

    assert {frozenset(scc) for scc in result.sccs} == {
        group for group in reference if len(group) > 1
    }
    for group in reference:
        assert {result.component_of[member] for member in group} == {min(group)}


@given(_graphs())
def test_levels_increase_along_every_edge_between_components(graph: _Graph) -> None:
    result = analyse(graph.nodes, graph.edges, graph.hashes)

    for source, target in graph.edges:
        if result.component_of[source] == result.component_of[target]:
            assert result.levels[source] == result.levels[target]
        else:
            assert result.levels[source] > result.levels[target]


@given(_graphs())
def test_a_level_is_zero_or_one_more_than_the_highest_level_it_depends_on(graph: _Graph) -> None:
    result = analyse(graph.nodes, graph.edges, graph.hashes)

    depends_on: dict[str, set[str]] = {result.component_of[name]: set() for name in graph.nodes}
    for source, target in graph.edges:
        if result.component_of[source] != result.component_of[target]:
            depends_on[result.component_of[source]].add(result.component_of[target])
    level_of = {result.component_of[name]: result.levels[name] for name in graph.nodes}
    for component, others in depends_on.items():
        expected = 1 + max(level_of[other] for other in others) if others else 0
        assert level_of[component] == expected


@given(_graphs(), st.data())
def test_a_change_to_one_content_hash_changes_exactly_the_cones_that_reach_it(
    graph: _Graph, data: st.DataObject
) -> None:
    if not graph.nodes:
        return
    changed = data.draw(st.sampled_from(graph.nodes))
    before = analyse(graph.nodes, graph.edges, graph.hashes)

    after = analyse(
        graph.nodes, graph.edges, {**graph.hashes, changed: graph.hashes[changed] + "!"}
    )

    affected = _reaching(graph, changed)
    for name in graph.nodes:
        assert (after.cone_hashes[name] != before.cone_hashes[name]) == (name in affected)
