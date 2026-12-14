import re
from collections.abc import Mapping, Sequence

import pytest
from mage_core.runfiles import (
    Crossing,
    FileNodes,
    PairRelations,
    RelationExample,
    fold_crossings,
    fold_relations,
)
from mage_core.sysml import (
    ElementKind,
    ModelElement,
    ModelFacts,
    PortTyping,
    Separation,
    SysmlDocument,
)
from mage_modeling.evidence import (
    BOUNDARY_TITLE,
    DECLARED_TITLE,
    DOCUMENTS_TITLE,
    FOLDER_EXAMPLES,
    FOLDERS_TITLE,
    MAX_DOCUMENTS,
    MAX_FOLDER_PAIRS,
    MAX_PIECE_PAIRS,
    NEEDED_TITLE,
    NO_PART,
    PIECES_TITLE,
    READ_FIRST,
    SHAPE_TITLE,
    TESTS_TITLE,
    TOP,
    WAYS_IN_TITLE,
    FileReach,
    Totals,
    boundary_groups,
    folders_of,
    folders_unreadable,
    many_tops,
    no_code,
    no_top,
    render_boundary,
    render_declared,
    render_documents,
    render_folders,
    render_generated,
    render_observations,
    render_piece_ports,
    render_pieces,
    render_shape,
    render_tests,
    render_ways_in,
    singletons,
    titled,
    totals,
    undeclared,
    unreadable,
)
from mage_modeling.observations import Observation
from mage_modeling.ties import PartPairs, example_text, render_part


def test_the_pieces_title_is_the_line_the_connecting_turn_names():
    assert PIECES_TITLE == "How the code graph relates your pieces:"


def test_the_folders_and_the_boundary_have_their_titles():
    assert FOLDERS_TITLE == "How the code graph relates the repository's folders:"
    assert BOUNDARY_TITLE == "What crosses your part's boundary:"


def test_a_section_is_its_title_then_its_body_on_the_next_line():
    assert titled([("Title:", "body one\nbody two")]) == "Title:\nbody one\nbody two"


def test_sections_are_joined_by_a_blank_line_in_the_order_given():
    assert titled([("A:", "a"), ("B:", "b")]) == "A:\na\n\nB:\nb"


def test_no_section_is_no_text():
    assert titled([]) == ""


def calls(source_file: str, target_file: str, relation: str = "calls") -> RelationExample:
    source = source_file.rsplit("/", 1)[-1].removesuffix(".py")
    target = target_file.rsplit("/", 1)[-1].removesuffix(".py")
    return RelationExample(source_file, f"{source}()", relation, target_file, f"{target}()")


# The pieces: the spec's worked example (section 5.4). A = {a, s}, B = {b, s}, C = {c}; u is the
# part's own file.

PIECES = {
    "A::A": frozenset({"a.py", "s.py"}),
    "B::B": frozenset({"b.py", "s.py"}),
    "C::C": frozenset({"c.py"}),
}
WORKED = (
    calls("a.py", "b.py"),
    calls("a.py", "s.py"),
    calls("s.py", "c.py"),
    calls("b.py", "c.py"),
    calls("c.py", "u.py"),
)
PART_FILES = ("a.py", "b.py", "c.py", "s.py", "u.py")


def worked_totals() -> Totals:
    return totals(fold_relations(WORKED, singletons(PART_FILES)), PIECES, frozenset(PART_FILES))


def worked_part() -> PartPairs:
    return PartPairs("Shop::Shop", tuple(sorted(PIECES)), fold_relations(WORKED, PIECES))


# The pairs that need a reason why they are separate pieces.

THE_PART = "Shop::Shop"


def needed_text(
    needed: Sequence[tuple[str, str]] | None,
    separations: Sequence[Separation] = (),
    declared: Sequence[str] = ("A::A", "B::B", "C::C"),
) -> str:
    return render_pieces(
        declared, worked_part(), worked_totals(), needed=needed, separations=separations
    )


def the_needed_section(text: str) -> list[str]:
    return text.split(f"{NEEDED_TITLE}", 1)[1].splitlines()


def test_the_needed_title_is_the_line_the_texts_name():
    assert NEEDED_TITLE == "The pairs that need a reason why they are separate pieces:"
    assert READ_FIRST == "Read before you accept:"


def test_without_the_pairs_that_need_a_reason_the_pieces_text_has_no_such_section():
    assert NEEDED_TITLE not in needed_text(None)
    assert needed_text(None) == render_pieces(
        ["A::A", "B::B", "C::C"], worked_part(), worked_totals()
    )


def test_a_needed_pair_with_no_statement_says_it_is_not_stated():
    lines = the_needed_section(needed_text((("B::B", "C::C"),)))

    assert "- B and C: not stated" in lines


def test_a_needed_pair_with_a_statement_gives_its_reason():
    stated = Separation(THE_PART, "B", "C", "B takes orders, C ships them.")

    lines = the_needed_section(needed_text((("B::B", "C::C"),), (stated,)))

    assert "- B and C: stated: B takes orders, C ships them." in lines


def test_a_statement_in_the_other_order_or_by_definition_states_the_pair_too():
    in_the_other_order = Separation(THE_PART, "C::C", "B::B", "Why.")

    lines = the_needed_section(needed_text((("B::B", "C::C"),), (in_the_other_order,)))

    assert "- B and C: stated: Why." in lines


def test_a_statement_of_another_part_or_with_a_blank_reason_states_nothing():
    other_owner = Separation("Other::Other", "B", "C", "Why.")
    blank = Separation(THE_PART, "B", "C", "  ")

    lines = the_needed_section(needed_text((("B::B", "C::C"),), (other_owner, blank)))

    assert "- B and C: not stated" in lines


def test_a_needed_pair_lists_both_files_of_its_first_two_examples_to_read_first():
    (pair,) = [r for r in worked_part().relations if (r.one, r.other) == ("B::B", "C::C")]
    first, second = pair.examples[:2]
    files = [first.source_file, first.target_file, second.source_file, second.target_file]

    lines = the_needed_section(needed_text((("B::B", "C::C"),)))

    read = [line for line in lines if READ_FIRST in line]
    assert read == [f"  - {READ_FIRST} " + ", ".join(f"`{f}`" for f in dict.fromkeys(files))]


def test_a_pair_with_one_example_lists_its_two_files_alone():
    (pair,) = [r for r in worked_part().relations if (r.one, r.other) == ("A::A", "B::B")]
    assert len(pair.examples) == 1

    lines = the_needed_section(needed_text((("A::A", "B::B"),)))

    assert f"  - {READ_FIRST} `a.py`, `b.py`" in lines


def test_each_needed_pair_is_a_line_in_the_order_given():
    lines = the_needed_section(needed_text((("B::B", "C::C"), ("A::A", "B::B"))))

    heads = [line for line in lines if line.startswith("- ")]
    assert heads == ["- B and C: not stated", "- A and B: not stated"]


def test_no_needed_pair_says_none():
    assert the_needed_section(needed_text(()))[0].strip() == "none."


def test_a_part_with_one_piece_has_no_needed_section_to_answer():
    assert NEEDED_TITLE not in needed_text((), declared=["A::A"])


def test_two_pieces_sharing_a_short_name_are_named_by_definition_in_the_needed_pair():
    part = PartPairs(
        THE_PART,
        ("A::Gateway", "B::Gateway"),
        (
            fold_relations(
                [calls("a.py", "b.py")],
                {"A::Gateway": frozenset({"a.py"}), "B::Gateway": frozenset({"b.py"})},
            )[0],
        ),
    )
    found = totals((), {}, frozenset())

    text = render_pieces(
        ["A::Gateway", "B::Gateway"], part, found, needed=(("A::Gateway", "B::Gateway"),)
    )

    assert "- A::Gateway and B::Gateway: not stated" in text


def test_the_totals_count_each_relation_once_with_a_shared_file():
    assert worked_totals() == Totals(relations=5, inside=1, between=3, loose=1, shared_files=1)


def test_totals_of_relations_folded_onto_anything_but_the_files_are_refused():
    onto_pieces = fold_relations(WORKED, PIECES)

    with pytest.raises(ValueError, match="A::A"):
        totals(onto_pieces, PIECES, frozenset(PART_FILES))


def test_the_pairs_of_the_worked_example_add_up_to_one_more_than_the_relations_between_pieces():
    counts = {(p.one, p.other): sum(n for _, n in p.counts) for p in worked_part().relations}

    assert counts == {("A::A", "B::B"): 1, ("A::A", "C::C"): 1, ("B::B", "C::C"): 2}


def test_the_pieces_text_says_the_pairs_add_up_to_more_when_a_file_is_shared():
    text = render_pieces(sorted(PIECES), worked_part(), worked_totals())

    assert "1 code file belongs to more than one piece" in text
    assert "add up to more than the 3 relations between pieces" in text


def test_the_pieces_text_has_no_shared_file_line_when_no_file_is_shared():
    pieces = {"A::A": frozenset({"a.py"}), "B::B": frozenset({"b.py"})}
    found = totals(
        fold_relations([calls("a.py", "b.py")], singletons(["a.py", "b.py"])),
        pieces,
        frozenset({"a.py", "b.py"}),
    )
    part = PartPairs(
        "Shop::Shop", ("A::A", "B::B"), fold_relations([calls("a.py", "b.py")], pieces)
    )

    assert found.shared_files == 0
    assert "more than one piece" not in render_pieces(["A::A", "B::B"], part, found)


def test_the_pieces_text_shows_the_totals_each_counted_once():
    text = render_pieces(sorted(PIECES), worked_part(), worked_totals())

    assert (
        "The code graph has 5 relations between your part's code files, each counted once: "
        "1 inside a piece, 3 between pieces, and 1 with an end in a file no piece holds."
    ) in text


def test_the_pieces_text_starts_with_the_pairs_without_how_they_are_tied():
    text = render_pieces(sorted(PIECES), worked_part(), worked_totals())

    assert text.startswith("Shop::Shop: the code graph relates these pairs of its pieces:\n")
    assert "tied by" not in text
    assert "not tied" not in text


# A part whose pairs, in the order of their names, are not in the order of their weight.
WEIGHED = {
    "A::A": frozenset({"a.py"}),
    "B::B": frozenset({"b.py"}),
    "C::C": frozenset({"c.py"}),
    "Y::Y": frozenset({"y.py"}),
    "Z::Z": frozenset({"z.py"}),
}
WEIGHED_RELATIONS = (
    *[calls("a.py", "b.py")] * 3,
    *[calls("a.py", "c.py")] * 3,
    *[calls("b.py", "c.py")] * 3,
    *[calls("y.py", "z.py")] * 8,
)


def weighed_part() -> PartPairs:
    return PartPairs(
        "Shop::Shop", tuple(sorted(WEIGHED)), fold_relations(WEIGHED_RELATIONS, WEIGHED)
    )


def _pair_lines(text: str) -> list[str]:
    return [line.split(":", 1)[0] for line in text.splitlines() if line.startswith("- ")]


def test_the_pieces_text_lists_the_most_related_pair_first_then_by_name():
    files = frozenset(f for held in WEIGHED.values() for f in held)
    found = totals(fold_relations(WEIGHED_RELATIONS, singletons(files)), WEIGHED, files)

    text = render_pieces(sorted(WEIGHED), weighed_part(), found)

    assert _pair_lines(text) == ["- Y and Z", "- A and B", "- A and C", "- B and C"]


def test_the_tied_pairs_keep_the_order_of_their_names():
    # the connecting turn's text, `render_part`, is not reordered
    assert _pair_lines(render_part(None, weighed_part())) == [
        "- A and B",
        "- A and C",
        "- B and C",
        "- Y and Z",
    ]


def hub_and_spokes(spokes: int) -> tuple[dict[str, frozenset[str]], list[RelationExample]]:
    """A hub piece related to each of `spokes` pieces once, and to the last one once more."""
    pieces = {"H::H": frozenset({"h.py"})} | {
        f"P{n:02}::P{n:02}": frozenset({f"p{n:02}.py"}) for n in range(spokes)
    }
    relations = [calls("h.py", f"p{n:02}.py") for n in range(spokes)]
    relations.append(calls("h.py", f"p{spokes - 1:02}.py", "imports_from"))  # the heaviest pair
    return pieces, relations


def spoke_text(spokes: int) -> str:
    pieces, relations = hub_and_spokes(spokes)
    files = frozenset(f for held in pieces.values() for f in held)
    part = PartPairs("Shop::Shop", tuple(sorted(pieces)), fold_relations(relations, pieces))
    return render_pieces(
        sorted(pieces), part, totals(fold_relations(relations, singletons(files)), pieces, files)
    )


def test_the_pieces_text_stops_at_thirty_pairs_and_says_what_is_left():
    lines = spoke_text(31).splitlines()
    pairs = _pair_lines("\n".join(lines))

    assert MAX_PIECE_PAIRS == 30
    assert len(pairs) == 30
    assert pairs[0] == "- H and P30"  # heaviest first
    assert "P29" not in "\n".join(lines)  # the lightest by name is the one left out
    left = lines.index("1 more pair of pieces with 1 relation is not shown.")
    assert lines[left - 1].startswith("  - ")  # right after the pairs shown
    # every pair still counts: 32 pieces make 496 pairs, 31 of them related
    assert "The graph does not relate the other 465 pairs of these pieces" in lines[left + 1]
    assert "The code graph has 32 relations between your part's code files" in "\n".join(lines)


def test_the_pieces_text_counts_what_is_left_in_the_plural():
    assert "2 more pairs of pieces with 2 relations are not shown." in spoke_text(32)


def test_the_tied_pairs_are_never_cut_short():
    pieces, relations = hub_and_spokes(31)
    part = PartPairs("Shop::Shop", tuple(sorted(pieces)), fold_relations(relations, pieces))

    assert len(_pair_lines(render_part(None, part))) == 31


def test_the_pieces_text_says_it_is_no_score():
    text = render_pieces(sorted(PIECES), worked_part(), worked_totals())

    assert "This is no score: one piece would hold every relation." in text


def test_the_pieces_text_says_each_related_pair_must_be_tied_once_the_pieces_are_modelled():
    text = render_pieces(sorted(PIECES), worked_part(), worked_totals())

    assert "once its pieces are modelled" in text
    assert "tie, or state as not connected" in text


def test_a_part_with_no_declared_piece_says_there_is_no_pair_and_to_call_again_if_cut():
    text = render_pieces([], None, None)

    assert text == (
        "Your part has no pieces now, so there is no pair of pieces to compare. If you cut it "
        "into pieces, call `evidence` again to see how the code graph relates them."
    )


def test_one_declared_piece_shows_the_totals_and_says_there_is_no_pair():
    pieces = {"A::A": frozenset({"a.py", "b.py"})}
    found = totals(
        fold_relations([calls("a.py", "b.py")], singletons(["a.py", "b.py"])),
        pieces,
        frozenset({"a.py", "b.py"}),
    )
    part = PartPairs("Shop::Shop", ("A::A",), ())

    text = render_pieces(["A::A"], part, found)

    assert "The code graph has 1 relation between your part's code files" in text
    assert "1 inside a piece" in text
    assert "Your part has one piece, so there is no pair of pieces to compare." in text
    assert "no pieces" not in text


def test_a_declared_piece_without_graph_covered_files_is_named_and_still_counts_as_declared():
    pieces = {"A::A": frozenset({"a.py"})}
    found = totals((), pieces, frozenset({"a.py"}))
    part = PartPairs("Shop::Shop", ("A::A",), ())

    text = render_pieces(["B::B", "A::A"], part, found)

    assert "no pieces" not in text
    assert "Your part has one piece" not in text
    assert (
        "The code graph says nothing about the piece `B::B`: its patterns match no code file "
        "that has graph nodes."
    ) in text
    assert "`A::A`" not in text.splitlines()[-1]


def test_two_declared_pieces_the_graph_says_nothing_about_are_named_in_one_line():
    text = render_pieces(["B::B", "A::A"], None, None)

    assert text.splitlines()[-1] == (
        "The code graph says nothing about the pieces `A::A` and `B::B`: their patterns match "
        "no code file that has graph nodes."
    )
    assert "no pieces" not in text


def test_a_part_whose_code_has_no_relation_says_so_in_the_totals():
    pieces = {"A::A": frozenset({"a.py"}), "B::B": frozenset({"b.py"})}
    part = PartPairs("Shop::Shop", ("A::A", "B::B"), ())

    text = render_pieces(["A::A", "B::B"], part, totals((), pieces, frozenset({"a.py", "b.py"})))

    assert "The code graph has no relation between your part's code files." in text


def test_a_piece_whose_patterns_go_outside_the_part_is_named_with_its_files_left_out():
    pieces = {"A::A": frozenset({"a.py"}), "B::B": frozenset({"b.py"})}
    part = PartPairs("Shop::Shop", ("A::A", "B::B"), ())

    text = render_pieces(
        ["A::A", "B::B"], part, totals((), pieces, frozenset({"a.py", "b.py"})), outside=["B::B"]
    )

    assert text.splitlines()[-1] == (
        "The patterns of the piece `B::B` match code files outside your part: those files are "
        "left out here."
    )


def test_pieces_whose_patterns_go_outside_the_part_are_named_in_one_line():
    text = render_pieces(["A::A", "B::B", "C::C"], None, None, outside=["C::C", "A::A"])

    assert text.splitlines()[-1] == (
        "The patterns of the pieces `A::A` and `C::C` match code files outside your part: those "
        "files are left out here."
    )


def test_a_piece_whose_files_all_lie_outside_the_part_is_not_said_to_match_nothing():
    text = render_pieces(["A::A", "B::B"], None, None, outside=["B::B"])

    assert "says nothing about the piece `A::A`" in text
    assert "`B::B`: its patterns match no code file" not in text


# The folders (spec section 5.2).


def test_a_file_at_the_top_is_in_the_top_folder():
    assert folders_of(["setup.py", "src/shop/cart.py", "src/shop/pay.py", "src/main.py"]) == {
        TOP: frozenset({"setup.py"}),
        "src/shop": frozenset({"src/shop/cart.py", "src/shop/pay.py"}),
        "src": frozenset({"src/main.py"}),
    }


def test_each_file_is_a_group_of_its_own():
    assert singletons(["a.py", "b/c.py"]) == {
        "a.py": frozenset({"a.py"}),
        "b/c.py": frozenset({"b/c.py"}),
    }


FOLDER_RELATIONS = (
    calls("shop/cart.py", "shop/pay.py"),  # inside one folder
    calls("shop/cart.py", "billing/bill.py"),
    calls("shop/pay.py", "billing/bill.py"),
    calls("shop/pay.py", "billing/tax.py", "imports_from"),
    calls("tests/test_cart.py", "shop/cart.py"),
    calls("main.py", "shop/cart.py"),
)
FOLDER_FILES = (
    "main.py",
    "shop/cart.py",
    "shop/pay.py",
    "billing/bill.py",
    "billing/tax.py",
    "tests/test_cart.py",
)


def folders_text(relations: Sequence[RelationExample], files: Sequence[str]) -> str:
    folders = folders_of(files)
    return render_folders(
        folders, fold_relations(relations, folders), fold_relations(relations, singletons(files))
    )


def test_the_folders_text_starts_with_the_totals():
    first = folders_text(FOLDER_RELATIONS, FOLDER_FILES).splitlines()[0]

    assert first == (
        "The code graph has 6 relations between two code files, 5 of them between files of two "
        "different folders."
    )


def test_the_folder_pairs_are_heaviest_first_with_two_examples():
    lines = folders_text(FOLDER_RELATIONS, FOLDER_FILES).splitlines()
    pairs = [line for line in lines if line.startswith("- ")]

    assert FOLDER_EXAMPLES == 2
    assert pairs == [
        "- `billing` (2 files) and `shop` (2 files): 3 relations (2 calls, 1 imports_from)",
        "- the repository's top (1 file) and `shop` (2 files): 1 relation (1 calls)",
        "- `shop` (2 files) and `tests` (1 file): 1 relation (1 calls)",
    ]
    heaviest = lines.index(pairs[0])
    assert lines[heaviest + 1 : heaviest + 4] == [
        "  - shop/cart.py cart() calls billing/bill.py bill()",
        "  - shop/pay.py pay() imports_from billing/tax.py tax()",  # one of each kind first
        "- the repository's top (1 file) and `shop` (2 files): 1 relation (1 calls)",
    ]


def test_the_folders_text_stops_at_thirty_pairs_and_says_what_is_left():
    files = ["hub/hub.py", *(f"f{n:02}/m.py" for n in range(31))]
    relations = [calls("hub/hub.py", f"f{n:02}/m.py") for n in range(31)]
    relations.append(calls("hub/hub.py", "f30/m.py", "imports_from"))  # the heaviest pair

    lines = folders_text(relations, files).splitlines()
    pairs = [line for line in lines if line.startswith("- ")]

    assert MAX_FOLDER_PAIRS == 30
    assert len(pairs) == 30
    assert pairs[0].startswith("- `f30` (1 file) and `hub` (1 file): 2 relations")
    assert "`f29`" not in "\n".join(lines)  # the lightest by name is the one left out
    assert lines[-1] == "1 more pair of folders with 1 relation is not shown."


def test_the_folders_text_counts_what_is_left_in_the_plural():
    files = ["hub/hub.py", *(f"f{n:02}/m.py" for n in range(33))]
    relations = [calls("hub/hub.py", f"f{n:02}/m.py") for n in range(33)]

    assert folders_text(relations, files).splitlines()[-1] == (
        "3 more pairs of folders with 3 relations are not shown."
    )


def test_relations_inside_folders_only_are_said_to_join_no_two_folders():
    text = folders_text([calls("shop/cart.py", "shop/pay.py")], ["shop/cart.py", "shop/pay.py"])

    assert text == (
        "The code graph has 1 relation between two code files, none of them between files of "
        "two different folders."
    )


def test_code_with_no_relation_says_so():
    assert (
        folders_text([], ["shop/cart.py"])
        == "The code graph has no relation between two code files."
    )


# The boundary (spec section 5.3). The model's files, as `parts_with_pieces` reads them: the
# system's file at the top, a part's pieces in files directly under the part's folder.


def an_element(file: str, patterns: Sequence[str]) -> ModelElement:
    name = file.removesuffix(".sysml").rsplit("/", 1)[-1]
    return ModelElement(
        f"{name}::{name}", "part def", file, "Documented.", None, tuple(patterns), ()
    )


def a_model(parts: Mapping[str, Sequence[str]]) -> tuple[ModelFacts, frozenset[str]]:
    """Each model file -> its definition's realization patterns."""
    elements = tuple(an_element(file, patterns) for file, patterns in parts.items())
    return ModelFacts(elements, frozenset()), frozenset(parts)


SHOP: dict[str, Sequence[str]] = {
    "Bookshop.sysml": (),
    "Bookshop/Payments.sysml": ("services/payments/**",),
    "Bookshop/Payments/Gateway.sysml": ("services/payments/gateway/**",),
    "Bookshop/Payments/Gateway/Client.sysml": ("services/payments/gateway/client/**",),
    "Bookshop/Payments/Gateway/Retry.sysml": ("services/payments/gateway/retry/**",),
    "Bookshop/Payments/Checkout.sysml": ("services/payments/checkout/**",),
    "Bookshop/Billing.sysml": ("services/billing/**",),
    "Bookshop/Billing/Invoices.sysml": ("services/billing/invoices/**",),
    "Bookshop/Orders.sysml": ("services/orders/**",),
}
CODE = frozenset(
    {
        "services/payments/api.py",
        "services/payments/gateway/link.py",
        "services/payments/gateway/client/http.py",
        "services/payments/gateway/retry/policy.py",
        "services/payments/checkout/cart.py",
        "services/billing/bill.py",
        "services/billing/invoices/invoice.py",
        "services/orders/order.py",
        "scripts/report.py",
    }
)


def groups_of(
    part: str, model: Mapping[str, Sequence[str]] = SHOP, code: frozenset[str] = CODE
) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    facts, files = a_model(model)
    return boundary_groups(facts, files, part, code)


def test_a_sibling_names_the_crossing():
    inside, outside = groups_of("Payments::Payments")

    assert inside == {f for f in CODE if f.startswith("services/payments/")}
    assert outside == {
        "Billing::Billing": frozenset(
            {
                "services/billing/bill.py",
                "services/billing/invoices/invoice.py",
            }
        ),
        "Orders::Orders": frozenset({"services/orders/order.py"}),
        NO_PART: frozenset({"scripts/report.py"}),
    }


def test_a_file_outside_the_parent_is_named_by_the_parents_sibling():
    inside, outside = groups_of("Gateway::Gateway")

    assert inside == {f for f in CODE if f.startswith("services/payments/gateway/")}
    assert outside == {
        "Checkout::Checkout": frozenset({"services/payments/checkout/cart.py"}),
        "Billing::Billing": frozenset(
            {
                "services/billing/bill.py",
                "services/billing/invoices/invoice.py",
            }
        ),
        "Orders::Orders": frozenset({"services/orders/order.py"}),
        NO_PART: frozenset({"scripts/report.py", "services/payments/api.py"}),
    }


def test_three_levels_down_the_nearest_level_wins():
    model = {
        **SHOP,  # Billing also claims a file of Retry's: the sibling Retry names it, not Billing
        "Bookshop/Billing.sysml": ("services/billing/**", "services/payments/gateway/retry/**"),
    }

    inside, outside = groups_of("Client::Client", model)

    assert inside == {"services/payments/gateway/client/http.py"}
    assert outside == {
        "Retry::Retry": frozenset({"services/payments/gateway/retry/policy.py"}),
        "Checkout::Checkout": frozenset({"services/payments/checkout/cart.py"}),
        "Billing::Billing": frozenset(
            {
                "services/billing/bill.py",
                "services/billing/invoices/invoice.py",
            }
        ),
        "Orders::Orders": frozenset({"services/orders/order.py"}),
        NO_PART: frozenset(
            {
                "scripts/report.py",
                "services/payments/api.py",
                "services/payments/gateway/link.py",
            }
        ),
    }


def test_a_file_no_part_beside_holds_is_code_in_no_part():
    _, outside = groups_of("Orders::Orders")

    assert outside[NO_PART] == {"scripts/report.py"}
    assert NO_PART == "code in no part"


def test_no_code_in_no_part_is_no_group():
    _, outside = groups_of("Orders::Orders", code=CODE - {"scripts/report.py"})

    assert NO_PART not in outside


def test_a_file_two_siblings_share_is_in_both_groups():
    model = {**SHOP, "Bookshop/Orders.sysml": ("services/orders/**", "services/billing/bill.py")}

    _, outside = groups_of("Payments::Payments", model)

    assert "services/billing/bill.py" in outside["Billing::Billing"]
    assert "services/billing/bill.py" in outside["Orders::Orders"]


def test_something_inside_a_sibling_never_names_a_crossing():
    _, outside = groups_of("Payments::Payments")

    assert "Invoices::Invoices" not in outside


def test_a_piece_declared_in_the_parents_own_file_is_a_sibling():
    model = {k: v for k, v in SHOP.items() if k != "Bookshop/Payments/Checkout.sysml"}
    facts, files = a_model(model)
    in_place = ModelElement(
        "Payments::Checkout",
        "part def",
        "Bookshop/Payments.sysml",
        "Documented.",
        None,
        ("services/payments/checkout/**",),
        (),
    )
    facts = ModelFacts((*facts.elements, in_place), frozenset())

    _, outside = boundary_groups(facts, files, "Gateway::Gateway", CODE)

    assert outside["Payments::Checkout"] == {"services/payments/checkout/cart.py"}
    assert "Checkout::Checkout" not in outside


def test_a_sibling_whose_files_all_lie_in_the_part_on_the_path_is_left_out():
    model = {**SHOP, "Bookshop/Orders.sysml": ("services/payments/checkout/**",)}

    _, outside = groups_of("Gateway::Gateway", model)

    assert "Orders::Orders" not in outside


# The two halves together: the grouping handed to core's fold, as the runner does.

PAY = "services/payments/pay.py"
SHARED = "services/shared.py"
BILL = "services/billing/bill.py"


def test_a_file_the_part_shares_with_a_sibling_gives_no_crossing_through_itself():
    model = {
        "Bookshop.sysml": (),
        "Bookshop/Payments.sysml": ("services/payments/**", SHARED),
        "Bookshop/Billing.sysml": ("services/billing/**", SHARED),
    }
    inside, outside = groups_of("Payments::Payments", model, frozenset({PAY, SHARED, BILL}))

    crossings = fold_crossings([calls(SHARED, BILL), calls(PAY, BILL)], inside, outside)

    assert crossings == (
        Crossing(
            "Billing::Billing",
            True,
            (("calls", 1),),
            (calls(PAY, BILL),),
            (PAY,),
            ((BILL, "bill()", ""),),
        ),
    )


def test_a_file_the_part_shares_with_its_parents_sibling_gives_no_crossing_through_itself():
    model = {
        "Bookshop.sysml": (),
        "Bookshop/Payments.sysml": ("services/payments/**", SHARED),
        "Bookshop/Payments/Gateway.sysml": ("services/payments/**", SHARED),
        "Bookshop/Payments/Checkout.sysml": ("services/checkout/**",),
        "Bookshop/Billing.sysml": ("services/billing/**", SHARED),
    }
    code = frozenset({PAY, SHARED, BILL, "services/checkout/cart.py"})
    inside, outside = groups_of("Gateway::Gateway", model, code)

    crossings = fold_crossings([calls(SHARED, BILL), calls(PAY, BILL)], inside, outside)

    assert crossings == (
        Crossing(
            "Billing::Billing",
            True,
            (("calls", 1),),
            (calls(PAY, BILL),),
            (PAY,),
            ((BILL, "bill()", ""),),
        ),
    )


def test_a_file_the_part_shares_with_its_grandparents_sibling_gives_no_crossing_through_itself():
    model = {
        "Bookshop.sysml": (),
        "Bookshop/Payments.sysml": ("services/payments/**", SHARED),
        "Bookshop/Payments/Gateway.sysml": ("services/payments/**", SHARED),
        "Bookshop/Payments/Gateway/Client.sysml": ("services/payments/**", SHARED),
        "Bookshop/Payments/Gateway/Retry.sysml": ("services/retry/**",),
        "Bookshop/Billing.sysml": ("services/billing/**", SHARED),
    }
    code = frozenset({PAY, SHARED, BILL, "services/retry/again.py"})
    inside, outside = groups_of("Client::Client", model, code)

    crossings = fold_crossings([calls(SHARED, BILL), calls(PAY, BILL)], inside, outside)

    assert crossings == (
        Crossing(
            "Billing::Billing",
            True,
            (("calls", 1),),
            (calls(PAY, BILL),),
            (PAY,),
            ((BILL, "bill()", ""),),
        ),
    )


def test_the_boundary_text_keeps_the_two_directions_apart():
    crossings = (
        Crossing(
            "Billing::Billing", True, (("calls", 2),), (calls(PAY, BILL), calls(SHARED, BILL))
        ),
        Crossing(
            "Billing::Billing", False, (("imports_from", 1),), (calls(BILL, PAY, "imports_from"),)
        ),
    )

    assert render_boundary(crossings) == "\n".join(
        [
            "- Your part uses `Billing::Billing`: 2 relations (2 calls)",
            "  - services/payments/pay.py pay() calls services/billing/bill.py bill()",
            "  - services/shared.py shared() calls services/billing/bill.py bill()",
            "- `Billing::Billing` uses your part: 1 relation (1 imports_from)",
            "  - services/billing/bill.py bill() imports_from services/payments/pay.py pay()",
        ]
    )


def test_code_in_no_part_comes_last_and_is_worded_as_such():
    report = calls("scripts/report.py", PAY)
    crossings = (
        Crossing("Zebra::Zebra", True, (("calls", 1),), (calls(PAY, "zebra/z.py"),)),
        Crossing(NO_PART, False, (("calls", 1),), (report,)),
        Crossing("Billing::Billing", True, (("calls", 1),), (calls(PAY, BILL),)),
    )

    heads = [line for line in render_boundary(crossings).splitlines() if line.startswith("- ")]

    assert heads == [
        "- Your part uses `Billing::Billing`: 1 relation (1 calls)",
        "- Your part uses `Zebra::Zebra`: 1 relation (1 calls)",
        "- Code in no part uses your part: 1 relation (1 calls)",
    ]


def test_a_part_with_no_crossing_says_so():
    assert render_boundary(()) == (
        "The code graph has no relation between your part's code and the rest of the code."
    )


# What each part used declares now, and the crossings that lie in pieces with agents of their own.


def declared(name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(name, kind, document, None, None, (), ())


BILLING_DECLARED = ModelFacts(
    elements=(
        declared("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
        declared("Billing::Billing::invoices", "port", "Bookshop/Billing.sysml"),
        declared("Billing::Billing::audit", "port", "Bookshop/Billing.sysml"),
        declared("Billing::Billing::ledger", "part", "Bookshop/Billing.sysml"),
        declared("Billing::Billing::ledger::taps", "port", "Bookshop/Billing.sysml"),
        declared("Billing::InvoicePort", "port def", "Bookshop/Billing.sysml"),
        declared("Zebra::Zebra", "part def", "Bookshop/Zebra.sysml"),
        declared("Zebra::Zebra::stripes", "port", "Bookshop/Zebra.sysml"),
    ),
    libraries=frozenset(),
    references=(
        ("Billing::Billing::invoices", "Billing::InvoicePort"),
        ("Billing::Billing::ledger", "Billing::Ledger"),
    ),
)


def uses(other: str, count: int = 1, *, outward: bool = True) -> Crossing:
    return Crossing(other, outward, (("calls", count),), (calls(PAY, BILL),))


def test_the_declared_title_is_the_line_the_cutting_turn_names():
    assert DECLARED_TITLE == "What each part your part uses declares now:"


def test_a_part_used_with_ports_lists_them_with_their_port_definitions():
    text = render_declared((uses("Billing::Billing"),), BILLING_DECLARED)

    assert text == (
        f"{DECLARED_TITLE}\n"
        "- `Billing::Billing`: its ports `audit`, "
        "`invoices` (`Billing::InvoicePort`)"
    )


def test_only_the_direct_ports_of_the_part_are_its_ports():
    text = render_declared((uses("Billing::Billing"),), BILLING_DECLARED)

    assert "taps" not in text
    assert "ledger" not in text


def test_a_part_used_with_no_port_says_that_a_port_of_yours_that_uses_it_waits():
    facts = ModelFacts(
        elements=(declared("Shared::Shared", "part def", "Bookshop/Shared.sysml"),),
        libraries=frozenset(),
    )

    text = render_declared((uses("Shared::Shared"),), facts)

    assert text == (
        f"{DECLARED_TITLE}\n"
        "- `Shared::Shared`: no port yet. A port of yours that uses it waits: give it a port "
        "definition of your own for now; a reference to one of its declarations is left out."
    )


def test_parts_are_listed_in_the_order_of_the_boundary():
    crossings = (uses("Zebra::Zebra"), uses("Billing::Billing"))

    lines = render_declared(crossings, BILLING_DECLARED).splitlines()

    assert [line.split("`")[1] for line in lines[1:]] == ["Billing::Billing", "Zebra::Zebra"]


def test_code_in_no_part_and_inward_crossings_are_never_listed_as_declaring():
    crossings = (uses(NO_PART), uses("Billing::Billing", outward=False))

    assert render_declared(crossings, BILLING_DECLARED) == ""


def test_a_part_used_once_is_listed_once_though_it_uses_the_part_too():
    crossings = (uses("Billing::Billing"), uses("Billing::Billing", outward=False))

    text = render_declared(crossings, BILLING_DECLARED)

    assert text.count("`Billing::Billing`") == 1


def test_no_crossing_declares_nothing():
    assert render_declared((), BILLING_DECLARED) == ""


def test_the_declared_text_is_the_same_for_the_same_input():
    crossings = (uses("Zebra::Zebra"), uses("Billing::Billing"))

    assert render_declared(crossings, BILLING_DECLARED) == render_declared(
        tuple(reversed(crossings)), BILLING_DECLARED
    )


def a_port(owner: str, name: str) -> ModelElement:
    return declared(f"{owner}::{name}", "port", "Bookshop/Billing.sysml")


def test_a_conjugated_port_is_shown_with_its_tilde_since_it_uses_what_it_is_typed_by():
    """mtk-p6m.66: a port typed `~P` uses P; shown as `P` it would read as offered."""
    facts = ModelFacts(
        elements=(a_port("Billing::Billing", "payments"),),
        libraries=frozenset(),
        ports=(PortTyping("Billing::Billing::payments", "Payments::PaymentRequestsPort", True),),
    )

    text = render_declared((uses("Billing::Billing"),), facts)

    assert text.endswith("its ports `payments` (`~Payments::PaymentRequestsPort`)")


def test_a_ports_typing_is_read_before_its_reference():
    facts = ModelFacts(
        elements=(a_port("Billing::Billing", "invoices"),),
        libraries=frozenset(),
        ports=(PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", False),),
        references=(("Billing::Billing::invoices", "Billing::Other"),),
    )

    text = render_declared((uses("Billing::Billing"),), facts)

    assert text.endswith("its ports `invoices` (`Billing::InvoicePort`)")


def test_a_port_with_no_typing_is_shown_with_the_first_of_its_references():
    facts = ModelFacts(
        elements=(a_port("Billing::Billing", "invoices"),),
        libraries=frozenset(),
        references=(
            ("Billing::Billing::invoices", "Billing::InvoicePort"),
            ("Billing::Billing::invoices", "Billing::Other"),
        ),
    )

    text = render_declared((uses("Billing::Billing"),), facts)

    assert text.endswith("its ports `invoices` (`Billing::InvoicePort`)")


def test_a_port_that_neither_says_is_shown_by_its_name_alone():
    facts = ModelFacts(elements=(a_port("Billing::Billing", "audit"),), libraries=frozenset())

    assert render_declared((uses("Billing::Billing"),), facts).endswith("its ports `audit`")


# When the model cannot be read (spec section 5.1).


def test_the_boundary_and_the_pieces_say_they_wait_for_a_readable_model():
    assert unreadable("boundary") == (
        "The parts beside yours cannot be listed until the model can be read (OpenSysML "
        "reports errors in it). Until then there is nothing in this section to answer."
    )
    assert unreadable("pieces") == (
        "Your pieces cannot be listed until the model can be read (OpenSysML reports errors in "
        "it). Until then there is nothing in this section to answer."
    )


def test_the_folders_need_no_model_so_they_have_no_unreadable_line():
    with pytest.raises(ValueError, match="folders"):  # for a caller past the type checker
        unreadable("folders")  # pyright: ignore[reportArgumentType]


# While the model is half written, and a part whose patterns match nothing (spec section 5.1).


def test_a_file_that_does_not_declare_its_part_says_what_waits_for_it():
    assert undeclared("boundary", "Payments::Payments", "Bookshop/Payments.sysml") == (
        "The parts beside yours cannot be listed until `Bookshop/Payments.sysml` declares your "
        "part's definition, `Payments::Payments`. Until then there is nothing in this section to "
        "answer."
    )
    assert undeclared("pieces", "Bookshop::Bookshop", "Bookshop.sysml") == (
        "Your pieces cannot be listed until `Bookshop.sysml` declares your part's definition, "
        "`Bookshop::Bookshop`. Until then there is nothing in this section to answer."
    )


def test_two_files_at_the_models_top_are_named_in_order():
    assert many_tops(["Shop.sysml", "Bookshop.sysml"]) == (
        "The model has 2 files at its top, `Bookshop.sysml` and `Shop.sysml`, so its main parts "
        "cannot be listed yet: a model has one file at its top, the system's own, and every "
        "other file of the model lies in its folder. Until then there is nothing in this section "
        "to answer."
    )


def test_a_model_with_no_file_at_its_top_has_no_main_parts_yet():
    assert no_top() == (
        "The model has no system file at its top yet, so its main parts cannot be listed: call "
        "`evidence` again after you have written the system's file. Until then there is "
        "nothing in this section to answer."
    )


def test_a_part_whose_patterns_match_no_code_file_has_nothing_the_graph_can_say():
    assert no_code("boundary") == (
        "Your part's patterns match no code file that has graph nodes, so the code graph says "
        "nothing about its boundary. There is nothing in this section to answer."
    )
    assert no_code("folders") == (
        "Your part's patterns match no code file that has graph nodes, so the code graph says "
        "nothing about its folders. There is nothing in this section to answer."
    )


def test_the_folders_of_a_part_wait_for_a_readable_model():
    assert folders_unreadable() == (
        "Your part's code files cannot be told until the model can be read (OpenSysML reports "
        "errors in it), so their folders cannot be shown. Until then there is nothing in this "
        "section to answer."
    )


def test_each_line_that_cannot_be_listed_ends_with_the_sentence_saying_so():
    waiting = [
        unreadable("boundary"),
        undeclared("pieces", "Bookshop::Bookshop", "Bookshop.sysml"),
        many_tops(["Bookshop.sysml", "Shop.sysml"]),
        no_top(),
        folders_unreadable(),
    ]
    for text in waiting:
        assert text.endswith("Until then there is nothing in this section to answer."), text
    for text in [no_code("boundary"), no_code("folders")]:
        assert text.endswith("There is nothing in this section to answer."), text


def test_a_section_that_can_be_listed_says_nothing_of_the_sentences():
    for text in all_texts():
        assert "nothing in this section to answer" not in text, text


def half_written_lines(*, reverse: bool = False) -> list[str]:
    def order[T](items: Sequence[T]) -> list[T]:
        return list(reversed(items)) if reverse else list(items)

    return [
        undeclared("boundary", "Payments::Payments", "Bookshop/Payments.sysml"),
        undeclared("pieces", "Bookshop::Bookshop", "Bookshop.sysml"),
        many_tops(order(["Bookshop.sysml", "Shop.sysml", "Store.sysml"])),
        no_top(),
        no_code("boundary"),
        no_code("folders"),
        folders_unreadable(),
        render_pieces(order(["A::A", "B::B", "C::C"]), None, None, outside=order(["A::A", "C::C"])),
    ]


# All three texts.


def all_texts(*, reverse: bool = False) -> list[str]:
    def order[T](items: Sequence[T]) -> list[T]:
        return list(reversed(items)) if reverse else list(items)

    folders = folders_of(order(FOLDER_FILES))
    folder_text = render_folders(
        folders,
        fold_relations(order(FOLDER_RELATIONS), folders),
        fold_relations(order(FOLDER_RELATIONS), singletons(order(FOLDER_FILES))),
    )
    inside, outside = groups_of("Gateway::Gateway")
    relations = [
        calls("services/payments/gateway/link.py", "services/billing/bill.py"),
        calls("services/billing/bill.py", "services/payments/gateway/client/http.py"),
        calls("scripts/report.py", "services/payments/gateway/link.py"),
    ]
    boundary_text = render_boundary(order(fold_crossings(order(relations), inside, outside)))
    pieces_text = render_pieces(order([*sorted(PIECES), "D::D"]), worked_part(), worked_totals())
    files = order(["a.py", "b.py", "c.py"])
    shape_nodes = order([nodes_of(file, [1], function=1) for file in files])
    shape_relations = order([calls("a.py", "b.py"), calls("b.py", "c.py")])
    shape_text = render_shape(
        files,
        shape_nodes,
        fold_relations(shape_relations, singletons(files)),
        frozenset(order([("a.py", "b.py"), ("b.py", "a.py")])),
    )
    return [folder_text, boundary_text, pieces_text, shape_text]


def test_the_same_input_gives_the_same_text():
    assert all_texts() == all_texts()
    assert all_texts() == all_texts(reverse=True)
    assert half_written_lines() == half_written_lines()
    assert half_written_lines() == half_written_lines(reverse=True)


# An example whose files and symbols hold digits and colons, as a graph's labels can.
ODD = RelationExample("api/v2/routes.py", "route:2()", "calls", "db/v3/store.py", "Store::save1()")


def odd_texts() -> list[str]:
    files = frozenset({ODD.source_file, ODD.target_file})
    folders = folders_of(files)
    pieces = {"A::A": frozenset({ODD.source_file}), "B::B": frozenset({ODD.target_file})}
    file_pairs = fold_relations([ODD], singletons(files))
    part = PartPairs("Shop::Shop", ("A::A", "B::B"), fold_relations([ODD], pieces))
    crossings = fold_crossings([ODD], frozenset({ODD.source_file}), {"B::B": pieces["B::B"]})
    return [
        render_folders(folders, fold_relations([ODD], folders), file_pairs),
        render_boundary(crossings),
        render_pieces(["A::A", "B::B"], part, totals(file_pairs, pieces, files)),
    ]


def test_an_example_comes_out_as_the_graph_gave_it():
    for text in odd_texts():
        assert f"  - {example_text(ODD)}" in text.splitlines(), text


def test_no_text_adds_a_line_number_to_a_path():
    for text in odd_texts():
        for path in (ODD.source_file, ODD.target_file):
            assert not re.search(rf"{re.escape(path)}:\d", text), text
    for text in half_written_lines():
        assert not re.search(r"\.sysml:\d", text), text


# The evidence of step 5: tests, ways in and documents (requirements and views design, 4.2 to 4.4)

BILLING_TEST = "tests/test_billing.py"
ISSUES = RelationExample(
    BILLING_TEST, "test_issue_invoice()", "calls", "services/billing.py", "issue_invoice()"
)
IMPORTS = RelationExample(
    BILLING_TEST, "test_billing.py", "imports", "services/billing.py", "billing"
)
CHARGES = RelationExample(
    BILLING_TEST, "test_issue_invoice()", "calls", "services/pay.py", "charge()"
)
HELPS = RelationExample("services/billing.py", "issue_invoice()", "calls", BILLING_TEST, "helper()")


def reach_of(test: str, groups: Mapping[str, frozenset[str]], *relations: RelationExample):
    return FileReach(test, fold_crossings(relations, frozenset({test}), groups))


BILLING_GROUPS = {
    "Billing::Billing": frozenset({"services/billing.py"}),
    "Payments::Payments": frozenset({"services/pay.py"}),
}


def test_step_5s_kinds_have_their_titles():
    assert TESTS_TITLE == "Your part's test files, and what they reach in the code graph:"
    assert WAYS_IN_TITLE == "The ways in, and the definitions that may type an actor:"
    assert DOCUMENTS_TITLE == (
        "The repository's documents, the kept files that are documents by their name "
        "(other kept files can still be read in the repository, but are not sources to cite):"
    )


def test_a_parts_test_file_shows_its_relations_into_the_part_and_the_other_parts_it_reaches():
    reach = reach_of(BILLING_TEST, BILLING_GROUPS, ISSUES, IMPORTS, CHARGES)

    assert render_tests("Billing::Billing", [reach]) == (
        f"`{BILLING_TEST}`:\n"
        "- It uses your part: 2 relations (1 calls, 1 imports)\n"
        f"  - {example_text(ISSUES)}\n"
        f"  - {example_text(IMPORTS)}\n"
        "- It also uses `Payments::Payments`: 1 relation (1 calls)\n"
        f"  - {example_text(CHARGES)}"
    )


def test_a_relation_from_the_part_into_its_test_file_is_worded_the_other_way():
    reach = reach_of(BILLING_TEST, BILLING_GROUPS, HELPS)

    assert render_tests("Billing::Billing", [reach]).splitlines()[1] == (
        "- Your part uses it: 1 relation (1 calls)"
    )


def test_the_test_files_come_in_the_order_of_their_paths():
    later = reach_of("tests/test_z.py", BILLING_GROUPS)
    earlier = reach_of(BILLING_TEST, BILLING_GROUPS, ISSUES)

    heads = [line for line in render_tests("Billing::Billing", [later, earlier]).splitlines()]
    assert [line for line in heads if line.startswith("`")] == [
        f"`{BILLING_TEST}`:",
        "`tests/test_z.py`: the code graph relates it to no code file, test files aside.",
    ]


def test_a_part_with_no_test_file_of_its_own_is_told_so_in_one_sentence():
    assert render_tests("Billing::Billing", []) == (
        "Your part has no test file of its own: a test file is the part's whose code the code "
        "graph relates it to most."
    )


def test_at_the_root_the_test_files_that_reach_no_part_show_the_code_in_no_part_they_reach():
    loose = {NO_PART: frozenset({"scripts/seed.py"})}
    seeds = RelationExample(BILLING_TEST, "test_seed()", "calls", "scripts/seed.py", "seed()")

    assert render_tests(None, [reach_of(BILLING_TEST, loose, seeds)]) == (
        f"`{BILLING_TEST}`:\n- It uses code in no part: 1 relation (1 calls)\n"
        f"  - {example_text(seeds)}"
    )
    assert render_tests(None, []) == (
        "The root has no test file of its own: a test file is the root's only when it reaches "
        "the code of no part."
    )


def test_the_tests_and_the_ways_in_wait_for_a_readable_model():
    assert unreadable("tests") == (
        "Your test files cannot be listed until the model can be read (OpenSysML reports errors "
        "in it). Until then there is nothing in this section to answer."
    )
    assert unreadable("ways in") == (
        "The ways in cannot be listed until the model can be read (OpenSysML reports errors in "
        "it). Until then there is nothing in this section to answer."
    )
    assert undeclared("tests", "Billing::Billing", "Bookshop/Billing.sysml") == (
        "Your test files cannot be listed until `Bookshop/Billing.sysml` declares your part's "
        "definition, `Billing::Billing`. Until then there is nothing in this section to answer."
    )


def documented(name: str, kind: ElementKind, document: str, doc: str | None) -> ModelElement:
    return ModelElement(name, kind, document, doc, None, (), ())


WAYS_FACTS = ModelFacts(
    elements=(
        documented("Bookshop::Bookshop", "part def", "Bookshop.sysml", "Sells books."),
        documented("BookshopContext::CardProvider", "part def", "Bookshop.sysml", "Charges cards."),
        documented("BookshopContext::Customer", "part def", "Bookshop.sysml", None),
        documented("Payments::Payments", "part def", "Bookshop/Payments.sysml", "Takes payment."),
        documented("Payments::Refund", "action def", "Bookshop/Payments.sysml", "Refunds\n  it."),
        documented("Payments::ChargeOrder", "action def", "Bookshop/Payments.sysml", "Charges."),
        documented("Billing::IssueInvoice", "action def", "Bookshop/Billing.sysml", "Issues."),
        documented("Payments::Charge", "item def", "Bookshop/Payments.sysml", "A charge."),
    ),
    libraries=frozenset(),
)


def test_the_ways_in_come_under_the_part_whose_file_declares_each_with_the_actors_beside():
    assert render_ways_in(WAYS_FACTS, "Bookshop") == (
        "The model's ways in, under the part whose file declares each:\n"
        "- in `Bookshop/Billing.sysml`, whose own definition is not declared:\n"
        "  - `Billing::IssueInvoice`: Issues.\n"
        "- `Payments::Payments`:\n"
        "  - `Payments::ChargeOrder`: Charges.\n"
        "  - `Payments::Refund`: Refunds it.\n"
        "The definitions that may type an actor, declared in `Bookshop.sysml`, the system's own "
        "file:\n"
        "- `BookshopContext::CardProvider`: Charges cards.\n"
        "- `BookshopContext::Customer`"
    )


def test_a_model_with_no_way_in_and_no_outside_says_both():
    bare = ModelFacts(WAYS_FACTS.elements[:1], frozenset())

    assert render_ways_in(bare, "Bookshop") == (
        "The model has no action definition, so it has no way in to list.\n"
        "`Bookshop.sysml`, the system's own file, declares no definition beside the system's that "
        "may type an actor."
    )


def test_the_actors_wait_for_the_systems_own_file_to_be_told():
    assert render_ways_in(WAYS_FACTS, None).splitlines()[-1] == (
        "The system's own file cannot be told yet (the model has no single file at its top), so "
        "the definitions that may type an actor cannot be listed."
    )


def test_the_ways_in_evidence_leaves_out_the_contexts_definition_and_non_part_definitions():
    facts = ModelFacts(
        elements=(
            documented("Bookshop::Bookshop", "part def", "Bookshop.sysml", "Sells books."),
            documented("Bookshop::PaymentPort", "port def", "Bookshop.sysml", "Takes payments."),
            documented(
                "BookshopContext::CardProvider", "part def", "Bookshop.sysml", "Charges cards."
            ),
            documented(
                "BookshopContext::BookshopContext", "part def", "Bookshop.sysml", "The context."
            ),
            documented(
                "BookshopContext::BookshopContext::bookshop", "part", "Bookshop.sysml", None
            ),
            documented(
                "BookshopContext::Environment", "part def", "Bookshop.sysml", "Another context."
            ),
            documented("BookshopContext::Environment::shop", "part", "Bookshop.sysml", None),
        ),
        libraries=frozenset(),
        references=(
            ("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop"),
            ("BookshopContext::Environment::shop", "Bookshop::Bookshop"),
        ),
    )

    text = render_ways_in(facts, "Bookshop")

    assert "- `BookshopContext::CardProvider`: Charges cards." in text
    assert "BookshopContext::BookshopContext" not in text
    assert "BookshopContext::Environment" not in text
    assert "Bookshop::PaymentPort" not in text


def test_when_only_the_system_and_its_context_exist_no_actor_definition_is_listed():
    facts = ModelFacts(
        elements=(
            documented("Bookshop::Bookshop", "part def", "Bookshop.sysml", "Sells books."),
            documented(
                "BookshopContext::BookshopContext", "part def", "Bookshop.sysml", "The context."
            ),
            documented(
                "BookshopContext::BookshopContext::bookshop", "part", "Bookshop.sysml", None
            ),
        ),
        libraries=frozenset(),
        references=(("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop"),),
    )

    assert render_ways_in(facts, "Bookshop") == (
        "The model has no action definition, so it has no way in to list.\n"
        "`Bookshop.sysml`, the system's own file, declares no definition beside the system's that "
        "may type an actor."
    )


def test_the_documents_are_listed_by_path():
    assert render_documents(["docs/requirements.md", "README.md"]) == (
        "- `README.md`\n- `docs/requirements.md`"
    )
    assert render_documents([]) == "The repository has no kept file that is a document by its name."
    assert render_documents([".gitignore", "LICENSE.txt", "favicon.png", "requirements.txt"]) == (
        "The repository has no kept file that is a document by its name."
    )


def test_the_documents_evidence_for_the_four_java_repositories_shows_only_documents():
    # Plain path lists from the 2026-11-29 index-only previews of four real Java repositories
    # (kept non-code files, plus .sql/.yml samples from spring-petclinic's kept files).
    spring_petclinic = [
        ".devcontainer/Dockerfile",
        ".devcontainer/devcontainer.json",
        ".editorconfig",
        ".gitattributes",
        ".gitignore",
        ".mvn/wrapper/maven-wrapper.properties",
        "LICENSE.txt",
        "README.md",
        "docker-compose.yml",
        "gradle/wrapper/gradle-wrapper.jar",
        "gradle/wrapper/gradle-wrapper.properties",
        "gradlew.bat",
        "mvnw.cmd",
        "src/checkstyle/nohttp-checkstyle-suppressions.xml",
        "src/checkstyle/nohttp-checkstyle.xml",
        "src/main/resources/application-mysql.properties",
        "src/main/resources/application-postgres.properties",
        "src/main/resources/application.properties",
        "src/main/resources/banner.txt",
        "src/main/resources/db/h2/schema.sql",
        "src/main/resources/db/mysql/petclinic_db_setup_mysql.txt",
        "src/main/resources/db/postgres/petclinic_db_setup_postgres.txt",
        "src/main/resources/messages/messages.properties",
        "src/main/resources/messages/messages_de.properties",
        "src/main/resources/messages/messages_en.properties",
        "src/main/resources/messages/messages_es.properties",
        "src/main/resources/messages/messages_fa.properties",
        "src/main/resources/messages/messages_hi.properties",
        "src/main/resources/messages/messages_ja.properties",
        "src/main/resources/messages/messages_ko.properties",
        "src/main/resources/messages/messages_pt.properties",
        "src/main/resources/messages/messages_ru.properties",
        "src/main/resources/messages/messages_tr.properties",
        "src/main/resources/static/resources/css/petclinic.css",
        "src/main/resources/static/resources/fonts/montserrat-webfont.eot",
        "src/main/resources/static/resources/fonts/montserrat-webfont.svg",
        "src/main/resources/static/resources/fonts/montserrat-webfont.ttf",
        "src/main/resources/static/resources/fonts/montserrat-webfont.woff",
        "src/main/resources/static/resources/fonts/varela_round-webfont.eot",
        "src/main/resources/static/resources/fonts/varela_round-webfont.svg",
        "src/main/resources/static/resources/fonts/varela_round-webfont.ttf",
        "src/main/resources/static/resources/fonts/varela_round-webfont.woff",
        "src/main/resources/static/resources/images/favicon.png",
        "src/main/resources/static/resources/images/pets.png",
        "src/main/resources/static/resources/images/spring-logo-dataflow-mobile.png",
        "src/main/resources/static/resources/images/spring-logo-dataflow.png",
        "src/main/resources/static/resources/images/spring-logo.svg",
        "src/main/resources/templates/error.html",
        "src/main/resources/templates/fragments/inputField.html",
        "src/main/resources/templates/fragments/layout.html",
        "src/main/resources/templates/fragments/selectField.html",
        "src/main/resources/templates/owners/createOrUpdateOwnerForm.html",
        "src/main/resources/templates/owners/findOwners.html",
        "src/main/resources/templates/owners/ownerDetails.html",
        "src/main/resources/templates/owners/ownersList.html",
        "src/main/resources/templates/pets/createOrUpdatePetForm.html",
        "src/main/resources/templates/pets/createOrUpdateVisitForm.html",
        "src/main/resources/templates/vets/vetList.html",
        "src/main/resources/templates/welcome.html",
        "src/main/scss/header.scss",
        "src/main/scss/petclinic.scss",
        "src/main/scss/responsive.scss",
        "src/main/scss/typography.scss",
        "src/test/jmeter/petclinic_test_plan.jmx",
    ]
    jwbf = [
        "build.xml",
        "src/main/java/net/sourceforge/jwbf/core/actions/package.html",
        "src/main/java/net/sourceforge/jwbf/core/bots/package.html",
        "src/main/java/net/sourceforge/jwbf/core/contentRep/packageOff.html",
        "src/main/java/net/sourceforge/jwbf/core/package.html",
        "src/main/java/net/sourceforge/jwbf/mediawiki/bots/package.html",
        "src/main/java/net/sourceforge/jwbf/mediawiki/contentRep/package.html",
        "src/main/java/net/sourceforge/jwbf/zim/bots/package.html",
        "src/main/resources/default-site.vm",
        "src/test/java/net/sourceforge/jwbf/core/contentRep/package.html",
    ]
    follow = [
        "LICENSE.txt",
        "build.xml",
        "src/main/java/ghm/follow/gui/package.html",
        "src/main/java/ghm/follow/package.html",
        "src/main/resources/ghm/follow/FollowAppResourceBundle.properties",
        "src/main/resources/ghm/follow/config/cog_edit.png",
        "src/main/resources/ghm/follow/config/followApp.properties.prototype",
        "src/main/resources/ghm/follow/gui/comment.png",
        "src/main/resources/ghm/follow/gui/help.png",
        "src/main/resources/logback.xml",
    ]
    lagoon = [
        "LICENSE.txt",
        "build.xml",
        "src/main/resources/lagoon.mf",
        "src/main/resources/nu/staldal/lagoon/filestorage/FileStorage",
        "src/main/resources/nu/staldal/lagoon/producer/format-html",
        "src/main/resources/nu/staldal/lagoon/producer/parse",
        "src/main/resources/nu/staldal/xmlutil/package.html",
        "src/main/resources/nu/staldal/xodus/package.html",
        "src/main/resources/nu/staldal/xtree/package.html",
        "src/main/resources/style/imageindex.xsl",
        "src/test/resources/nu/staldal/xtree/xtree.xml",
    ]

    assert render_documents(spring_petclinic).splitlines() == [
        "- `README.md`",
        "- `src/main/resources/banner.txt`",
        "- `src/main/resources/db/mysql/petclinic_db_setup_mysql.txt`",
        "- `src/main/resources/db/postgres/petclinic_db_setup_postgres.txt`",
    ]  # its Thymeleaf templates are web assets, no documents
    assert render_documents(jwbf).splitlines() == [
        "- `src/main/java/net/sourceforge/jwbf/core/actions/package.html`",
        "- `src/main/java/net/sourceforge/jwbf/core/bots/package.html`",
        "- `src/main/java/net/sourceforge/jwbf/core/package.html`",
        "- `src/main/java/net/sourceforge/jwbf/mediawiki/bots/package.html`",
        "- `src/main/java/net/sourceforge/jwbf/mediawiki/contentRep/package.html`",
        "- `src/main/java/net/sourceforge/jwbf/zim/bots/package.html`",
        "- `src/test/java/net/sourceforge/jwbf/core/contentRep/package.html`",
    ]
    assert render_documents(follow).splitlines() == [
        "- `src/main/java/ghm/follow/gui/package.html`",
        "- `src/main/java/ghm/follow/package.html`",
    ]
    assert render_documents(lagoon).splitlines() == [
        "- `src/main/resources/nu/staldal/xmlutil/package.html`",
        "- `src/main/resources/nu/staldal/xodus/package.html`",
        "- `src/main/resources/nu/staldal/xtree/package.html`",
    ]


def test_at_most_200_documents_are_listed_and_a_line_says_how_many_are_not():
    files = [f"docs/{number:03}.md" for number in range(MAX_DOCUMENTS + 3)]

    lines = render_documents(files).splitlines()

    assert MAX_DOCUMENTS == 200
    assert lines[:2] == ["- `docs/000.md`", "- `docs/001.md`"]
    assert len(lines) == MAX_DOCUMENTS + 1
    assert lines[-1] == "3 more files are not shown."
    assert render_documents(files[: MAX_DOCUMENTS + 1]).splitlines()[-1] == (
        "1 more file is not shown."
    )


# The ports of the pieces.


def _piece_ports_facts(
    *, references: tuple[tuple[str, str], ...], ports: tuple[PortTyping, ...] = ()
) -> ModelFacts:
    def element(name: str, kind: ElementKind) -> ModelElement:
        return ModelElement(name, kind, "Payments.sysml", None, None, (), ())

    return ModelFacts(
        (
            element("Payments::Checkout", "part def"),
            element("Payments::Checkout::gateway", "port"),
            element("Payments::Checkout::invoices", "port"),
            element("Payments::Checkout::gateway::inner", "port"),
            element("Gateway::Gateway", "part def"),
            element("Gateway::Gateway::note", "attribute def"),
        ),
        frozenset(),
        references=references,
        ports=ports,
    )


def test_a_piece_with_two_ports_lists_both_with_their_types():
    facts = _piece_ports_facts(
        references=(
            ("Payments::Checkout::gateway", "Gateway::ChargePort"),
            ("Payments::Checkout::invoices", "Billing::InvoicePort"),
        )
    )

    text = render_piece_ports(facts, ["Payments::Checkout"])

    assert text == (
        "The ports of your pieces:\n"
        "- `Payments::Checkout`: `gateway : Gateway::ChargePort`, "
        "`invoices : Billing::InvoicePort`"
    )


def test_a_ports_typing_comes_first_with_a_tilde_when_conjugated_and_its_reference_after():
    facts = _piece_ports_facts(
        references=(
            ("Payments::Checkout::gateway", "Gateway::ChargePort"),
            ("Payments::Checkout::invoices", "Billing::InvoicePort"),
        ),
        ports=(PortTyping("Payments::Checkout::gateway", "Gateway::ChargePort", conjugated=True),),
    )

    text = render_piece_ports(facts, ["Payments::Checkout"])

    assert text.endswith("`gateway : ~Gateway::ChargePort`, `invoices : Billing::InvoicePort`")


def test_a_port_typed_and_not_conjugated_shows_its_definition_alone():
    facts = _piece_ports_facts(
        references=(),
        ports=(
            PortTyping("Payments::Checkout::invoices", "Billing::InvoicePort", conjugated=False),
        ),
    )

    text = render_piece_ports(facts, ["Payments::Checkout"])

    assert text.endswith("`gateway`, `invoices : Billing::InvoicePort`")


def test_a_piece_with_no_port_says_no_port():
    facts = _piece_ports_facts(references=())

    text = render_piece_ports(facts, ["Gateway::Gateway"])

    assert text == "The ports of your pieces:\n- `Gateway::Gateway`: no port"


def test_a_port_nested_deeper_than_the_pieces_own_usages_is_not_listed():
    facts = _piece_ports_facts(references=())

    text = render_piece_ports(facts, ["Payments::Checkout"])

    assert "inner" not in text


def test_a_port_whose_type_is_not_one_of_the_models_declarations_shows_no_type():
    facts = _piece_ports_facts(references=(("Payments::Checkout::gateway", "Gateway::ChargePort"),))

    text = render_piece_ports(facts, ["Payments::Checkout"])

    assert text.endswith("`gateway : Gateway::ChargePort`, `invoices`")


def test_the_pieces_are_listed_sorted():
    facts = _piece_ports_facts(references=())

    text = render_piece_ports(facts, ["Payments::Checkout", "Gateway::Gateway"])

    assert text.splitlines()[1:] == [
        "- `Gateway::Gateway`: no port",
        "- `Payments::Checkout`: `gateway`, `invoices`",
    ]


# The shape of the code graph over a part's code: the evidence of the kind "shape"


def nodes_of(file: str, communities: Sequence[int] = (), /, **kinds: int) -> FileNodes:
    counted = tuple(sorted(kinds.items(), key=lambda item: (-item[1], item[0])))
    return FileNodes(file, counted, tuple(communities))


def relating(files: Sequence[str], *links: tuple[str, str, int]) -> list[PairRelations]:
    """The relations between `files`, each file alone, as `RunFiles.relations` folds them for the
    shape: a link `(one, other, n)` is `n` calls from `one` into `other`."""
    relations = [
        RelationExample(one, f"f{i}()", "calls", other, f"g{i}()")
        for one, other, count in links
        for i in range(count)
    ]
    return list(fold_relations(relations, singletons(files)))


def shape_of(
    files: Sequence[str],
    nodes: Sequence[FileNodes] = (),
    links: Sequence[tuple[str, str, int]] = (),
    uses: Sequence[tuple[str, str]] = (),
) -> str:
    return render_shape(files, nodes, relating(files, *links), frozenset(uses))


def test_the_shape_has_its_title():
    assert SHAPE_TITLE == "The shape of the code graph over your part's code:"


def test_the_shape_counts_the_files_and_their_symbols_by_kind():
    files = ["a.py", "b.py", "c.py"]
    nodes = [
        nodes_of("a.py", function=2, **{"class": 1}),
        nodes_of("b.py", function=3, symbol=1),
        nodes_of("c.py"),  # a file with only its own node: no symbols
    ]

    first = shape_of(files, nodes).splitlines()[0]

    assert first == (
        "Your part's code (the repository's, at the system): 3 files, with 1 class, 5 functions "
        "and 1 other symbol."
    )


def test_the_shape_of_a_part_of_one_file_with_no_symbols_says_so_in_the_plural_it_needs():
    first = shape_of(["a.py"], [nodes_of("a.py")]).splitlines()[0]

    assert first == (
        "Your part's code (the repository's, at the system): 1 file, with 0 classes, 0 functions "
        "and 0 other symbols."
    )


def test_the_shape_ignores_the_symbols_of_a_file_that_is_not_the_parts():
    nodes = [nodes_of("a.py", function=1), nodes_of("elsewhere.py", function=9, symbol=9)]

    assert "1 file, with 0 classes, 1 function and 0 other symbols." in shape_of(["a.py"], nodes)


def test_the_most_related_files_come_most_first_then_by_path():
    files = ["a.py", "b.py", "c.py", "d.py", "e.py"]
    links = [("b.py", "c.py", 3), ("a.py", "c.py", 1), ("a.py", "d.py", 1), ("d.py", "e.py", 1)]

    lines = shape_of(files, links=links).splitlines()

    start = lines.index("The most related files, by their relations to other files of it:")
    assert lines[start + 1 : start + 6] == [
        "- `c.py`: 4 relations",
        "- `b.py`: 3 relations",
        "- `a.py`: 2 relations",
        "- `d.py`: 2 relations",
        "- `e.py`: 1 relation",
    ]


def test_a_file_with_no_relation_is_not_among_the_most_related():
    lines = shape_of(["a.py", "b.py", "lonely.py"], links=[("a.py", "b.py", 1)]).splitlines()

    assert not any("lonely.py" in line for line in lines)


def test_the_most_related_files_stop_at_ten_and_say_how_many_are_not_shown():
    files = ["hub.py", *(f"f{n:02}.py" for n in range(12))]
    links = [("hub.py", file, 1) for file in files[1:]]

    lines = shape_of(files, links=links).splitlines()

    start = lines.index("The most related files, by their relations to other files of it:")
    shown = [line for line in lines[start + 1 :] if line.startswith("- `")]
    assert shown[:10] == [
        "- `hub.py`: 12 relations",
        *(f"- `f{n:02}.py`: 1 relation" for n in range(9)),
    ]
    assert "3 more files with relations are not shown." in lines


def test_a_part_whose_files_no_relation_joins_has_no_most_related_files():
    text = shape_of(["a.py", "b.py"])

    assert "The most related files, by their relations to other files of it: none." in text


def test_a_community_that_holds_two_files_of_the_part_is_shown_and_one_with_one_is_not():
    files = ["a.py", "b.py", "c.py"]
    nodes = [
        nodes_of("a.py", [4], function=1),
        nodes_of("b.py", [4], function=1),
        nodes_of("c.py", [7], function=1),
    ]

    lines = shape_of(files, nodes).splitlines()

    start = lines.index("graphify's communities over these files:")
    assert lines[start + 1] == "- community 4: 2 files of your part: `a.py`, `b.py`"
    assert not any("community 7" in line for line in lines)


def test_the_files_of_a_community_beyond_the_part_are_counted():
    files = ["a.py", "b.py"]
    nodes = [
        nodes_of("a.py", [1]),
        nodes_of("b.py", [1]),
        nodes_of("other/x.py", [1]),
        nodes_of("other/y.py", [1, 2]),
        nodes_of("other/z.py", [2]),
    ]

    text = shape_of(files, nodes)

    assert "- community 1: 2 files of your part and 2 files beyond your part: `a.py`, `b.py`" in (
        text.splitlines()
    )


def test_a_community_shows_eight_files_and_counts_the_rest():
    files = [f"f{n:02}.py" for n in range(10)]
    nodes = [nodes_of(file, [3]) for file in files]

    text = shape_of(files, nodes)

    shown = ", ".join(f"`{file}`" for file in files[:8])
    assert f"- community 3: 10 files of your part: {shown} and 2 more" in text.splitlines()


def test_the_communities_come_the_largest_first_then_by_number_and_stop_at_ten():
    small = [f"s{n:02}.py" for n in range(2)]
    large = [f"l{n}.py" for n in range(3)]
    nodes = [nodes_of(file, [50]) for file in small] + [nodes_of(file, [60]) for file in large]
    pairs = [(f"p{n:02}a.py", f"p{n:02}b.py", 100 + n) for n in range(11)]
    nodes += [nodes_of(file, [number]) for file, _, number in pairs]
    nodes += [nodes_of(file, [number]) for _, file, number in pairs]
    files = [*small, *large, *(file for one, other, _ in pairs for file in (one, other))]

    lines = shape_of(files, nodes).splitlines()

    start = lines.index("graphify's communities over these files:")
    numbers = [line.split(":")[0] for line in lines[start + 1 : start + 11]]
    assert numbers == [
        "- community 60",
        "- community 50",
        *(f"- community {100 + n}" for n in range(8)),
    ]
    assert "3 more communities are not shown." in lines


def test_a_part_none_of_whose_communities_holds_two_of_its_files_says_so():
    nodes = [nodes_of("a.py", [1]), nodes_of("b.py", [2])]

    text = shape_of(["a.py", "b.py"], nodes)

    assert "graphify's communities over these files: none holds two files of your part." in text


def test_files_that_use_each_other_round_are_listed_and_none_says_none():
    files = ["a.py", "b.py", "c.py"]

    round_text = shape_of(files, uses=[("a.py", "b.py"), ("b.py", "a.py"), ("b.py", "c.py")])
    straight = shape_of(files, uses=[("a.py", "b.py"), ("b.py", "c.py")])

    assert "Files that use each other round in a cycle:\n- `a.py`, `b.py`" in round_text
    assert "c.py`" not in round_text.split("Files that use each other round")[1]
    assert straight.splitlines()[-1] == "Files that use each other round in a cycle: none."


def test_the_cycles_are_capped_in_their_number_and_their_files():
    files = [f"c{n}/f{k}.py" for n in range(6) for k in range(10)]
    uses = [(f"c{n}/f{k}.py", f"c{n}/f{(k + 1) % 10}.py") for n in range(6) for k in range(10)]

    lines = shape_of(files, uses=uses).splitlines()

    cycles = [line for line in lines if line.startswith("- `c")]
    assert len(cycles) == 5
    assert cycles[0].endswith("`c0/f7.py` and 2 more")
    assert "1 more cycle is not shown." in lines


def test_a_part_with_no_code_has_nothing_the_graph_can_say_of_its_shape():
    assert no_code("shape") == (
        "Your part's patterns match no code file that has graph nodes, so the code graph says "
        "nothing about its shape. There is nothing in this section to answer."
    )


def test_the_shape_of_a_part_waits_for_a_readable_model():
    assert unreadable("shape") == (
        "The shape of your part's code cannot be listed until the model can be read (OpenSysML "
        "reports errors in it). Until then there is nothing in this section to answer."
    )


# --- what MAGE generates for a specification turn (rulings R37) ----------------------------------

BILLING_STATE = SysmlDocument(
    "Bookshop/Billing/BillingState.tla", "---- MODULE BillingState ----\n====\n"
)
NOT_FOLLOWED = (
    "Billing::Billing",
    "Billing::IssueInvoice::takeOrderId reaches no single element of a port of the part, a form "
    "the specification does not follow yet: the part is not specified.",
)


def test_the_generated_modules_are_shown_as_checkout_pointers_that_no_agent_can_change():
    text = render_generated((BILLING_STATE,), ())

    assert "- `/Bookshop/Billing/BillingState.tla` (2 lines; generated state module)" in text
    assert "````" not in text
    assert "no agent can change them" in text
    assert "the exact checks run SANY and TLC on them with the Fill files" in text


def test_a_definition_mage_generates_nothing_for_is_named_once_with_each_reason_and_needs_no_fill():
    other = ("Billing::Billing", NOT_FOLLOWED[1].replace("takeOrderId", "takeCurrency"))
    text = render_generated((), (NOT_FOLLOWED, other))

    assert (
        text.count("MAGE generates no module for `Billing::Billing`, so it is not specified:\n")
        == 1
    )
    assert "\n- Billing::IssueInvoice::takeOrderId reaches no single element of a port" in text
    assert "\n- Billing::IssueInvoice::takeCurrency reaches no single element of a port" in text
    assert "Write no Fill for it" in text
    assert "no agent can change them" not in text  # no module is shown


def test_a_turn_with_nothing_generated_and_nothing_to_specify_says_so():
    assert render_generated((), ()) == "MAGE generates no module for this piece of work."


def test_what_a_generated_composition_leaves_out_is_named_and_needs_no_fill_of_its_own():
    # rulings R40: the composition is written from its leaves; the part's own action is not
    left = (
        "Payments::Payments",
        "Payments::Audit is performed by Payments::Payments, a part with pieces: the "
        "specification does not follow it yet, so it is not specified and the composition "
        "leaves it out",
    )
    text = render_generated((BILLING_STATE,), (), left_out=(left,))

    assert "MAGE's module for `Payments::Payments` leaves out, so they are not specified:\n" in text
    assert f"\n- {left[1]}" in text
    assert "no Fill answers for them" in text
    assert "Write no Fill for it" not in text


# What a test file observes (`mtk-dq6.51`): the lines a case or a requirement may cite


def test_a_parts_test_file_shows_each_of_its_tests_with_the_lines_it_observes_on():
    reach = reach_of(BILLING_TEST, BILLING_GROUPS, ISSUES)
    observed = (
        Observation(BILLING_TEST, 8, "test_issue", "assert", 'assert invoice.number == "INV-1"'),
        Observation(BILLING_TEST, 12, "test_refused", "raises", "with pytest.raises(ValueError):"),
    )

    text = render_tests("Billing::Billing", [reach], {BILLING_TEST: observed})

    assert text.endswith(
        f"What `{BILLING_TEST}` observes, the only lines a claim of it may rest on:\n"
        "- `test_issue`:\n"
        '  - line 8 (assert): `assert invoice.number == "INV-1"`\n'
        "- `test_refused`:\n"
        "  - line 12 (raises): `with pytest.raises(ValueError):`"
    )


def test_a_test_file_that_observes_nothing_is_said_to():
    reach = reach_of(BILLING_TEST, BILLING_GROUPS, ISSUES)
    unread = render_tests("Billing::Billing", [reach], {})
    text = render_tests("Billing::Billing", [reach], {BILLING_TEST: ()})

    assert unread == render_tests("Billing::Billing", [reach])  # a file MAGE could not read
    assert text.endswith(
        f"`{BILLING_TEST}` observes nothing MAGE reads (no assertion, mock verification or "
        "expected exception): a case of it rests on nothing, so state that it verifies nothing."
    )


def test_the_observations_of_every_test_file_are_listed_by_file_and_test():
    observed = (
        Observation("tests/test_b.py", 3, "test_b", "verify", "verify(owners).save(owner);"),
        Observation("tests/test_a.py", 5, None, "assert", "assert VERSION == 2"),
    )

    assert render_observations(observed) == (
        "`tests/test_a.py`:\n"
        "- outside every test:\n"
        "  - line 5 (assert): `assert VERSION == 2`\n"
        "`tests/test_b.py`:\n"
        "- `test_b`:\n"
        "  - line 3 (verify): `verify(owners).save(owner);`"
    )
    assert render_observations(()) == (
        "No test file observes anything MAGE reads (no assertion, mock verification or "
        "expected exception), so no requirement can be drawn from a test."
    )


def test_generated_pointers_omit_module_bodies_and_include_line_counts_and_roles():
    run = SysmlDocument(
        "Bookshop/Billing/Billing.tla",
        "---- MODULE Billing ----\n"
        "IssueInvoice_issue(p) ==\n"
        '    /\\ step_IssueInvoice\' = [step_IssueInvoice EXCEPT ![p] = "issue"]\n'
        "    /\\ UNCHANGED <<cur_IssueInvoice, ch_invoices_amount, ch_invoices_invoice, "
        "env_invoices_amount>>\n"
        "    /\\ UNCHANGED agentVars\n"
        "Next == UNCHANGED <<a, b>>\n"
        "====\n",
    )
    cfg = SysmlDocument("Bookshop/Billing/Billing.cfg", "SPECIFICATION Spec\n")

    text = render_generated((run, cfg), ())

    assert "- `/Bookshop/Billing/Billing.tla` (7 lines; generated run module)" in text
    assert "- `/Bookshop/Billing/Billing.cfg` (1 line; base cfg)" in text
    assert "ch_invoices_amount" not in text
    assert "````" not in text
