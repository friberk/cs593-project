"""The order in which sibling pieces run (spec section 11.2).

A piece that uses another runs after it, pieces in a cycle run side by side, and pieces with no tie
between them run together in the first wave. The order is networkx's own: the condensation, then its
topological generations.
"""

from collections.abc import Iterable, Sequence

import networkx as nx


def waves(pieces: Sequence[str], uses: Iterable[tuple[str, str]]) -> list[list[str]]:
    """The waves of `pieces`; an edge `(a, b)` means "a uses b", so b runs first.

    A use of a name that is not a piece, and a piece's use of itself, are ignored. Each wave is
    sorted, and the answer does not depend on the order of the inputs.
    """
    graph: nx.DiGraph[str] = nx.DiGraph()
    graph.add_nodes_from(sorted(set(pieces)))
    graph.add_edges_from((a, b) for a, b in uses if a != b and a in graph and b in graph)
    condensed = nx.condensation(graph)
    return [
        sorted(member for node in generation for member in condensed.nodes[node]["members"])
        for generation in nx.topological_generations(condensed.reverse())
    ]
