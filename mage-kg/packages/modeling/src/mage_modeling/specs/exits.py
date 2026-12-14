"""The exits of a code symbol, carried from the code graph's AST enrichment
(`mage_core.index.graph`). No IO.

Each callable node of `CodeGraph` carries its AST-extracted `exits` (`NodeExit` of kind
`"return"`, `"throw"`, `"catch"`, or `"end"`) and `end_line`. This module re-exports
`Exit`, `ExitKind`, and `node_extents`, and computes the ways in of a part (`way_in_exits`)."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from mage_core.index.graph import CodeGraph, ExitKind, NodeExit, node_extents

from mage_modeling.specs.names import symbol_token

Exit = NodeExit
__all__ = ["Exit", "ExitKind", "SymbolExits", "constructors", "node_extents", "way_in_exits"]

_CALLS = frozenset({"calls", "indirect_call"})


@dataclass(frozen=True)
class SymbolExits:
    """A function of the code with its exits."""

    path: str
    symbol: str  # as a `@code` tie names it
    line: int
    exits: tuple[Exit, ...]


def constructors(graph: CodeGraph) -> frozenset[str]:
    """The ids of the graph's constructors: a function named `__init__` (Python), or a method
    named as the class it is a method of (Java)."""
    nodes = {node.id: node for node in graph.nodes}
    classes = {node.id: symbol_token(node.label) for node in graph.nodes if node.kind == "class"}
    named = {
        relation.target
        for relation in graph.relations
        if relation.relation == "method"
        and relation.source in classes
        and relation.target in nodes
        and symbol_token(nodes[relation.target].label) == classes[relation.source]
    }
    python = {
        node.id
        for node in graph.nodes
        if node.kind == "function" and symbol_token(node.label) == "__init__"
    }
    return frozenset(named | python)


def way_in_exits(
    graph: CodeGraph, files: frozenset[str], texts: Mapping[str, str] | None = None
) -> tuple[SymbolExits, ...]:
    """The ways into the code of `files` with their exits: each function of those files that a
    node of another file calls, or that nothing in the graph calls (a handler a framework
    calls), by path and line. When `texts` is given, only files present in `texts` are included.
    A constructor (`constructors`) is a way in only when a node of another file is shown calling
    it: the graph shows no call into one, so that nothing calls it says nothing."""
    callers: dict[str, set[str | None]] = defaultdict(set)
    files_of = {node.id: node.file for node in graph.nodes}
    for relation in graph.relations:
        if relation.relation in _CALLS:
            callers[relation.target].add(files_of.get(relation.source))
    built = constructors(graph)
    found: list[SymbolExits] = []
    for node in graph.nodes:
        if node.kind != "function" or node.file not in files or node.line is None:
            continue
        calling = callers.get(node.id, set())
        if node.id in built and not calling - files:
            continue  # a constructor no other part is shown calling
        if calling and calling <= files:
            continue  # called from inside the part only
        if texts is not None and node.file not in texts:
            continue
        found.append(SymbolExits(node.file, symbol_token(node.label), node.line, node.exits))
    return tuple(sorted(found, key=lambda f: (f.path, f.line, f.symbol)))
