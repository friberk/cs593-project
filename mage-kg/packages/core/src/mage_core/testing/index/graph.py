"""Test support for the `GraphStore` port: the small repository its contract is written against,
an in-memory fake and the contract every store meets.

`SMALL_REPOSITORY` is the folder the graphify adapter's tests index, and the one every store's
contract loads: two Python files (a call, two imports, a class with a method), one TypeScript
file, a Markdown file and a file the walk drops (`.env`).
`SMALL_GRAPH` is the graph graphify 0.9.105 writes for it, as a store reads it, for the fake.

Each adapter's tests subclass `GraphStoreContract` as `Test<Adapter>Contract` and override
`store` (an empty store, closed after the test), `graph_file` (the small repository's graph) and
`empty_graph_file` (the graph of a folder with no code).
"""

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from mage_core.index.graph import (
    CodeMap,
    FileImport,
    GraphDigestMismatch,
    GraphNode,
    GraphRelation,
    GraphSnapshot,
    GraphStore,
    IndexSupersededError,
    LoadedGraph,
    NodeDetails,
    NodeExit,
    NodeKind,
    NodeObservation,
)
from mage_core.index.model import VersionLabel
from mage_core.repositories import RepositoryId

SMALL_REPOSITORY: Mapping[str, str] = {
    "app/main.py": "from app.pay import charge\n\n\ndef run():\n    return charge()\n",
    "app/pay.py": (
        "def charge():\n    return 1\n\n\nclass Card:\n    def valid(self):\n        return True\n"
    ),
    "web/view.ts": "export function view(): string {\n  return 'v';\n}\n",
    "README.md": "# repo\n",
    ".env": "KEY=abc\n",
}


def write_small_repository(root: Path) -> Path:
    """Write `SMALL_REPOSITORY` into `root` (created) and return `root`."""
    for relative, text in SMALL_REPOSITORY.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


type GraphContent = tuple[tuple[GraphNode, ...], tuple[GraphRelation, ...]]


def _node(
    node_id: str,
    label: str,
    kind: NodeKind,
    file: str,
    line: int,
    language: str = "python",
    *,
    end_line: int | None = None,
    exits: tuple[NodeExit, ...] = (),
    observations: tuple[NodeObservation, ...] = (),
) -> GraphNode:
    return GraphNode(
        id=node_id,
        label=label,
        kind=kind,
        language=language,
        file=file,
        line=line,
        end_line=end_line,
        exits=exits,
        observations=observations,
    )


SMALL_GRAPH: GraphContent = (
    (
        _node("app_pay_card", "Card", "class", "app/pay.py", 5, end_line=7),
        _node(
            "app_main_run",
            "run()",
            "function",
            "app/main.py",
            4,
            end_line=5,
            exits=(NodeExit(5, "return", "return charge()"),),
        ),
        _node(
            "app_pay_charge",
            "charge()",
            "function",
            "app/pay.py",
            1,
            end_line=2,
            exits=(NodeExit(2, "return", "return 1"),),
        ),
        _node(
            "app_pay_card_valid",
            ".valid()",
            "function",
            "app/pay.py",
            6,
            end_line=7,
            exits=(NodeExit(7, "return", "return True"),),
        ),
        _node(
            "web_view_view",
            "view()",
            "function",
            "web/view.ts",
            1,
            "typescript",
            end_line=3,
            exits=(NodeExit(2, "return", "return 'v';"),),
        ),
        _node("app_main", "main.py", "file", "app/main.py", 1),
        _node("app_pay", "pay.py", "file", "app/pay.py", 1),
        _node("web_view", "view.ts", "file", "web/view.ts", 1, "typescript"),
    ),
    (
        GraphRelation("app_main_run", "app_pay_charge", "calls"),
        GraphRelation("app_main", "app_pay_charge", "imports"),
        GraphRelation("app_main", "app_pay", "imports_from"),
        GraphRelation("app_main", "app_main_run", "contains"),
        GraphRelation("app_pay", "app_pay_charge", "contains"),
        GraphRelation("app_pay", "app_pay_card", "contains"),
        GraphRelation("web_view", "web_view_view", "contains"),
        GraphRelation("app_pay_card", "app_pay_card_valid", "method"),
    ),
)
EMPTY_GRAPH: GraphContent = ((), ())


@dataclass
class FakeGraphStore:
    """A `GraphStore` over graphs held in memory: `files` maps each graph file it can load to the
    graph it holds. Search ranks a label equal to the text first, then one that starts with it,
    then one that holds it (case folded, a label's `.` and `()` left off), shorter labels first."""

    files: Mapping[Path, GraphContent] = field(default_factory=dict[Path, GraphContent])
    digests: dict[Path, str] = field(default_factory=dict[Path, str])
    stamps: dict[Path, tuple[int, int]] = field(default_factory=dict[Path, tuple[int, int]])
    _snapshots: dict[RepositoryId, GraphSnapshot] = field(
        default_factory=dict[RepositoryId, GraphSnapshot]
    )

    async def load(
        self,
        repository_id: RepositoryId,
        version_label: VersionLabel,
        graph_file: Path,
        *,
        expected_sha256: str | None = None,
    ) -> None:
        if graph_file not in self.files:
            raise FileNotFoundError(graph_file)
        if expected_sha256 is not None:
            actual = self.digests.get(graph_file, "")
            if actual != expected_sha256:
                raise GraphDigestMismatch(repository_id, graph_file, expected_sha256, actual)
        nodes, relations = self.files[graph_file]
        loaded = LoadedGraph(version_label, nodes, relations)
        stamp = self.stamps.get(graph_file, (0, 0))
        self._snapshots[repository_id] = GraphSnapshot(version_label, loaded, graph_file, stamp)

    async def snapshot(self, repository_id: RepositoryId) -> GraphSnapshot | None:
        return self._snapshots.get(repository_id)

    async def version(self, repository_id: RepositoryId) -> VersionLabel | None:
        snap = self._snapshots.get(repository_id)
        return snap.version_label if snap else None

    async def code_map(self, repository_id: RepositoryId) -> CodeMap | None:
        snap = self._snapshots.get(repository_id)
        return snap.loaded_graph.code_map if snap else None

    async def node(self, repository_id: RepositoryId, node_id: str) -> NodeDetails | None:
        snap = self._snapshots.get(repository_id)
        return snap.loaded_graph.node(node_id) if snap else None

    async def search(
        self, repository_id: RepositoryId, text: str, *, limit: int
    ) -> tuple[GraphNode, ...]:
        snap = self._snapshots.get(repository_id)
        if snap is None:
            return ()
        found = await self.search_snapshot(snap, text, limit=limit)
        if found is None:
            raise IndexSupersededError(repository_id, snap.version_label, snap.graph_path)
        return found

    async def search_snapshot(
        self, snapshot: GraphSnapshot, text: str, *, limit: int
    ) -> tuple[GraphNode, ...] | None:
        if (
            snapshot.graph_path not in self.files
            or self.stamps.get(snapshot.graph_path, (0, 0)) != snapshot.stat_stamp
        ):
            return None
        needle = text.strip().casefold()
        if not needle or limit <= 0:
            return ()
        ranked: list[tuple[int, int, str, GraphNode]] = []
        for node in snapshot.loaded_graph.nodes:
            name = node.label.removeprefix(".").removesuffix("()").casefold()
            tier = 0 if name == needle else 1 if name.startswith(needle) else 2
            if needle in name:
                ranked.append((tier, len(node.label), node.id, node))
        return tuple(node for *_, node in sorted(ranked)[:limit])

    async def drop(self, repository_id: RepositoryId) -> None:
        self._snapshots.pop(repository_id, None)

    async def close(self) -> None:
        self._snapshots.clear()


V1 = VersionLabel("v1")
V2 = VersionLabel("v2")


class GraphStoreContract:
    """Behaviour every `GraphStore` must show, over the small repository's graph."""

    @pytest.fixture
    def store(self) -> AsyncIterator[GraphStore]:
        raise NotImplementedError("override with an empty store, closed after the test")

    @pytest.fixture
    def graph_file(self) -> Path:
        raise NotImplementedError("override with the graph file of SMALL_REPOSITORY")

    @pytest.fixture
    def empty_graph_file(self) -> Path:
        raise NotImplementedError("override with the graph file of a folder with no code")

    async def test_version_is_none_before_a_load(self, store: GraphStore) -> None:
        assert await store.version("r1") is None
        assert await store.code_map("r1") is None

    async def test_a_loaded_graph_gives_its_code_map(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        code_map = await store.code_map("r1")

        assert await store.version("r1") == V1
        assert code_map is not None
        assert code_map.version_label == V1

    async def test_the_code_map_lists_folders_files_and_symbols(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        code_map = await _code_map(store)

        assert code_map.folders == ("app", "web")
        assert {(n.file, n.language) for n in code_map.nodes if n.kind == "file"} == {
            ("app/main.py", "python"),
            ("app/pay.py", "python"),
            ("web/view.ts", "typescript"),
        }
        assert {(n.label, n.kind, n.file) for n in code_map.nodes if n.kind != "file"} == {
            ("Card", "class", "app/pay.py"),
            ("charge()", "function", "app/pay.py"),
            (".valid()", "function", "app/pay.py"),
            ("run()", "function", "app/main.py"),
            ("view()", "function", "web/view.ts"),
        }

    async def test_counts_are_by_kind(self, store: GraphStore, graph_file: Path) -> None:
        await store.load("r1", V1, graph_file)

        code_map = await _code_map(store)

        assert dict(code_map.counts) == {
            "file": 3,
            "class": 1,
            "function": 4,
            "symbol": 0,
            "external": 0,
        }

    async def test_imports_are_folded_onto_their_files(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        code_map = await _code_map(store)

        # `from app.pay import charge` is graphify's `imports` of charge() and `imports_from`
        # of pay.py
        assert code_map.imports == (FileImport("app/main.py", "app/pay.py", 2),)

    async def test_levels_and_cycles_come_from_the_file_imports(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        code_map = await _code_map(store)

        assert dict(code_map.levels) == {"app/main.py": 1, "app/pay.py": 0, "web/view.ts": 0}
        assert code_map.cycles == ()

    async def test_a_node_lists_what_it_contains_and_its_relations(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)
        ids = {n.label: n.id for n in (await _code_map(store)).nodes}

        pay = await store.node("r1", ids["pay.py"])
        run = await store.node("r1", ids["run()"])
        charge = await store.node("r1", ids["charge()"])

        assert pay is not None
        assert [n.label for n in pay.contains] == ["Card", "charge()"]
        assert run is not None
        assert run.node.label == "run()"
        assert [(r, n.label) for r, n in run.relations_out] == [("calls", "charge()")]
        assert [(r, n.label) for r, n in run.relations_in] == [("contains", "main.py")]
        assert charge is not None
        assert [(r, n.label) for r, n in charge.relations_in] == [
            ("calls", "run()"),
            ("contains", "pay.py"),
            ("imports", "main.py"),
        ]

    async def test_an_unknown_node_is_none(self, store: GraphStore, graph_file: Path) -> None:
        await store.load("r1", V1, graph_file)

        assert await store.node("r1", "no-such-node") is None
        assert await store.node("r2", "app_pay") is None

    async def test_search_returns_nodes_best_first(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        found = await store.search("r1", "charge", limit=5)

        assert found[0].label == "charge()"
        assert len(await store.search("r1", "a", limit=2)) <= 2

    async def test_search_with_no_match_is_empty(self, store: GraphStore, graph_file: Path) -> None:
        await store.load("r1", V1, graph_file)

        assert await store.search("r1", "zzzqqq", limit=5) == ()
        assert await store.search("r2", "charge", limit=5) == ()

    async def test_a_second_load_replaces_the_first(
        self, store: GraphStore, graph_file: Path, empty_graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        await store.load("r1", V2, empty_graph_file)

        code_map = await _code_map(store)
        assert await store.version("r1") == V2
        assert code_map.nodes == ()
        assert await store.search("r1", "charge", limit=5) == ()

    async def test_drop_forgets_the_repository(self, store: GraphStore, graph_file: Path) -> None:
        await store.load("r1", V1, graph_file)
        ids = {n.label: n.id for n in (await _code_map(store)).nodes}

        await store.drop("r1")

        assert await store.version("r1") is None
        assert await store.code_map("r1") is None
        assert await store.node("r1", ids["run()"]) is None
        assert await store.search("r1", "charge", limit=5) == ()

    async def test_an_empty_graph_gives_an_empty_code_map(
        self, store: GraphStore, empty_graph_file: Path
    ) -> None:
        await store.load("r1", V1, empty_graph_file)

        code_map = await _code_map(store)

        assert code_map.version_label == V1
        assert code_map.folders == ()
        assert code_map.nodes == ()
        assert code_map.imports == ()
        assert code_map.cycles == ()
        assert dict(code_map.levels) == {}
        assert set(code_map.counts.values()) == {0}

    async def test_graphs_of_two_repositories_do_not_mix(
        self, store: GraphStore, graph_file: Path, empty_graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)
        await store.load("r2", V2, empty_graph_file)

        await store.drop("r2")

        assert await store.version("r1") == V1
        assert len((await _code_map(store)).nodes) == 8

    async def test_snapshot_is_none_before_load_and_pinned_after_load(
        self, store: GraphStore, graph_file: Path
    ) -> None:
        assert await store.snapshot("r1") is None

        await store.load("r1", V1, graph_file)
        snap = await store.snapshot("r1")

        assert snap is not None
        assert snap.version_label == V1
        assert snap.graph_path == graph_file
        found = await store.search_snapshot(snap, "charge", limit=5)
        assert found is not None
        assert found[0].label == "charge()"

    async def test_mismatched_expected_sha256_refuses_to_replace_prior_graph(
        self, store: GraphStore, graph_file: Path, empty_graph_file: Path
    ) -> None:
        await store.load("r1", V1, graph_file)

        with pytest.raises(GraphDigestMismatch):
            await store.load("r1", V2, empty_graph_file, expected_sha256="0" * 64)

        assert await store.version("r1") == V1
        snap = await store.snapshot("r1")
        assert snap is not None
        assert snap.graph_path == graph_file


async def _code_map(store: GraphStore, repository_id: RepositoryId = "r1") -> CodeMap:
    code_map = await store.code_map(repository_id)
    assert code_map is not None
    return code_map
