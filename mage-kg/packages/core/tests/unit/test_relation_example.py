"""What a relation example of the graph carries and upstream-of-MAX_EXAMPLES pagination."""

from dataclasses import fields

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.runfiles import (
    MAX_EXAMPLES,
    RelationExample,
    fold_crossings,
    fold_relations,
    paginated_crossing_examples,
    paginated_pair_examples,
    relation_examples,
)


def test_a_relation_example_carries_the_kind_of_its_target_and_none_of_its_source() -> None:
    # the evidence lists the symbols a crossing uses (the targets) with their kinds; nothing
    # reads the kind of the calling symbol
    names = {field.name for field in fields(RelationExample)}

    assert "target_kind" in names
    assert "source_kind" not in names
    assert "source_location" not in names


def test_paginated_pair_examples_returns_all_examples_past_max_examples() -> None:
    calls = tuple(
        RelationExample("a.py", f"fn_{n:02d}()", "calls", "b.py", f"target_{n:02d}()")
        for n in range(1, 9)
    )
    extra_import = RelationExample("a.py", "a.py", "imports", "b.py", "b.py")
    all_rels = (*reversed(calls), extra_import)
    groups = {"A": frozenset({"a.py"}), "B": frozenset({"b.py"})}

    folded = fold_relations(all_rels, groups)
    assert len(folded) == 1
    assert len(folded[0].examples) == MAX_EXAMPLES == 5

    first_page = paginated_pair_examples(all_rels, groups, "B", "A", offset=0, limit=5)
    second_page = paginated_pair_examples(all_rels, groups, "A", "B", offset=5, limit=5)
    all_page = paginated_pair_examples(all_rels, groups, "A", "B", offset=0, limit=None)

    assert first_page.examples == folded[0].examples
    assert first_page.total_count == 9
    assert first_page.omitted_count == 4
    assert first_page.next_offset == 5

    assert len(second_page.examples) == 4
    assert second_page.total_count == 9
    assert second_page.omitted_count == 0
    assert second_page.next_offset is None
    assert (*first_page.examples, *second_page.examples) == all_page.examples
    assert len(set(all_page.examples)) == 9


def test_paginated_crossing_examples_returns_examples_past_max_examples_without_mutating_cap() -> (
    None
):
    calls = tuple(
        RelationExample("a.py", f"caller_{n:02d}()", "calls", "b.py", f"callee_{n:02d}()")
        for n in range(1, 8)
    )
    inside = frozenset({"a.py"})
    outside = {"B": frozenset({"b.py"})}

    folded = fold_crossings(calls, inside, outside)
    assert len(folded) == 1
    assert len(folded[0].examples) == MAX_EXAMPLES == 5

    page1 = paginated_crossing_examples(calls, inside, outside, "B", True, offset=0, limit=5)
    page2 = paginated_crossing_examples(calls, inside, outside, "B", True, offset=5, limit=5)
    inward = paginated_crossing_examples(calls, inside, outside, "B", False, offset=0, limit=5)

    assert page1.examples == folded[0].examples
    assert page1.total_count == 7
    assert page1.omitted_count == 2
    assert page1.next_offset == 5

    assert page2.examples == calls[5:]
    assert page2.total_count == 7
    assert page2.omitted_count == 0
    assert page2.next_offset is None

    assert inward.examples == ()
    assert inward.total_count == 0
    assert MAX_EXAMPLES == 5


def test_relation_examples_extracts_cross_file_non_structural_relations_from_code_graph() -> None:
    graph = CodeGraph(
        nodes=(
            GraphNode("n1", "fn_a", "function", "python", "a.py", 1),
            GraphNode("n2", "fn_a_helper", "function", "python", "a.py", 10),
            GraphNode("n3", "fn_b", "function", "python", "b.py", 5),
            GraphNode("ext", "os", "external", None, None, None),
        ),
        relations=(
            GraphRelation("n1", "n3", "calls", confidence="EXTRACTED", source_location="a.py:2"),
            GraphRelation("n1", "n2", "calls"),  # same file -> excluded
            GraphRelation("n1", "n3", "contains"),  # NOT_USES -> excluded
            GraphRelation("n1", "ext", "imports"),  # external node has file=None -> excluded
        ),
    )

    extracted = relation_examples(graph)

    assert extracted == (RelationExample("a.py", "fn_a", "calls", "b.py", "fn_b", "function"),)
    assert "source_location" not in {field.name for field in fields(RelationExample)}
