import itertools

from mage_modeling.waves import waves


def test_a_piece_runs_after_the_pieces_it_uses():
    assert waves(
        ["Orders", "Payments", "Billing"], [("Payments", "Billing"), ("Orders", "Payments")]
    ) == [["Billing"], ["Payments"], ["Orders"]]


def test_pieces_in_a_cycle_run_together_and_pieces_without_a_tie_run_in_the_first_wave():
    assert waves(["A", "B", "C", "D"], [("A", "B"), ("B", "A"), ("C", "A")]) == [
        ["A", "B", "D"],
        ["C"],
    ]


def test_a_use_of_something_that_is_not_a_piece_is_ignored():
    assert waves(["A", "B"], [("A", "B"), ("A", "elsewhere"), ("outside", "B")]) == [["B"], ["A"]]


def test_no_pieces_give_no_waves():
    assert waves([], []) == []
    assert waves([], [("A", "B")]) == []


def test_pieces_with_no_ties_run_together_in_one_sorted_wave():
    assert waves(["c", "a", "b"], []) == [["a", "b", "c"]]


def test_a_piece_that_uses_itself_is_not_a_tie():
    assert waves(["A", "B"], [("A", "A")]) == [["A", "B"]]


def test_a_piece_named_twice_runs_once():
    assert waves(["A", "A", "B"], [("A", "B")]) == [["B"], ["A"]]


def test_a_piece_waits_for_the_latest_piece_it_uses():
    assert waves(["A", "B", "C"], [("A", "B"), ("A", "C"), ("B", "C")]) == [["C"], ["B"], ["A"]]


def test_the_waves_are_the_same_for_any_order_of_the_inputs():
    pieces = ["A", "B", "C", "D", "E"]
    uses = [("A", "B"), ("B", "A"), ("C", "A"), ("D", "E")]
    expected = waves(pieces, uses)
    assert expected == [["A", "B", "E"], ["C", "D"]]
    for ordered_pieces in itertools.permutations(pieces):
        for ordered_uses in itertools.permutations(uses):
            assert waves(ordered_pieces, ordered_uses) == expected
