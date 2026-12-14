from mage_modeling.problems import (
    MAX_RENDERED,
    Problem,
    ProblemCode,
    codes_of,
    places,
    render,
    render_owned,
)

PACKAGES = {"Payments": "Bookshop/Payments.sysml", "Orders": "Bookshop/Orders.sysml"}


def _problem(where: str, also: str | None = None) -> Problem:
    return Problem("invalid", where, "message", also)


def test_places_of_a_file_and_line_is_that_file() -> None:
    assert places(_problem("Bookshop/Payments.sysml:12"), PACKAGES) == {"Bookshop/Payments.sysml"}


def test_places_of_a_model_file_alone_is_that_file() -> None:
    assert places(_problem("Bookshop/Orders.sysml"), PACKAGES) == {"Bookshop/Orders.sysml"}


def test_places_of_a_qualified_name_is_the_file_of_its_package() -> None:
    assert places(_problem("Payments::Gateway"), PACKAGES) == {"Bookshop/Payments.sysml"}


def test_places_of_a_qualified_name_with_an_unknown_package_is_empty() -> None:
    assert places(_problem("Shipping::Courier"), PACKAGES) == frozenset()
    assert places(_problem("Payments::Gateway"), {}) == frozenset()


def test_places_of_a_repeat_includes_the_first_declarations_file() -> None:
    problem = _problem("Bookshop/Payments.sysml:12", also="Bookshop/Orders.sysml")
    assert places(problem, PACKAGES) == {"Bookshop/Payments.sysml", "Bookshop/Orders.sysml"}


def test_places_of_a_specification_module_with_or_without_its_line_is_that_file() -> None:
    assert places(_problem("Bookshop/BillingFill.tla:12"), PACKAGES) == {"Bookshop/BillingFill.tla"}
    assert places(_problem("Bookshop/BillingFill.tla"), PACKAGES) == {"Bookshop/BillingFill.tla"}


def test_places_of_a_specification_configuration_with_or_without_its_line_is_that_file() -> None:
    assert places(_problem("Bookshop/Billing_test_paid.cfg:3"), PACKAGES) == {
        "Bookshop/Billing_test_paid.cfg"
    }
    assert places(_problem("Bookshop/Billing.cfg"), PACKAGES) == {"Bookshop/Billing.cfg"}


def test_places_of_a_code_file_an_id_or_the_model_is_empty() -> None:
    assert places(_problem("services/billing.py"), PACKAGES) == frozenset()
    assert places(_problem("a1b2c3"), PACKAGES) == frozenset()
    assert places(_problem("model"), PACKAGES) == frozenset()


def test_render_owned_with_both_lists() -> None:
    text = render_owned([_problem("model")], [_problem("Bookshop/Orders.sysml:1")])
    assert text == (
        "In your files:\ninvalid model: message\n"
        "In files you may not write (set aside: the agent that owns each answers for it):\n"
        "invalid Bookshop/Orders.sysml:1: message"
    )


def test_render_owned_with_no_set_aside_problem() -> None:
    assert render_owned([_problem("model")], []) == "In your files:\ninvalid model: message"


def test_render_owned_with_no_problem_at_all() -> None:
    assert render_owned([], []) == "In your files:\n0 problems"


def test_no_code_says_a_form_is_unsupported() -> None:
    # rulings R30, R32: a form the specification does not follow is a reason for a finding
    from typing import get_args

    from mage_modeling.problems import ProblemCode

    assert "spec-form-unsupported" not in get_args(ProblemCode)


def test_no_code_is_declared_that_nothing_produces() -> None:
    # `wrote-outside` was declared and never produced: the agent port's write fence refuses such
    # a write at the tool call, so the exact checks never report it
    from typing import get_args

    from mage_modeling.problems import ProblemCode

    assert "wrote-outside" not in get_args(ProblemCode)


# The text an agent is shown is grouped by code and capped (S1): a turn's run of the checks is
# re-sent on every one of its replies, and one run of them held 575 lines of one code


def _changed(element: str) -> Problem:
    return Problem(
        "published-changed",
        element,
        f"The other {element} that an earlier pass published is gone. Put it back as it was.",
    )


def test_a_code_with_one_problem_is_one_line_as_before() -> None:
    assert render([_changed("Gateway::Code::a")]) == (
        "published-changed Gateway::Code::a: The other Gateway::Code::a that an earlier pass "
        "published is gone. Put it back as it was."
    )


def test_problems_of_one_code_whose_message_differs_only_by_element_give_it_once() -> None:
    text = render([_changed(f"Gateway::Code::c{n}") for n in range(3)])

    assert text == (
        "published-changed (3 problems, one message for all, <element> standing for each): "
        "The other <element> that an earlier pass published is gone. Put it back as it was.\n"
        "  Gateway::Code::c0\n"
        "  Gateway::Code::c1\n"
        "  Gateway::Code::c2"
    )


def test_a_code_whose_problems_fit_is_shown_whole() -> None:
    """`mtk-dq6.55`: within the limit, every problem is shown; a repair works from all of them."""
    text = render([_changed(f"Gateway::Code::c{n:02}") for n in range(27)])

    named = [line for line in text.splitlines() if line.startswith("  Gateway::")]
    assert text.startswith("published-changed (27 problems, one message for all")
    assert len(named) == 27
    assert "more" not in text


def test_problems_of_one_code_whose_messages_differ_are_each_named_with_their_message() -> None:
    problems = [
        Problem("doc-missing", "A::B", "Add a doc to B."),
        Problem("doc-missing", "A::C", "Say what C holds."),
    ]

    assert render(problems) == (
        "doc-missing (2 problems):\n  A::B: Add a doc to B.\n  A::C: Say what C holds."
    )


def test_the_codes_keep_their_order_and_a_lone_problem_its_line() -> None:
    problems = [
        Problem("doc-missing", "A::B", "Add a doc."),
        *(_changed(f"G::c{n}") for n in range(2)),
        Problem("id-removed", "id-2", "Put it back."),
    ]

    lines = render(problems).splitlines()

    assert lines[0] == "doc-missing A::B: Add a doc."
    assert lines[1].startswith("published-changed (2 problems")
    assert lines[-1] == "id-removed id-2: Put it back."


def test_the_whole_text_is_capped_and_its_last_line_counts_every_problem() -> None:
    long = "x" * 400
    problems = [
        Problem(code, f"X::e{n:03}", f"{n} {long}")
        for code in ("doc-missing", "invalid", "not-covered")
        for n in range(5)
    ]
    problems += [_changed(f"G::c{n:03}") for n in range(40)]
    problems += [Problem("view-empty", f"V::v{n}", f"{n} {long}") for n in range(30)]

    text = render(problems)

    last = text.splitlines()[-1]
    assert len(text) <= MAX_RENDERED
    assert last.startswith("85 problems in all")
    # `mtk-dq6.55`: no code is hidden; each starts its block, with its count and what is not shown
    for code, count in (("doc-missing", 5), ("published-changed", 40), ("view-empty", 30)):
        assert any(line.startswith(f"{code} ({count} problems") for line in text.splitlines())
    assert "view-empty: " in last  # how many of it are not shown


def test_every_code_of_a_capped_text_still_starts_a_line_or_is_named_at_its_end() -> None:
    problems = [
        Problem(code, f"X::e{n:03}", f"{code} {n} " + "y" * 300)
        for code in ("doc-missing", "id-removed", "invalid", "not-covered", "view-empty")
        for n in range(20)
    ]

    text = render(problems)

    assert len(text) <= MAX_RENDERED
    for code in ("doc-missing", "id-removed", "invalid", "not-covered", "view-empty"):
        block = [line for line in text.splitlines() if line.startswith(f"{code} (20 problems")]
        assert block, code  # every code starts its block, never only named at the end
        shown = [line for line in text.splitlines() if line.startswith("  X::") and code in line]
        assert shown, code  # with at least one whole problem
        assert all(line.endswith("y" * 300) for line in shown), code  # never cut mid-problem


def test_the_last_line_of_a_capped_text_says_how_many_of_each_code_are_not_shown() -> None:
    problems = [
        Problem(code, f"X::e{n:03}", f"{code} {n} " + "y" * 300)
        for code in ("doc-missing", "view-empty")
        for n in range(20)
    ]

    last = render(problems).splitlines()[-1]

    assert last.startswith("40 problems in all; not shown: doc-missing: ")
    assert ", view-empty: " in last


def test_a_perform_by_a_part_with_pieces_is_no_code_of_its_own():
    # rulings R40: a part with pieces may perform what arrives at it
    from typing import get_args

    from mage_modeling.problems import ProblemCode

    assert "perform-by-part-with-pieces" not in get_args(ProblemCode)


def test_the_codes_a_text_names_are_those_that_start_its_blocks() -> None:
    """`mtk-dq6.55`: what a runner reads of the checks' text, by the rule `render` keeps."""
    text = render(
        [
            Problem("doc-missing", "A::A", "A has no doc."),
            Problem("spec-tie-missing", "F.tla", "x has no tie: see doc-missing."),
            Problem("spec-tie-missing", "G.tla", "y has no tie."),
        ]
    )

    assert codes_of(text) == frozenset({"doc-missing", "spec-tie-missing"})
    assert codes_of("0 problems") == frozenset()
    assert codes_of("MAGE holds back 2 obligations (spec-tie-missing): it shows them then.") == (
        frozenset()
    )


def test_render_emits_pointer_once_per_matched_code_without_mutating_problem_or_codes() -> None:
    pointers: tuple[tuple[ProblemCode, str], ...] = (
        ("spec-premise-unreached", "mage-spec-generation/references/properties.md"),
    )
    single = [Problem("spec-premise-unreached", "A::P", "premise P is never true.")]
    rendered_single = render(single, pointers=pointers)
    assert rendered_single == (
        "spec-premise-unreached A::P: premise P is never true.\n"
        "  Reference: mage-spec-generation/references/properties.md"
    )
    assert single[0].message == "premise P is never true."
    assert codes_of(rendered_single) == frozenset({"spec-premise-unreached"})

    multi = [
        Problem("spec-premise-unreached", "A::P", "premise P is never true."),
        Problem("spec-premise-unreached", "A::Q", "premise Q is never true."),
        Problem("doc-missing", "A::A", "A has no doc."),
    ]
    rendered_multi = render(multi, pointers=pointers)
    assert rendered_multi.count("Reference: mage-spec-generation/references/properties.md") == 1
    assert codes_of(rendered_multi) == frozenset({"spec-premise-unreached", "doc-missing"})

    unmatched = render([Problem("doc-missing", "A::A", "A has no doc.")], pointers=pointers)
    assert "Reference:" not in unmatched


def test_render_with_pointers_respects_max_rendered_under_truncation() -> None:
    pointers: tuple[tuple[ProblemCode, str], ...] = (
        ("doc-missing", "mage-sysml-v2/references/syntax.md"),
        ("view-empty", "mage-sysml-v2/references/cases-and-requirements.md"),
    )
    problems = [
        Problem(code, f"X::e{n:03}", f"{code} {n} " + "y" * 300)
        for code in ("doc-missing", "view-empty")
        for n in range(20)
    ]

    text = render(problems, pointers=pointers)

    assert len(text) <= MAX_RENDERED
    assert text.count("  Reference: mage-sysml-v2/references/syntax.md") == 1
    assert text.count("  Reference: mage-sysml-v2/references/cases-and-requirements.md") == 1
    assert codes_of(text) == frozenset({"doc-missing", "view-empty"})
