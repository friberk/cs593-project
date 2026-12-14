from collections.abc import Mapping

import pytest
from mage_core.graphs import GraphAnalysis, analyse


def _hashes(*nodes: str) -> dict[str, str]:
    return {node: f"content-{node}" for node in nodes}


def test_an_acyclic_graph_has_no_sccs_and_its_leaves_at_level_zero() -> None:
    nodes = ["a", "b", "c"]

    result = analyse(nodes, [("a", "b"), ("b", "c")], _hashes(*nodes))

    assert result.sccs == ()
    assert result.component_of == {"a": "a", "b": "b", "c": "c"}
    assert result.levels == {"a": 2, "b": 1, "c": 0}


def test_a_cycle_is_one_scc_named_by_its_smallest_member() -> None:
    nodes = ["a", "b", "c"]

    result = analyse(nodes, [("c", "b"), ("b", "c"), ("a", "b")], _hashes(*nodes))

    assert result.sccs == (("b", "c"),)
    assert result.component_of == {"a": "a", "b": "b", "c": "b"}


def test_scc_members_are_sorted_and_sccs_ordered_by_name() -> None:
    nodes = ["z", "y", "d", "c", "a", "B"]
    edges = [("z", "y"), ("y", "z"), ("d", "c"), ("c", "d"), ("a", "B"), ("B", "a")]

    result = analyse(nodes, edges, _hashes(*nodes))

    # "B" sorts before "a" by bytes, so the cycle {B, a} is named "B" and comes first
    assert result.sccs == (("B", "a"), ("c", "d"), ("y", "z"))


def test_self_loops_and_repeated_edges_are_ignored() -> None:
    nodes = ["a", "b"]

    result = analyse(nodes, [("a", "a"), ("a", "b"), ("a", "b")], _hashes(*nodes))

    assert result.sccs == ()
    assert result.levels == {"a": 1, "b": 0}


def test_members_of_an_scc_share_its_level_and_cone_hash() -> None:
    nodes = ["a", "b", "c", "d"]

    result = analyse(nodes, [("a", "b"), ("b", "a"), ("b", "c"), ("d", "a")], _hashes(*nodes))

    assert result.levels["a"] == result.levels["b"] == 1
    assert result.cone_hashes["a"] == result.cone_hashes["b"]
    assert result.levels["d"] == 2


def test_levels_are_longest_paths_over_the_condensation() -> None:
    nodes = ["a", "b", "c", "d"]
    # a reaches d directly and through b -> c -> d: the longer path decides
    edges = [("a", "d"), ("a", "b"), ("b", "c"), ("c", "d")]

    result = analyse(nodes, edges, _hashes(*nodes))

    assert result.levels == {"a": 3, "b": 2, "c": 1, "d": 0}


def test_a_diamond_puts_its_top_two_levels_above_its_base() -> None:
    nodes = ["a", "b", "c", "d"]
    edges = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")]

    result = analyse(nodes, edges, _hashes(*nodes))

    # a reaches three components, but the longest path to d has only two edges
    assert result.levels == {"a": 2, "b": 1, "c": 1, "d": 0}


def test_a_cone_hash_covers_everything_reachable() -> None:
    nodes = ["a", "b", "c"]
    edges = [("a", "b"), ("b", "c")]
    before = analyse(nodes, edges, _hashes(*nodes))

    after = analyse(nodes, edges, {**_hashes(*nodes), "c": "changed"})

    assert after.cone_hashes["c"] != before.cone_hashes["c"]
    assert after.cone_hashes["b"] != before.cone_hashes["b"]
    assert after.cone_hashes["a"] != before.cone_hashes["a"]


def test_a_cone_hash_ignores_what_is_not_reachable() -> None:
    nodes = ["a", "b", "c"]
    edges = [("a", "b"), ("c", "a")]
    before = analyse(nodes, edges, _hashes(*nodes))

    after = analyse(nodes, edges, {**_hashes(*nodes), "c": "changed"})

    assert after.cone_hashes["a"] == before.cone_hashes["a"]
    assert after.cone_hashes["b"] == before.cone_hashes["b"]
    assert after.cone_hashes["c"] != before.cone_hashes["c"]


def test_an_edge_to_an_unknown_node_is_refused() -> None:
    with pytest.raises(ValueError, match="ghost"):
        analyse(["a"], [("a", "ghost")], _hashes("a"))


def test_a_node_without_a_content_hash_is_refused() -> None:
    with pytest.raises(ValueError, match="'b'"):
        analyse(["a", "b"], [], _hashes("a"))


@pytest.mark.parametrize("content_hash", ["", "two\nlines"], ids=["empty", "with-a-newline"])
def test_a_content_hash_that_is_empty_or_holds_a_newline_is_refused(content_hash: str) -> None:
    with pytest.raises(ValueError, match="'a'"):
        analyse(["a"], [], {"a": content_hash})


def test_the_cone_hash_of_a_pinned_graph() -> None:
    # Computed from the formula in a scratch REPL with hashlib, independently of graphs.py:
    #   z      = sha256("magetk-cone-v1\nhash-z\n")
    #   {x, y} = sha256("magetk-cone-v1\nhash-x\nhash-y\n" + z)
    nodes = ["x", "y", "z"]
    hashes = {"x": "hash-x", "y": "hash-y", "z": "hash-z"}

    result = analyse(nodes, [("x", "y"), ("y", "x"), ("x", "z")], hashes)

    assert result.cone_hashes == {
        "x": "989d18f80143f9d2253e8e7718e3afe59a33e54d7dcd5daf518382a1c326a8fc",
        "y": "989d18f80143f9d2253e8e7718e3afe59a33e54d7dcd5daf518382a1c326a8fc",
        "z": "f4037f9cbed0bb2b1abe8d945d7470fa7e164663c22b22bf67d2986f4155d4d6",
    }


def test_no_rustworkx_type_leaves_the_module() -> None:
    nodes = ["a", "b", "c"]

    result = analyse(nodes, [("a", "b"), ("b", "a"), ("b", "c")], _hashes(*nodes))

    assert type(result) is GraphAnalysis
    assert type(result.sccs) is tuple
    assert all(type(scc) is tuple and all(type(m) is str for m in scc) for scc in result.sccs)
    mappings: list[Mapping[str, object]] = [
        result.component_of,
        result.levels,
        result.cone_hashes,
    ]
    assert [type(mapping) for mapping in mappings] == [dict, dict, dict]
    assert all(type(key) is str for mapping in mappings for key in mapping)
    assert all(
        type(value) is str
        for value in (*result.component_of.values(), *result.cone_hashes.values())
    )
    assert all(type(value) is int for value in result.levels.values())
