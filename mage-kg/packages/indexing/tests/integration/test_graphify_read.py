"""The graphify adapter's read side: `read_graph` works out each node's kind and language from what
graphify wrote, and `search` ranks nodes with graphify's own scoring, over the index of the small
repository (`indexed`, in `conftest.py`) and of a few more files."""

from pathlib import Path

import pytest
from mage_indexing.graphify_adapter import (
    GRAPH_FILE,
    GraphTooLarge,
    RawNode,
    build_index,
    read_graph,
    search,
)

# graphify keeps one word-count index per process (see test_graphify_index.py)
pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


def index_with(repo: Path, out: Path, files: dict[str, str]) -> Path:
    """`repo` with `files` added, indexed into `out`; its `graph.json`."""
    for relative, text in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    build_index(repo, out, on_phase=lambda phase: None)
    return out / GRAPH_FILE


def by_label(graph_file: Path) -> dict[str, RawNode]:
    return {n.label: n for n in read_graph(graph_file).nodes}


def test_kinds_and_languages_are_worked_out_on_read(indexed: Path) -> None:
    by_label = {n.label: n for n in read_graph(indexed).nodes}
    assert by_label["Card"].kind == "class"
    assert by_label["Card"].language == "python"
    assert by_label["charge()"].kind == "function"
    assert by_label["charge()"].line is not None
    assert any(
        n.kind == "file" and n.file == "web/view.ts" and n.language == "typescript"
        for n in by_label.values()
    )
    assert all(n.kind == "external" for n in read_graph(indexed).nodes if n.file is None)


def test_relations_keep_their_true_direction(indexed: Path) -> None:
    graph = read_graph(indexed)
    label = {n.id: n.label for n in graph.nodes}
    assert ("run()", "charge()", "calls") in {
        (label[r.source], label[r.target], r.relation) for r in graph.relations
    }


def test_search_finds_a_symbol_by_name(indexed: Path) -> None:
    graph = read_graph(indexed)
    label = {n.id: n.label for n in graph.nodes}
    assert label[search(indexed, "charge", limit=5)[0]] == "charge()"


def test_a_graph_over_the_limit_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mage_indexing.graphify_adapter.MAX_GRAPH_BYTES", 10)
    (tmp_path / "graph.json").write_text("{" + " " * 40 + "}", encoding="utf-8")
    with pytest.raises(GraphTooLarge):
        read_graph(tmp_path / "graph.json")


def test_a_node_carries_its_file_line_and_community(indexed: Path) -> None:
    card = by_label(indexed)["Card"]
    assert (card.file, card.line) == ("app/pay.py", 5)
    assert card.community is not None


def test_a_file_node_stands_for_its_file(indexed: Path) -> None:
    files = {n.file for n in read_graph(indexed).nodes if n.kind == "file"}
    assert files == {"app/main.py", "app/pay.py", "web/view.ts"}


def test_a_node_without_a_source_file_is_external(repo: Path, tmp_path: Path) -> None:
    graph_file = index_with(repo, tmp_path / "out", {"app/ext.py": "import json\n"})
    json = by_label(graph_file)["json"]
    assert (json.kind, json.file, json.language, json.line) == ("external", None, None, None)


def test_a_declaration_that_is_neither_callable_nor_a_file_is_a_symbol(
    repo: Path, tmp_path: Path
) -> None:
    graph_file = index_with(repo, tmp_path / "out", {"web/k.ts": "export const K = 1;\n"})
    k = by_label(graph_file)["K"]
    assert (k.kind, k.language) == ("symbol", "typescript")


def test_an_extension_graphify_parses_like_a_named_language_gets_that_name(
    repo: Path, tmp_path: Path
) -> None:
    # graphify names C++ by `.cpp` and parses `.hpp` with the same extractor
    graph_file = index_with(repo, tmp_path / "out", {"lib/shape.hpp": "class Shape {};\n"})
    shape = by_label(graph_file)["Shape"]
    assert (shape.kind, shape.language) == ("class", "cpp")


def test_search_returns_at_most_limit_ids(indexed: Path) -> None:
    assert len(search(indexed, "py", limit=2)) <= 2
    assert search(indexed, "charge", limit=0) == ()


def test_search_with_no_match_finds_nothing(indexed: Path) -> None:
    assert search(indexed, "zzzqqq", limit=5) == ()


def test_an_index_of_no_code_reads_as_an_empty_graph(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
    build_index(tmp_path / "docs", tmp_path / "out", on_phase=lambda phase: None)
    graph = read_graph(tmp_path / "out" / GRAPH_FILE)
    assert (graph.nodes, graph.relations) == ((), ())
    assert search(tmp_path / "out" / GRAPH_FILE, "a", limit=5) == ()


def test_read_graph_passes_through_relation_provenance(indexed: Path) -> None:
    graph = read_graph(indexed)
    calls = [r for r in graph.relations if r.relation == "calls"]
    assert calls
    call = calls[0]
    assert call.confidence == "EXTRACTED"
    assert call.confidence_score == 1.0
    assert call.source_location == "L5"


def test_read_graph_defaults_missing_provenance_to_none(tmp_path: Path) -> None:
    import json

    graph_file = tmp_path / "graph.json"
    graph_file.write_text(
        json.dumps(
            {
                "nodes": [
                    {"id": "a", "label": "a.py", "source_file": "a.py"},
                    {"id": "b", "label": "b.py", "source_file": "b.py"},
                ],
                "links": [{"source": "a", "target": "b", "relation": "imports"}],
            }
        ),
        encoding="utf-8",
    )

    graph = read_graph(graph_file)

    assert len(graph.relations) == 1
    rel = graph.relations[0]
    assert (rel.confidence, rel.confidence_score, rel.source_location) == (None, None, None)
