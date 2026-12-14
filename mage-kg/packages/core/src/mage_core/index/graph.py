"""The code graph as graphify wrote it, and the `GraphStore` port that serves the code map from it.

The graph is graphify's: its node ids, its relations and their names. MAGE adds nothing to it; a
node's kind and language are worked out when the graph is read, the same way for every language.
`LoadedGraph` is one repository's graph in memory, with its code map built once; every store
keeps one per repository, so they all build the same code map.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from posixpath import dirname
from typing import Literal, Protocol, get_args

from mage_core.graphs import analyse
from mage_core.index.model import VersionLabel
from mage_core.repositories import RepositoryId

NodeKind = Literal["file", "class", "function", "symbol", "external"]
NODE_KINDS: tuple[NodeKind, ...] = get_args(NodeKind)
ExitKind = Literal["return", "throw", "catch", "end"]
ObservationKind = Literal["assert", "verify", "raises"]

IMPORT_RELATIONS = frozenset({"imports", "imports_from"})
"""graphify's import relations, which the code map folds onto the files at their two ends."""
CONTAINS = "contains"

_NO_CONTENT_HASH = "-"
"""The code map needs only `analyse`'s cycles and levels, which no content hash changes."""


@dataclass(frozen=True)
class NodeExit:
    """An AST-extracted exit point of a callable graph node."""

    line: int  # 1-based, in the file
    kind: ExitKind
    text: str  # the source line as written, stripped


@dataclass(frozen=True)
class NodeObservation:
    """An AST-extracted test observation of a graph node."""

    line: int  # 1-based, in the file
    kind: ObservationKind
    text: str  # the source line as written, stripped


@dataclass(frozen=True)
class GraphNode:
    id: str
    label: str
    kind: NodeKind
    language: str | None
    file: str | None
    """Relative to the repository; `None` for an external."""
    line: int | None
    end_line: int | None = None
    exits: tuple[NodeExit, ...] = ()
    observations: tuple[NodeObservation, ...] = ()


@dataclass(frozen=True)
class GraphRelation:
    source: str
    target: str
    relation: str
    """graphify's name for it (`calls`, `imports`, `contains`, `method`, …)."""
    confidence: str | None = None
    confidence_score: float | None = None
    source_location: str | None = None


@dataclass(frozen=True)
class CodeGraph:
    """The frozen graph of a run as it is: every node and every relation."""

    nodes: tuple[GraphNode, ...]
    relations: tuple[GraphRelation, ...]


def node_extents(graph: CodeGraph) -> dict[str, tuple[int, int]]:
    """Each non-file node of `graph` that has a file and start line, mapped to `(first, end)`
    with `end` exclusive (1-based)."""
    return {
        node.id: (node.line, (node.end_line if node.end_line is not None else node.line) + 1)
        for node in graph.nodes
        if node.file is not None and node.kind != "file" and node.line is not None
    }


@dataclass(frozen=True)
class FileImport:
    """The import relations from one file's nodes to another file's: `source` and `target` are
    file paths, and `count` is how many relations were folded into the pair."""

    source: str
    target: str
    count: int


@dataclass(frozen=True)
class CodeMap:
    version_label: VersionLabel
    folders: tuple[str, ...]
    """Every folder that holds a file of the graph, directly or below, sorted."""
    nodes: tuple[GraphNode, ...]
    """The files and the symbols inside them (every node but the externals), by id."""
    imports: tuple[FileImport, ...]
    """By `(source, target)`; an import within one file is none."""
    counts: Mapping[NodeKind, int]
    """Every node of the graph by kind, externals included; every kind has a count."""
    cycles: tuple[tuple[str, ...], ...]
    """The files that import each other round, from `mage_core.graphs.analyse`."""
    levels: Mapping[str, int]
    """Each file's level over the file imports, from `mage_core.graphs.analyse`."""


@dataclass(frozen=True)
class NodeDetails:
    node: GraphNode
    contains: tuple[GraphNode, ...]
    """The nodes it `contains`, by id."""
    relations_out: tuple[tuple[str, GraphNode], ...]
    """Every other relation from it, as (relation, the other end), by relation then id."""
    relations_in: tuple[tuple[str, GraphNode], ...]
    """Every relation to it, `contains` included, as (relation, the other end)."""


@dataclass(frozen=True)
class GraphSnapshot:
    """An immutable, stat-stamped snapshot of a loaded `graph.json`."""

    version_label: VersionLabel
    loaded_graph: LoadedGraph
    graph_path: Path
    stat_stamp: tuple[int, int]


class IndexSupersededError(RuntimeError):
    """A pinned `GraphSnapshot`'s `graph.json` changed on disk before the read completed."""

    def __init__(
        self, repository_id: RepositoryId, version_label: VersionLabel, graph_path: Path
    ) -> None:
        self.repository_id = repository_id
        self.version_label = version_label
        self.graph_path = graph_path
        super().__init__(
            f"graph snapshot for {repository_id} ({version_label}) superseded at {graph_path}"
        )


class GraphDigestMismatch(RuntimeError):
    """A `graph.json` file's SHA-256 did not match the expected index record digest."""

    def __init__(
        self,
        repository_id: RepositoryId,
        graph_path: Path,
        expected_sha256: str,
        actual_sha256: str,
    ) -> None:
        self.repository_id = repository_id
        self.graph_path = graph_path
        self.expected_sha256 = expected_sha256
        self.actual_sha256 = actual_sha256
        super().__init__(
            f"graph digest mismatch for {repository_id} at {graph_path}: "
            f"expected {expected_sha256}, got {actual_sha256}"
        )


class GraphStore(Protocol):
    async def load(
        self,
        repository_id: RepositoryId,
        version_label: VersionLabel,
        graph_file: Path,
        *,
        expected_sha256: str | None = None,
    ) -> None: ...

    async def snapshot(self, repository_id: RepositoryId) -> GraphSnapshot | None: ...

    async def version(self, repository_id: RepositoryId) -> VersionLabel | None: ...

    async def code_map(self, repository_id: RepositoryId) -> CodeMap | None: ...

    async def node(self, repository_id: RepositoryId, node_id: str) -> NodeDetails | None: ...

    async def search(
        self, repository_id: RepositoryId, text: str, *, limit: int
    ) -> tuple[GraphNode, ...]: ...

    async def search_snapshot(
        self, snapshot: GraphSnapshot, text: str, *, limit: int
    ) -> tuple[GraphNode, ...] | None: ...

    async def drop(self, repository_id: RepositoryId) -> None: ...

    async def close(self) -> None: ...


class LoadedGraph:
    """One repository's graph in memory. A relation naming a node the graph lacks is left out."""

    def __init__(
        self,
        version_label: VersionLabel,
        nodes: Iterable[GraphNode],
        relations: Iterable[GraphRelation],
    ) -> None:
        self._nodes = {node.id: node for node in nodes}
        known = [r for r in relations if r.source in self._nodes and r.target in self._nodes]
        self._relations = tuple(known)
        self._out: defaultdict[str, set[tuple[str, str]]] = defaultdict(set)
        self._in: defaultdict[str, set[tuple[str, str]]] = defaultdict(set)
        self._out_detailed: defaultdict[str, list[GraphRelation]] = defaultdict(list)
        self._in_detailed: defaultdict[str, list[GraphRelation]] = defaultdict(list)
        for relation in known:
            self._out[relation.source].add((relation.relation, relation.target))
            self._in[relation.target].add((relation.relation, relation.source))
            self._out_detailed[relation.source].append(relation)
            self._in_detailed[relation.target].append(relation)
        self.code_map = _code_map(version_label, self._nodes.values(), known)

    @property
    def nodes(self) -> Iterable[GraphNode]:
        return self._nodes.values()

    @property
    def relations(self) -> tuple[GraphRelation, ...]:
        return self._relations

    def node(self, node_id: str) -> NodeDetails | None:
        node = self._nodes.get(node_id)
        if node is None:
            return None
        out = sorted(self._out[node_id])
        return NodeDetails(
            node=node,
            contains=tuple(self._nodes[other] for relation, other in out if relation == CONTAINS),
            relations_out=tuple(
                (relation, self._nodes[other]) for relation, other in out if relation != CONTAINS
            ),
            relations_in=tuple(
                (relation, self._nodes[other]) for relation, other in sorted(self._in[node_id])
            ),
        )

    def detailed_relations(
        self, node_id: str
    ) -> tuple[
        tuple[tuple[GraphRelation, GraphNode], ...],
        tuple[tuple[GraphRelation, GraphNode], ...],
    ]:
        """Outgoing and incoming relations of `node_id`, preserving multi-site entries."""
        if node_id not in self._nodes:
            return ((), ())
        out_rels = tuple(
            (relation, self._nodes[relation.target])
            for relation in sorted(self._out_detailed[node_id], key=_relation_sort_key)
        )
        in_rels = tuple(
            (relation, self._nodes[relation.source])
            for relation in sorted(self._in_detailed[node_id], key=_relation_sort_key)
        )
        return (out_rels, in_rels)

    def nodes_of(self, node_ids: Iterable[str]) -> tuple[GraphNode, ...]:
        """The nodes of `node_ids` this graph holds, in the order given."""
        return tuple(self._nodes[i] for i in node_ids if i in self._nodes)


def _relation_sort_key(relation: GraphRelation) -> tuple[str, str, str, str, str, float]:
    return (
        relation.relation,
        relation.source,
        relation.target,
        relation.source_location or "",
        relation.confidence or "",
        relation.confidence_score if relation.confidence_score is not None else -1.0,
    )


def _code_map(
    version_label: VersionLabel, nodes: Iterable[GraphNode], relations: Iterable[GraphRelation]
) -> CodeMap:
    by_id = {node.id: node for node in nodes}
    files = sorted({node.file for node in by_id.values() if node.file is not None})
    folders = {folder for file in files for folder in _folders_above(file)}
    folded = Counter(
        (source, target)
        for relation in relations
        if relation.relation in IMPORT_RELATIONS
        and (source := by_id[relation.source].file) is not None
        and (target := by_id[relation.target].file) is not None
        and source != target
    )
    analysis = analyse(files, folded, dict.fromkeys(files, _NO_CONTENT_HASH))
    counts = Counter(node.kind for node in by_id.values())
    return CodeMap(
        version_label=version_label,
        folders=tuple(sorted(folders)),
        nodes=tuple(by_id[node_id] for node_id in sorted(by_id) if by_id[node_id].file),
        imports=tuple(FileImport(s, t, count) for (s, t), count in sorted(folded.items())),
        counts={kind: counts[kind] for kind in NODE_KINDS},
        cycles=analysis.sccs,
        levels=analysis.levels,
    )


def _folders_above(file: str) -> Iterable[str]:
    folder = dirname(file)
    while folder:
        yield folder
        folder = dirname(folder)
