"""The gate's verdict: which problems of a turn's checkout send the turn back, routed by the files
they lie in (`problems.places`) against the turn's writable patterns."""

import pytest
from mage_core.sysml import SysmlDocument
from mage_modeling.gate import DUTIES, refused, result_problems, split, verdict
from mage_modeling.problems import Problem, ProblemCode, render
from mage_modeling.recipe import PartRef
from mage_modeling.stages import STAGES

PAYMENTS = "Bookshop/Payments"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"
CHECKOUT_FILE = "Bookshop/Payments/Checkout.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
BOOKSHOP_FILE = "Bookshop.sysml"

PACKAGES = {
    "Bookshop": BOOKSHOP_FILE,
    "Billing": BILLING_FILE,
    "Payments": PAYMENTS_FILE,
    "Gateway": GATEWAY_FILE,
    "Checkout": CHECKOUT_FILE,
}

OWN = ("/" + PAYMENTS_FILE,)
"""The writable patterns of Payments' connecting turn: its own file alone."""

INTRO = (
    "Your work ended, and MAGE's exact checks found these problems in your own files. Fix each of "
    "them, then call `submit` again."
)


def a_problem(where: str, code: ProblemCode = "doc-missing", also: str | None = None) -> Problem:
    return Problem(code, where, f"something is wrong at {where}", also)


def an_error(file: str, line: int = 4) -> Problem:
    return Problem("invalid", f"{file}:{line}", "unresolved reference: Billing::InvoicePort")


def a_repeat(file: str, first: str) -> Problem:
    """`Gateway` declared in `first`, and again in `file`, where OpenSysML reports it."""
    return Problem(
        "invalid",
        f"{file}:1",
        f"Gateway is declared more than once in its namespace (first at {first}:1): give them "
        "different names, or declare it once.",
        also=first,
    )


def decide(
    problems: list[Problem],
    *,
    part_path: str = PAYMENTS,
    writable: tuple[str, ...] = OWN,
    again: frozenset[str] | None = frozenset(),
    packages: dict[str, str] = PACKAGES,
) -> tuple[str, str]:
    return verdict(problems, packages=packages, part_path=part_path, writable=writable, again=again)


# What is the turn's: a problem in one of its own files, whatever its code

AGAINS: list[frozenset[str] | None] = [frozenset(), frozenset({"Gateway"}), None]


@pytest.mark.parametrize(
    "problem",
    [
        an_error(PAYMENTS_FILE),
        a_problem(PAYMENTS_FILE, "file-misplaced"),
        a_problem("Payments::Payments", "relation-untied"),
    ],
    ids=["at path:line", "at a model file", "at a qualified name"],
)
@pytest.mark.parametrize("again", AGAINS)
def test_a_problem_in_an_own_file_sends_the_turn_back(
    problem: Problem, again: frozenset[str] | None
) -> None:
    decision, text = decide([problem], again=again)

    assert decision == "back"
    assert text.startswith(INTRO)
    assert f"{problem.code} {problem.where}: {problem.message}" in text


@pytest.mark.parametrize(
    "problem",
    [
        an_error(BILLING_FILE),
        a_problem(BILLING_FILE, "file-misplaced"),
        a_problem("Billing::Billing", "relation-untied"),
    ],
    ids=["at path:line", "at a model file", "at a qualified name"],
)
def test_a_problem_in_another_parts_file_is_set_aside(problem: Problem) -> None:
    assert decide([problem]) == ("merge", "")


def test_a_problem_in_a_pieces_file_sends_the_turn_back_asking_for_that_piece() -> None:
    decision, text = decide([an_error(GATEWAY_FILE)])

    assert decision == "back"
    assert "your piece Gateway" in text
    assert "`again`" in text
    assert f"invalid {GATEWAY_FILE}:4: " in text
    assert INTRO not in text  # nothing in its own files


def test_a_problem_in_a_pieces_file_merges_when_again_names_the_piece() -> None:
    assert decide([an_error(GATEWAY_FILE)], again=frozenset({"Gateway"})) == ("merge", "")


def test_a_problem_in_a_pieces_file_merges_when_the_result_has_no_again() -> None:
    assert decide([an_error(GATEWAY_FILE)], again=None) == ("merge", "")


def test_a_problem_at_a_pieces_qualified_name_is_routed_to_that_piece() -> None:
    decision, text = decide([a_problem("Gateway::Gateway", "doc-missing")])

    assert decision == "back"
    assert "your piece Gateway" in text
    assert decide([a_problem("Gateway::Gateway")], again=frozenset({"Gateway"})) == ("merge", "")


def test_a_repeat_across_the_own_file_and_a_pieces_is_set_aside_once_the_piece_is_named() -> None:
    repeat = [a_repeat(GATEWAY_FILE, first=PAYMENTS_FILE)]

    decision, text = decide(repeat)

    assert decision == "back"
    assert f"`{PAYMENTS_FILE}`" in text
    assert "remove the repeat from your own file" in text
    assert "piece Gateway" in text
    assert f"invalid {GATEWAY_FILE}:1: Gateway is declared more than once" in text
    assert decide(repeat, again=frozenset({"Gateway"})) == ("merge", "")
    assert decide(repeat, again=None) == ("merge", "")


@pytest.mark.parametrize(
    "problem",
    [
        a_problem("services/payments/gateway/client.py", "not-covered"),
        a_problem("Mage::Realization", "library-not-allowed"),
        a_problem("Shipping::Courier", "doc-missing"),
        a_problem("a1b2c3", "id-removed"),
        a_problem("model", "piece-not-smaller"),
    ],
    ids=["a code file", "a library name", "an unknown package", "an id", "model"],
)
def test_a_problem_with_no_model_file_sends_the_turn_back(problem: Problem) -> None:
    decision, text = decide([problem], again=None)

    assert decision == "back"
    assert f"{problem.code} {problem.where}: " in text


def test_way_in_uncovered_at_another_parts_action_sends_the_root_back() -> None:
    way = a_problem("Billing::IssueInvoice", "way-in-uncovered")
    root = STAGES["requirements"].after
    assert root is not None
    writable = root.writable(PartRef("Bookshop", BOOKSHOP_FILE, is_root=True))

    decision, text = decide([way], part_path="Bookshop", writable=writable, again=None)

    assert "way-in-uncovered" in DUTIES
    assert decision == "back"
    assert "way-in-uncovered Billing::IssueInvoice: " in text


def test_no_problem_merges() -> None:
    assert decide([]) == ("merge", "")
    assert decide([], again=None) == ("merge", "")


def test_the_message_lists_only_the_turns_problems() -> None:
    mine = a_problem(PAYMENTS_FILE, "file-misplaced")
    theirs = an_error(BILLING_FILE)

    _, text = decide([mine, theirs])

    assert f"file-misplaced {PAYMENTS_FILE}: " in text
    assert BILLING_FILE not in text


@pytest.mark.parametrize(
    "again", [frozenset[str](), frozenset({"Gateway"}), None], ids=["none", "Gateway", "no again"]
)
def test_a_round_does_not_ask_the_turn_to_name_again_the_pieces_it_named(
    again: frozenset[str] | None,
) -> None:
    # the runner carries what a round named in `again` into every later round of the turn
    _, message = decide([an_error(PAYMENTS_FILE)], again=again)

    assert message.endswith(render([an_error(PAYMENTS_FILE)]))
    assert "replaces your last one" not in message


# The toy's real writable patterns (rulings R10): a part's own file is the agent's, a sibling's is
# set aside


def test_on_the_real_patterns_an_own_file_is_the_agents_and_a_siblings_is_set_aside() -> None:
    behavior = STAGES["behavior"].after
    assert behavior is not None
    writable = behavior.writable(PartRef("Bookshop/Billing", BILLING_FILE, is_root=False))

    own, _ = decide(
        [an_error(BILLING_FILE)], part_path="Bookshop/Billing", writable=writable, again=None
    )
    sibling = decide(
        [an_error(PAYMENTS_FILE)], part_path="Bookshop/Billing", writable=writable, again=None
    )

    assert own == "back"
    assert sibling == ("merge", "")


def test_on_the_real_specification_patterns_a_problem_in_a_pieces_fill_asks_for_that_piece() -> (
    None
):
    """At the root's specification turn a crossing between two leaves with files of their own
    first shows: it lies in a Fill under a piece, which only that piece's turn writes, and the
    result has `again` to name it."""
    specification = STAGES["specification"].after
    assert specification is not None
    assert "again" in specification.result_type.model_fields
    writable = specification.writable(PartRef("Bookshop", BOOKSHOP_FILE, is_root=True))
    crossing = Problem(
        "spec-crossing-unrelated",
        "Bookshop/Payments/CheckoutFill.tla:3",
        "Refund_askRefund sends across Payments::Payments::charging to ...",
    )

    decision, text = decide([crossing], part_path="Bookshop", writable=writable)

    assert decision == "back"
    assert "your piece Payments" in text
    assert decide(
        [crossing], part_path="Bookshop", writable=writable, again=frozenset({"Payments"})
    ) == ("merge", "")


def test_a_file_in_the_parts_own_folder_it_may_not_write_names_no_piece() -> None:
    """A part's specification files lie in its own folder (`specs.layout`), where only a piece's
    `<Piece>.sysml` and what lies under `<Piece>/` are a piece's: the part's own `Fill`, made
    unwritable, asks the turn to name no piece called `BillingFill.tla`."""
    problem = Problem("spec-step-unreached", "Bookshop/Billing/BillingFill.tla", "unreached")

    assert decide(
        [problem], part_path="Bookshop/Billing", writable=("/Bookshop/Billing.sysml",)
    ) == (
        "merge",
        "",
    )


# The counterparts of `test_ties.py`'s verdict tests: an invalid model's errors routed through the
# part, its pieces, and outside


def test_an_error_in_the_parts_own_file_goes_back_whatever_again_names() -> None:
    errors = [an_error(PAYMENTS_FILE), an_error(GATEWAY_FILE)]

    decision, text = decide(errors, again=frozenset({"Gateway"}), packages={})

    assert decision == "back"
    assert f"invalid {PAYMENTS_FILE}:4: unresolved reference" in text
    assert f"invalid {GATEWAY_FILE}:4: " not in text  # its redo is asked for


def test_an_error_in_one_pieces_file_with_another_piece_in_again_goes_back_naming_the_first() -> (
    None
):
    decision, text = decide(
        [an_error(BILLING_FILE)],
        part_path="Bookshop",
        writable=("/Bookshop.sysml",),
        again=frozenset({"Payments"}),
        packages={},
    )

    assert decision == "back"
    assert "your piece Billing" in text
    assert "Payments" not in text


def test_an_error_below_a_piece_belongs_to_that_direct_child() -> None:
    errors = [an_error(GATEWAY_FILE)]  # seen from Bookshop, Gateway's file is inside Payments
    own = ("/Bookshop.sysml",)

    merged = decide(errors, part_path="Bookshop", writable=own, again=frozenset({"Payments"}))
    decision, text = decide(
        errors, part_path="Bookshop", writable=own, again=frozenset({"Gateway"})
    )

    assert merged == ("merge", "")
    assert decision == "back"
    assert "your piece Payments" in text


def test_errors_in_several_pieces_files_name_each_piece_and_one_of_them_in_again_is_enough() -> (
    None
):
    errors = [an_error(BILLING_FILE), an_error(GATEWAY_FILE)]
    own = ("/Bookshop.sysml",)

    decision, text = decide(errors, part_path="Bookshop", writable=own)

    assert decision == "back"
    assert "your pieces Billing and Payments" in text
    assert decide(errors, part_path="Bookshop", writable=own, again=frozenset({"Billing"})) == (
        "merge",
        "",
    )


def test_errors_only_outside_the_part_are_set_aside_for_the_final_checks_to_hold() -> None:
    errors = [
        an_error(BILLING_FILE),
        an_error(BOOKSHOP_FILE),
        an_error("Bookshop/PaymentsArchive.sysml"),  # beside the part's folder, not in it
    ]

    assert decide(errors) == ("merge", "")


def test_a_repeat_in_the_parts_own_file_first_declared_outside_the_part_is_set_aside() -> None:
    # Gateway's turn cannot write Billing's file, nor ask for it
    repeat = a_repeat(GATEWAY_FILE, first=BILLING_FILE)

    decided = decide(
        [repeat], part_path="Bookshop/Payments/Gateway", writable=("/" + GATEWAY_FILE,)
    )

    assert decided == ("merge", "")


def test_a_repeat_in_a_pieces_file_first_declared_outside_the_part_is_set_aside() -> None:
    assert decide([a_repeat(GATEWAY_FILE, first=BILLING_FILE)]) == ("merge", "")


def test_a_repeat_in_two_pieces_files_is_set_aside_when_again_names_either_piece() -> None:
    repeat = [a_repeat(GATEWAY_FILE, first=BILLING_FILE)]  # from Bookshop: Payments' and Billing's
    own = ("/Bookshop.sysml",)

    def decided(again: set[str]) -> tuple[str, str]:
        return decide(repeat, part_path="Bookshop", writable=own, again=frozenset(again))

    decision, text = decided({"Checks"})

    assert decided({"Payments"}) == ("merge", "")
    assert decided({"Billing"}) == ("merge", "")
    assert decision == "back"
    assert "your pieces Billing and Payments" in text
    assert f"(first at {BILLING_FILE}:1)" in text


def test_a_problem_with_a_place_outside_the_part_is_left_out_of_a_round() -> None:
    errors = [an_error(PAYMENTS_FILE), a_repeat(GATEWAY_FILE, first=BILLING_FILE)]

    decision, text = decide(errors, packages={})

    assert decision == "back"  # for the error in its own file
    assert f"invalid {PAYMENTS_FILE}:4: " in text
    assert "declared more than once" not in text


BILLING_TEXT = SysmlDocument(
    BILLING_FILE,
    "package Billing {\n"
    "    part def Billing {\n"
    "        doc /* Bills each order. */\n"
    "        port invoices : InvoicePort;\n"
    "    }\n"
    "}\n",
)


def summarised(summary: str) -> tuple[str, ...]:
    return result_problems({"summary": summary}, [BILLING_TEXT])


def test_a_summary_pasting_two_lines_of_a_model_file_is_sent_back() -> None:
    (sentence,) = summarised(
        "Wrote part def Billing {\n    doc /* Bills each order. */\n"
        "    port invoices : InvoicePort;"
    )

    assert sentence == (
        f"Your summary holds lines of {BILLING_FILE}: say in a few sentences what you did; the "
        "review opens the file."
    )


def test_a_summary_pasting_the_lines_with_other_spacing_is_sent_back() -> None:
    assert summarised("doc /* Bills each order. */ port invoices : InvoicePort;") == ()  # one line
    assert summarised("  doc /* Bills each order. */  \n\n  port invoices : InvoicePort;  ")


def test_a_summary_quoting_one_line_passes() -> None:
    assert summarised("Gave it `port invoices : InvoicePort;` and a doc.") == ()


def test_a_summary_pasting_only_braces_passes() -> None:
    assert summarised("}\n}\n}") == ()


def test_a_summary_with_component_as_a_word_is_sent_back() -> None:
    assert summarised("Cut the Component out.") == ("Your summary says component: say part.",)


def test_a_summary_with_a_longer_word_holding_component_passes() -> None:
    assert summarised("Used componentry and subcomponents.") == ()


def test_a_result_with_no_summary_is_not_judged() -> None:
    assert result_problems({"skipped": True}, [BILLING_TEXT]) == ()
    assert result_problems(None, [BILLING_TEXT]) == ()


def test_refusals_are_one_bullet_each_under_one_heading() -> None:
    assert refused(["Take it out.", "Name a type."]) == (
        "MAGE found these in your work: fix each, then call `submit` again.\n\n"
        "- Take it out.\n- Name a type."
    )


def test_no_refusal_says_nothing() -> None:
    assert refused([]) == ""


# The split the grader is handed is the gate's own: what sends the turn back is the agent's


def divided(
    problems: list[Problem],
    *,
    part_path: str = PAYMENTS,
    writable: tuple[str, ...] = OWN,
) -> tuple[list[Problem], list[Problem]]:
    found = split(problems, packages=PACKAGES, part_path=part_path, writable=writable)
    return list(found.mine), list(found.set_aside)


def test_the_split_gives_the_agent_a_problem_in_its_own_file_and_sets_aside_the_others() -> None:
    mine, theirs = an_error(PAYMENTS_FILE), an_error(BILLING_FILE)
    in_a_piece = an_error(GATEWAY_FILE)

    assert divided([mine, theirs, in_a_piece]) == ([mine], [theirs, in_a_piece])


def test_the_split_keeps_the_order_of_the_problems_in_each_list() -> None:
    first, second = an_error(BILLING_FILE, 1), an_error(BILLING_FILE, 2)
    one, two = an_error(PAYMENTS_FILE, 1), an_error(PAYMENTS_FILE, 2)

    assert divided([first, one, second, two]) == ([one, two], [first, second])


def test_the_split_sets_aside_a_repeat_across_an_own_and_a_pieces_file() -> None:
    repeat = a_repeat(GATEWAY_FILE, first=PAYMENTS_FILE)

    assert divided([repeat]) == ([], [repeat])


def test_the_split_gives_the_agent_a_problem_that_lies_in_no_model_file() -> None:
    no_place = [a_problem("services/payments/gateway/client.py", "not-covered")]

    assert divided(no_place) == (no_place, [])


def test_the_split_gives_the_root_a_duty_problem_wherever_it_lies() -> None:
    way = a_problem("Billing::IssueInvoice", "way-in-uncovered")
    root = STAGES["requirements"].after
    assert root is not None
    writable = root.writable(PartRef("Bookshop", BOOKSHOP_FILE, is_root=True))

    # the gate sends the turn back for it, so the grader is told it is the agent's
    assert divided([way], part_path="Bookshop", writable=writable) == ([way], [])


def test_the_split_and_the_verdict_agree_on_what_sends_the_turn_back() -> None:
    problems = [
        an_error(PAYMENTS_FILE),
        an_error(BILLING_FILE),
        an_error(GATEWAY_FILE),
        a_problem("Billing::IssueInvoice", "way-in-uncovered"),
        a_problem("model", "piece-not-smaller"),
    ]

    mine, _ = divided(problems)
    _, text = decide(problems, again=frozenset({"Gateway"}))

    assert mine == [problems[0], problems[3], problems[4]]
    assert text == f"{INTRO}\n\n{render(mine)}"


def test_the_split_sets_aside_a_problem_in_a_specification_file_the_turn_may_not_write() -> None:
    mine = a_problem("Bookshop/Payments/CheckoutFill.tla:4", "spec-tie-missing")
    theirs = a_problem("Bookshop/Payments/Checkout.tla:9", "spec-tie-missing")

    assert divided([mine, theirs], writable=("/Bookshop/Payments/CheckoutFill.tla",)) == (
        [mine],
        [theirs],
    )


def test_the_split_gives_the_agent_a_repeat_whose_files_it_may_both_write() -> None:
    repeat = a_repeat(GATEWAY_FILE, first=PAYMENTS_FILE)

    assert divided(
        [repeat], writable=("/Bookshop/Payments.sysml", "/Bookshop/Payments/*.sysml")
    ) == (
        [repeat],
        [],
    )


def test_verdict_forwards_pointers_only_to_rendered_problems() -> None:
    pointers: tuple[tuple[ProblemCode, str], ...] = (
        ("doc-missing", "mage-sysml-v2/references/syntax.md"),
    )
    mine = a_problem(PAYMENTS_FILE, "doc-missing")
    decision, text = verdict(
        [mine],
        packages=PACKAGES,
        part_path=PAYMENTS,
        writable=OWN,
        again=None,
        pointers=pointers,
    )
    assert decision == "back"
    assert text == f"{INTRO}\n\n{render([mine], pointers=pointers)}"
    assert "  Reference: mage-sysml-v2/references/syntax.md" in text
