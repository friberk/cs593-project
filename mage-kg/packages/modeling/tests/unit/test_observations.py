"""What a test file observes, read from the code graph (`mage_modeling.observations`): the
assertions, the mock verifications and the expected exceptions carried on each node."""

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeObservation
from mage_modeling.observations import (
    Observation,
    all_observations,
    file_observations,
    observations_by_file,
)


def test_file_observations_reads_node_observations_for_path_and_sorts_by_line() -> None:
    path = "tests/test_shop.py"
    graph = CodeGraph(
        nodes=(
            GraphNode(
                "f",
                "test_shop.py",
                "file",
                "python",
                path,
                1,
                observations=(NodeObservation(1, "assert", "assert VERSION == 2"),),
            ),
            GraphNode(
                "b",
                "test_a_bad_order_is_refused()",
                "function",
                "python",
                path,
                12,
                end_line=14,
                observations=(NodeObservation(13, "raises", "with pytest.raises(ValueError):"),),
            ),
            GraphNode(
                "a",
                "test_issue_numbers_the_invoice()",
                "function",
                "python",
                path,
                4,
                end_line=9,
                observations=(
                    NodeObservation(7, "assert", 'assert invoice.number.startswith("INV-")'),
                ),
            ),
            GraphNode(
                "u",
                ".test_equal()",
                "function",
                "python",
                path,
                18,
                end_line=20,
                observations=(
                    NodeObservation(
                        19, "assert", 'self.assertEqual(issue("ord-2").order_id, "ord-2")'
                    ),
                ),
            ),
            GraphNode(
                "o",
                "other()",
                "function",
                "python",
                "tests/other.py",
                1,
                end_line=5,
                observations=(NodeObservation(3, "verify", "verify(repo).save(x);"),),
            ),
        ),
        relations=(GraphRelation("f", "a", "contains"), GraphRelation("f", "b", "contains")),
    )

    assert file_observations(graph, path) == (
        Observation(path, 1, None, "assert", "assert VERSION == 2"),
        Observation(
            path,
            7,
            "test_issue_numbers_the_invoice",
            "assert",
            'assert invoice.number.startswith("INV-")',
        ),
        Observation(
            path,
            13,
            "test_a_bad_order_is_refused",
            "raises",
            "with pytest.raises(ValueError):",
        ),
        Observation(
            path,
            19,
            "test_equal",
            "assert",
            'self.assertEqual(issue("ord-2").order_id, "ord-2")',
        ),
    )


def test_file_observations_is_empty_when_graph_has_no_observations_for_path() -> None:
    graph = CodeGraph(
        nodes=(GraphNode("f", "test_empty.py", "file", "python", "tests/test_empty.py", 1),),
        relations=(),
    )

    assert file_observations(graph, "tests/test_empty.py") == ()
    assert file_observations(graph, "tests/missing.py") == ()


def test_all_observations_and_observations_by_file_group_across_paths() -> None:
    path_a = "tests/test_a.py"
    path_b = "src/test/OwnerControllerTests.java"
    graph = CodeGraph(
        nodes=(
            GraphNode(
                "jb",
                ".showsTheOwner()",
                "function",
                "java",
                path_b,
                2,
                observations=(
                    NodeObservation(6, "assert", ".andExpect(status().isOk())"),
                    NodeObservation(10, "verify", "verify(owners).findById(1);"),
                ),
            ),
            GraphNode(
                "jr",
                ".refusesAMissingOwner()",
                "function",
                "java",
                path_b,
                13,
                observations=(
                    NodeObservation(13, "raises", "@Test(expected = IllegalStateException.class)"),
                ),
            ),
            GraphNode(
                "fa",
                "test_a.py",
                "file",
                "python",
                path_a,
                1,
                observations=(NodeObservation(1, "assert", "assert VERSION == 2"),),
            ),
        ),
        relations=(),
    )

    assert all_observations(graph, [path_b, path_a]) == (
        Observation(path_b, 6, "showsTheOwner", "assert", ".andExpect(status().isOk())"),
        Observation(path_b, 10, "showsTheOwner", "verify", "verify(owners).findById(1);"),
        Observation(
            path_b,
            13,
            "refusesAMissingOwner",
            "raises",
            "@Test(expected = IllegalStateException.class)",
        ),
        Observation(path_a, 1, None, "assert", "assert VERSION == 2"),
    )
    assert observations_by_file(graph, [path_b, path_a, "tests/test_empty.py"]) == {
        "src/test/OwnerControllerTests.java": (
            Observation(path_b, 6, "showsTheOwner", "assert", ".andExpect(status().isOk())"),
            Observation(path_b, 10, "showsTheOwner", "verify", "verify(owners).findById(1);"),
            Observation(
                path_b,
                13,
                "refusesAMissingOwner",
                "raises",
                "@Test(expected = IllegalStateException.class)",
            ),
        ),
        "tests/test_a.py": (Observation(path_a, 1, None, "assert", "assert VERSION == 2"),),
        "tests/test_empty.py": (),
    }
