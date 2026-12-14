"""What a test file observes, read from the frozen code graph (`mage_core.index.graph`): the
lines on which a test checks something, each in the test function it lies in. No IO.

AST observations (`assert`, `verify`, `raises`) are extracted once at index time by
`mage_indexing.ast_spans` and stored on `GraphNode.observations`. This module projects them into
`Observation` records keyed by path and test symbol."""

from collections.abc import Iterable
from dataclasses import dataclass

from mage_core.index.graph import CodeGraph
from mage_core.index.graph import ObservationKind as ObservationKind

from mage_modeling.specs.names import symbol_token


@dataclass(frozen=True)
class Observation:
    path: str
    line: int  # 1-based, in the file
    test: str | None  # the function it lies in, as the graph names it; None outside every one
    kind: ObservationKind
    text: str  # the line as written, stripped


def file_observations(graph: CodeGraph, path: str) -> tuple[Observation, ...]:
    """The AST-extracted observations of the test file `path` stored on `graph.nodes`."""
    found = [
        Observation(
            path=path,
            line=obs.line,
            test=None if node.kind == "file" else symbol_token(node.label),
            kind=obs.kind,
            text=obs.text,
        )
        for node in graph.nodes
        if node.file == path
        for obs in node.observations
    ]
    found.sort(key=lambda o: (o.line, o.kind, o.text))
    return tuple(found)


def all_observations(graph: CodeGraph, paths: Iterable[str]) -> tuple[Observation, ...]:
    """All AST-extracted observations across `paths`, ordered by file then `(line, kind, text)`."""
    return tuple(o for path in sorted(set(paths)) for o in file_observations(graph, path))


def observations_by_file(
    graph: CodeGraph, paths: Iterable[str]
) -> dict[str, tuple[Observation, ...]]:
    """AST-extracted observations keyed by path for each path in `paths`."""
    return {path: file_observations(graph, path) for path in sorted(set(paths))}
