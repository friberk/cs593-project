"""`LoadedGraph`'s code map on graphs the contract's small repository does not hold."""

from mage_core.index.graph import (
    CodeGraph,
    FileImport,
    GraphNode,
    GraphRelation,
    LoadedGraph,
    NodeExit,
    NodeKind,
    NodeObservation,
    ObservationKind,
    node_extents,
)
from mage_core.index.model import VersionLabel


def node(node_id: str, kind: NodeKind = "file", file: str | None = None) -> GraphNode:
    return GraphNode(id=node_id, label=node_id, kind=kind, language=None, file=file, line=None)


def graph(nodes: list[GraphNode], relations: list[GraphRelation]) -> LoadedGraph:
    return LoadedGraph(VersionLabel("v1"), nodes, relations)


def test_every_folder_above_a_file_is_listed() -> None:
    code_map = graph([node("c", file="a/b/c.py"), node("d", file="d.py")], []).code_map

    assert code_map.folders == ("a", "a/b")


def test_an_import_within_one_file_is_no_file_import() -> None:
    nodes = [node("f", file="f.py"), node("g", "function", "f.py")]

    code_map = graph(nodes, [GraphRelation("f", "g", "imports")]).code_map

    assert code_map.imports == ()


def test_an_external_is_counted_but_not_on_the_map_and_its_imports_fold_onto_no_file() -> None:
    nodes = [node("f", file="f.py"), node("json", "external")]

    code_map = graph(nodes, [GraphRelation("f", "json", "imports")]).code_map

    assert [n.id for n in code_map.nodes] == ["f"]
    assert code_map.counts["external"] == 1
    assert code_map.imports == ()


def test_files_that_import_each_other_are_a_cycle() -> None:
    nodes = [node("a", file="a.py"), node("b", file="b.py")]
    relations = [GraphRelation("a", "b", "imports_from"), GraphRelation("b", "a", "imports")]

    code_map = graph(nodes, relations).code_map

    assert code_map.cycles == (("a.py", "b.py"),)
    assert code_map.imports == (FileImport("a.py", "b.py", 1), FileImport("b.py", "a.py", 1))


def test_a_relation_to_a_node_the_graph_lacks_is_left_out() -> None:
    loaded = graph([node("a", file="a.py")], [GraphRelation("a", "gone", "imports")])

    details = loaded.node("a")

    assert details is not None
    assert details.relations_out == ()
    assert loaded.code_map.imports == ()


def test_a_relation_given_twice_is_listed_once() -> None:
    nodes = [node("a", file="a.py"), node("b", "function", "b.py")]
    relations = [GraphRelation("a", "b", "calls"), GraphRelation("a", "b", "calls")]

    details = graph(nodes, relations).node("a")

    assert details is not None
    assert [(r, n.id) for r, n in details.relations_out] == [("calls", "b")]


def test_detailed_relations_preserves_multi_site_provenance_while_node_stays_deduplicated() -> None:
    nodes = [node("a", "function", "a.py"), node("b", "function", "b.py")]
    first = GraphRelation(
        "a", "b", "calls", confidence="EXTRACTED", confidence_score=1.0, source_location="L4"
    )
    second = GraphRelation(
        "a", "b", "calls", confidence="INFERRED", confidence_score=0.7, source_location="L11"
    )

    loaded = graph(nodes, [second, first])

    details = loaded.node("a")
    assert details is not None
    assert [(r, n.id) for r, n in details.relations_out] == [("calls", "b")]

    out_rels, in_rels = loaded.detailed_relations("a")
    assert in_rels == ()
    assert [(rel, target.id) for rel, target in out_rels] == [(second, "b"), (first, "b")] or [
        (rel, target.id) for rel, target in out_rels
    ] == [(first, "b"), (second, "b")]

    b_out, b_in = loaded.detailed_relations("b")
    assert b_out == ()
    assert len(b_in) == 2
    assert {rel.source_location for rel, _ in b_in} == {"L4", "L11"}
    assert all(src.id == "a" for _, src in b_in)


def test_detailed_relations_of_unknown_node_is_empty() -> None:
    loaded = graph([node("a", file="a.py")], [])

    assert loaded.detailed_relations("missing") == ((), ())


def test_node_extents_uses_end_line_and_falls_back_to_single_line() -> None:
    exit_ret = NodeExit(line=12, kind="return", text="return 1")
    code_graph = CodeGraph(
        nodes=(
            GraphNode("f", "a.py", "file", "python", "a.py", 1, end_line=20),
            GraphNode("ext", "os", "external", None, None, None),
            GraphNode("noline", "x", "symbol", "python", "a.py", None),
            GraphNode(
                "fn", "run()", "function", "python", "a.py", 10, end_line=12, exits=(exit_ret,)
            ),
            GraphNode("one", "one()", "function", "python", "a.py", 15),
        ),
        relations=(),
    )

    assert node_extents(code_graph) == {
        "fn": (10, 13),
        "one": (15, 16),
    }
    assert code_graph.nodes[3].exits == (exit_ret,)


def test_graph_node_carries_observations_and_defaults_to_empty() -> None:
    kind: ObservationKind = "assert"
    obs = NodeObservation(line=4, kind=kind, text="assert result == 1")
    fn = GraphNode(
        "fn", "test_ok()", "function", "python", "tests/test_a.py", 3, observations=(obs,)
    )
    plain = GraphNode("plain", "a.py", "file", "python", "a.py", 1)

    assert fn.observations == (obs,)
    assert plain.observations == ()
