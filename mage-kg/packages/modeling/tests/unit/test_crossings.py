"""The rules of a crossing: what answers it, and the problems of one no answer holds."""

from collections.abc import Mapping
from dataclasses import replace

from mage_core.runfiles import Crossing, RelationExample
from mage_core.sysml import (
    CrossingAnswer,
    ElementKind,
    ModelElement,
    ModelFacts,
    PortTyping,
)
from mage_modeling.crossings import PartCrossings, answer, crossing_problems, render_crossings
from mage_modeling.evidence import NO_PART, READ_FIRST, render_boundary

# A model like the toy's: Billing and Payments are parts of their own under the Bookshop;
# Payments has Gateway in a file of its own and Checkout in place.
_ELEMENTS: tuple[tuple[str, ElementKind, str], ...] = (
    ("Bookshop", "package", "Bookshop.sysml"),
    ("Bookshop::Bookshop", "part def", "Bookshop.sysml"),
    ("Billing", "package", "Bookshop/Billing.sysml"),
    ("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
    ("Billing::InvoicePort", "port def", "Bookshop/Billing.sysml"),
    ("Billing::Invoice", "item def", "Bookshop/Billing.sysml"),
    ("Billing::Billing::invoices", "port", "Bookshop/Billing.sysml"),
    ("Payments", "package", "Bookshop/Payments.sysml"),
    ("Payments::Payments", "part def", "Bookshop/Payments.sysml"),
    ("Payments::Checkout", "part def", "Bookshop/Payments.sysml"),
    ("Payments::PaymentRequestsPort", "port def", "Bookshop/Payments.sysml"),
    ("Payments::Payments::invoices", "port", "Bookshop/Payments.sysml"),
    ("Payments::Payments::requests", "port", "Bookshop/Payments.sysml"),
    ("Payments::Checkout::gateway", "port", "Bookshop/Payments.sysml"),
    ("Gateway", "package", "Bookshop/Payments/Gateway.sysml"),
    ("Gateway::Gateway", "part def", "Bookshop/Payments/Gateway.sysml"),
    ("Gateway::ChargePort", "port def", "Bookshop/Payments/Gateway.sysml"),
    ("Gateway::Gateway::charges", "port", "Bookshop/Payments/Gateway.sysml"),
)

PAYMENTS = "Payments::Payments"
BILLING = "Billing::Billing"
GATEWAY_FILES = frozenset({"services/payments/gateway/client.py"})


def facts(
    *,
    references: tuple[tuple[str, str], ...] = (),
    ports: tuple[PortTyping, ...] = (),
    answers: tuple[CrossingAnswer, ...] = (),
) -> ModelFacts:
    elements = tuple(
        ModelElement(name, kind, document, "Documented.", None, (), ())
        for name, kind, document in _ELEMENTS
    )
    return ModelFacts(
        elements,
        frozenset(),
        references=references,
        ports=ports,
        crossing_answers=answers,
    )


def a_crossing(
    other: str,
    *,
    outward: bool,
    counts: tuple[tuple[str, int], ...] = (("calls", 2),),
    inside_files: tuple[str, ...] = ("services/payments/api.py",),
) -> Crossing:
    inside, outside = inside_files[0], "services/billing.py"
    source, target = (inside, outside) if outward else (outside, inside)
    example = RelationExample(source, "charge()", counts[0][0], target, "issue()")
    return Crossing(other, outward, counts, (example,), inside_files)


def a_part(
    *crossings: Crossing,
    part: str = PAYMENTS,
    own_agent: Mapping[str, frozenset[str]] | None = None,
) -> PartCrossings:
    path = "Bookshop/" + part.split("::")[0]
    return PartCrossings(part, path, crossings, own_agent or {"Gateway::Gateway": GATEWAY_FILES})


def a_statement(
    other: str,
    direction: str,
    *,
    port: str = "",
    definition: str = "",
    reason: str = "",
    owner: str = PAYMENTS,
) -> CrossingAnswer:
    return CrossingAnswer(owner, other, direction, port, definition, reason)


def codes(given: ModelFacts, part: PartCrossings) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in crossing_problems(given, [part])]


USES_BILLING = a_crossing(BILLING, outward=True)
USED_BY_BILLING = a_crossing(BILLING, outward=False)
INVOICES_TYPED = ("Payments::Payments::invoices", "Billing::InvoicePort")


# "out": the part uses the other.


def test_an_out_crossing_is_answered_by_a_conjugated_ports_reference():
    given = facts(
        references=(INVOICES_TYPED,),
        ports=(PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", True),),
    )
    part = a_part(USES_BILLING)

    assert answer(given, part, USES_BILLING) == (
        "reference",
        "the reference Payments::Payments::invoices -> Billing::InvoicePort",
    )
    assert codes(given, part) == []


def test_an_out_crossing_with_no_reference_is_unanswered_and_names_both_statements_to_write():
    part = a_part(USES_BILLING)

    (problem,) = crossing_problems(facts(), [part])

    assert (problem.code, problem.where) == ("crossing-unanswered", PAYMENTS)
    assert problem.witness_key == ("crossing", PAYMENTS, BILLING, "out")
    assert "uses Billing::Billing by 2 relations (2 calls)" in problem.message
    assert "services/payments/api.py charge() calls services/billing.py issue()" in problem.message
    assert (
        '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; through = "...";'
        ' definition = "..."; }' in problem.message
    )
    assert (
        '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; reason = "..."; }'
        in problem.message
    )


def test_a_reference_from_the_other_to_the_part_does_not_answer_an_out_crossing():
    given = facts(references=(("Billing::Billing::invoices", "Payments::PaymentRequestsPort"),))
    part = a_part(USES_BILLING)

    assert answer(given, part, USES_BILLING) is None
    assert codes(given, part) == [("crossing-unanswered", PAYMENTS)]


def test_an_out_statement_through_a_port_the_part_has_answers_it_with_any_type():
    given = facts(
        references=(("Payments::Payments::requests", "Payments::PaymentRequestsPort"),),
        answers=(a_statement(BILLING, "out", port="requests"),),
    )

    assert answer(given, a_part(USES_BILLING), USES_BILLING) == (
        "port",
        "the port requests (Payments::PaymentRequestsPort)",
    )


# "in": the other uses the part.


def test_an_in_crossing_is_answered_by_a_port_typed_by_the_parts_own_port_definition():
    given = facts(
        references=(("Payments::Payments::requests", "Payments::PaymentRequestsPort"),),
        answers=(a_statement(BILLING, "in", port="requests"),),
    )
    part = a_part(USED_BY_BILLING)

    assert answer(given, part, USED_BY_BILLING) == (
        "port",
        "the port requests (Payments::PaymentRequestsPort)",
    )
    assert codes(given, part) == []


def test_an_in_port_typed_by_the_other_parts_definition_does_not_answer_it():
    given = facts(
        references=(INVOICES_TYPED,),
        answers=(a_statement(BILLING, "in", port="invoices"),),
    )
    part = a_part(USED_BY_BILLING)

    (problem,) = crossing_problems(given, [part])

    assert answer(given, part, USED_BY_BILLING) is None
    assert (problem.code, problem.where) == ("crossing-unanswered", PAYMENTS)
    assert problem.witness_key == ("crossing", PAYMENTS, BILLING, "in")
    assert "an offered port is typed by a port definition of your part's own" in problem.message
    assert "Billing::InvoicePort" in problem.message


def test_the_ports_typing_is_read_before_the_references():
    typed_by_the_other = PortTyping("Payments::Payments::requests", "Billing::InvoicePort", False)
    given = facts(
        references=(("Payments::Payments::requests", "Payments::PaymentRequestsPort"),),
        ports=(typed_by_the_other,),
        answers=(a_statement(BILLING, "in", port="requests"),),
    )
    part = a_part(USED_BY_BILLING)

    assert answer(given, part, USED_BY_BILLING) is None
    assert answer(replace(given, ports=()), part, USED_BY_BILLING) is not None


def test_an_in_statement_naming_a_port_the_part_does_not_have_does_not_answer_it():
    given = facts(answers=(a_statement(BILLING, "in", port="nowhere"),))
    part = a_part(USED_BY_BILLING)

    (problem,) = crossing_problems(given, [part])

    assert answer(given, part, USED_BY_BILLING) is None
    assert problem.code == "crossing-unanswered"
    assert "Payments::Payments has no port nowhere" in problem.message


def test_an_in_crossing_is_answered_by_a_reference_from_the_other_sides_declaration():
    given = facts(references=(("Billing::Billing::invoices", "Payments::PaymentRequestsPort"),))
    part = a_part(USED_BY_BILLING)

    assert answer(given, part, USED_BY_BILLING) == (
        "reference",
        "the reference Billing::Billing::invoices -> Payments::PaymentRequestsPort",
    )
    assert codes(given, part) == []


# A port still to be written: the statement names its definition (code writes the usage).


def test_a_missing_port_with_the_parts_own_definition_answers_an_in_crossing_to_be_written():
    given = facts(
        answers=(
            a_statement(BILLING, "in", port="orders", definition="Payments::PaymentRequestsPort"),
        )
    )
    part = a_part(USED_BY_BILLING)

    assert answer(given, part, USED_BY_BILLING) == (
        "port",
        "the port orders (Payments::PaymentRequestsPort), to be written by MAGE",
    )
    assert codes(given, part) == []


def test_a_missing_port_with_the_other_sides_definition_does_not_answer_an_in_crossing():
    given = facts(
        answers=(a_statement(BILLING, "in", port="orders", definition="Billing::InvoicePort"),)
    )
    part = a_part(USED_BY_BILLING)

    (problem,) = crossing_problems(given, [part])

    assert answer(given, part, USED_BY_BILLING) is None
    assert problem.code == "crossing-unanswered"
    assert "Billing::InvoicePort is no port definition of Payments::Payments" in problem.message


def test_a_missing_port_with_the_other_sides_definition_answers_an_out_crossing_to_be_written():
    given = facts(
        answers=(a_statement(BILLING, "out", port="billing", definition="Billing::InvoicePort"),)
    )
    part = a_part(USES_BILLING)

    assert answer(given, part, USES_BILLING) == (
        "port",
        "the port billing (Billing::InvoicePort), to be written by MAGE",
    )
    assert codes(given, part) == []


def test_a_missing_port_with_the_parts_own_definition_does_not_answer_an_out_crossing():
    given = facts(
        answers=(
            a_statement(BILLING, "out", port="billing", definition="Payments::PaymentRequestsPort"),
        )
    )
    part = a_part(USES_BILLING)

    (problem,) = crossing_problems(given, [part])

    assert answer(given, part, USES_BILLING) is None
    assert "Payments::PaymentRequestsPort is no port definition of Billing::Billing" in (
        problem.message
    )


def test_a_definition_that_names_no_port_definition_does_not_answer_it():
    given = facts(
        answers=(a_statement(BILLING, "out", port="billing", definition="Billing::Invoice"),)
    )
    part = a_part(USES_BILLING)

    (problem,) = crossing_problems(given, [part])

    assert answer(given, part, USES_BILLING) is None
    assert problem.code == "crossing-unanswered"
    assert "Billing::Invoice names no port definition" in problem.message


# A reason, and statements that answer nothing.


def test_a_stated_reason_answers_a_crossing():
    given = facts(answers=(a_statement(BILLING, "out", reason="Only a log line is shared."),))
    part = a_part(USES_BILLING)

    assert answer(given, part, USES_BILLING) == ("reason", "Only a log line is shared.")
    assert codes(given, part) == []


def test_an_empty_statement_does_not_answer_a_crossing():
    given = facts(answers=(a_statement(BILLING, "out", reason="  "),))
    part = a_part(USES_BILLING)

    (problem,) = crossing_problems(given, [part])

    assert answer(given, part, USES_BILLING) is None
    assert "states neither a port nor a reason" in problem.message


def test_a_statement_owned_by_another_element_does_not_answer_a_crossing():
    given = facts(answers=(a_statement(BILLING, "out", reason="r", owner="Payments::Checkout"),))
    part = a_part(USES_BILLING)

    assert answer(given, part, USES_BILLING) is None
    assert codes(given, part) == [("crossing-unanswered", PAYMENTS)]


def test_a_statements_values_are_read_stripped():
    given = facts(answers=(a_statement(f" {BILLING} ", " out ", reason=" r "),))

    assert answer(given, a_part(USES_BILLING), USES_BILLING) == ("reason", "r")


# What MAGE answers by itself.


def test_an_in_crossing_of_inherits_alone_is_inherited():
    inherited = a_crossing(BILLING, outward=False, counts=(("inherits", 3),))
    part = a_part(inherited)

    assert answer(facts(), part, inherited) == (
        "inherited",
        "every relation is an inherits: Billing::Billing builds on your part's code",
    )
    assert codes(facts(), part) == []


def test_an_in_crossing_of_inherits_and_calls_is_not_inherited():
    mixed = a_crossing(BILLING, outward=False, counts=(("calls", 1), ("inherits", 3)))
    part = a_part(mixed)

    assert answer(facts(), part, mixed) is None
    assert codes(facts(), part) == [("crossing-unanswered", PAYMENTS)]


def test_an_out_crossing_of_inherits_inside_one_own_agent_piece_is_deferred():
    deferred = a_crossing(
        BILLING, outward=True, counts=(("inherits", 2),), inside_files=tuple(GATEWAY_FILES)
    )
    part = a_part(deferred)

    assert answer(facts(), part, deferred) == (
        "deferred",
        "deferred to the piece Gateway::Gateway, whose files hold every end inside your part",
    )
    assert codes(facts(), part) == []


def test_an_out_crossing_of_inherits_with_an_inside_file_outside_the_piece_is_not_deferred():
    spread = a_crossing(
        BILLING,
        outward=True,
        counts=(("inherits", 2),),
        inside_files=(*GATEWAY_FILES, "services/payments/api.py"),
    )
    part = a_part(spread)

    assert answer(facts(), part, spread) is None
    assert codes(facts(), part) == [("crossing-unanswered", PAYMENTS)]


def test_an_out_crossing_of_calls_inside_one_own_agent_piece_is_the_parts_to_answer():
    calls = a_crossing(BILLING, outward=True, inside_files=tuple(GATEWAY_FILES))
    part = a_part(calls)

    assert answer(facts(), part, calls) is None
    assert codes(facts(), part) == [("crossing-unanswered", PAYMENTS)]


# Code in no part: nothing belongs to it, so only a statement answers it.


def test_code_in_no_part_is_answered_only_by_a_statement_in_both_directions():
    for outward, direction in ((True, "out"), (False, "in")):
        crossing = a_crossing(NO_PART, outward=outward, counts=(("inherits", 1),))
        part = a_part(crossing)
        by_reference = facts(
            references=(
                INVOICES_TYPED,
                ("Billing::Billing::invoices", "Payments::PaymentRequestsPort"),
            )
        )
        stated = facts(answers=(a_statement(NO_PART, direction, reason="The CLI only."),))

        assert answer(by_reference, part, crossing) is None
        assert codes(by_reference, part) == [("crossing-unanswered", PAYMENTS)]
        assert answer(stated, part, crossing) == ("reason", "The CLI only.")


def test_code_in_no_part_is_named_as_the_evidence_names_it():
    crossing = a_crossing(NO_PART, outward=False)

    (problem,) = crossing_problems(facts(), [a_part(crossing)])

    assert "Code in no part uses Payments::Payments" in problem.message
    assert f'other = "{NO_PART}"; direction = "in"' in problem.message


def test_an_out_crossing_into_code_in_no_part_is_offered_no_port_to_be_written():
    crossing = a_crossing(NO_PART, outward=True)

    (problem,) = crossing_problems(facts(), [a_part(crossing)])

    assert f'@Mage::Crossing {{ other = "{NO_PART}"; direction = "out"; through = "..."; }}' in (
        problem.message
    )
    assert "definition" not in problem.message


# Which declarations are a side's.


def test_a_declaration_of_a_piece_with_a_file_under_the_parts_folder_counts_as_the_parts():
    given = facts(references=(("Gateway::Gateway::charges", "Billing::InvoicePort"),))

    assert answer(given, a_part(USES_BILLING), USES_BILLING) == (
        "reference",
        "the reference Gateway::Gateway::charges -> Billing::InvoicePort",
    )


def test_a_declaration_of_a_siblings_package_is_not_the_parts():
    uses_checkout = a_crossing("Payments::Checkout", outward=True)
    gateway = a_part(uses_checkout, part="Gateway::Gateway", own_agent={})
    by_a_sibling = facts(
        references=(("Billing::Billing::invoices", "Payments::PaymentRequestsPort"),)
    )

    assert answer(by_a_sibling, gateway, uses_checkout) is None


def test_a_piece_in_place_owns_its_definition_and_what_is_below_it_only():
    used_by_checkout = a_crossing("Payments::Checkout", outward=False)
    gateway = a_part(used_by_checkout, part="Gateway::Gateway", own_agent={})
    from_checkout = facts(references=(("Payments::Checkout::gateway", "Gateway::ChargePort"),))
    from_payments = facts(references=(("Payments::Payments::invoices", "Gateway::ChargePort"),))

    assert answer(from_checkout, gateway, used_by_checkout) == (
        "reference",
        "the reference Payments::Checkout::gateway -> Gateway::ChargePort",
    )
    assert answer(from_payments, gateway, used_by_checkout) is None


# A statement that names no crossing.


def test_a_statement_naming_a_crossing_the_graph_does_not_have_is_unneeded():
    statement = a_statement(BILLING, "out", reason="r")
    given = facts(answers=(statement,))

    (problem,) = crossing_problems(given, [a_part()])

    assert (problem.code, problem.where) == ("statement-unneeded", PAYMENTS)
    assert 'other = "Billing::Billing"; direction = "out"' in problem.message
    assert codes(given, a_part(USES_BILLING)) == []


def test_a_statement_with_the_right_other_and_the_wrong_direction_is_unneeded():
    given = facts(answers=(a_statement(BILLING, "in", reason="r"),))

    assert codes(given, a_part(USES_BILLING)) == [
        ("crossing-unanswered", PAYMENTS),
        ("statement-unneeded", PAYMENTS),
    ]


def test_another_elements_statement_is_not_the_parts_to_need():
    given = facts(answers=(a_statement(BILLING, "out", reason="r", owner="Billing::Billing"),))

    assert codes(given, a_part()) == []


def test_every_part_given_is_checked():
    billing = a_part(a_crossing("Payments::Payments", outward=False), part=BILLING, own_agent={})

    problems = crossing_problems(facts(), [a_part(USES_BILLING), billing])

    assert [(p.code, p.where) for p in problems] == [
        ("crossing-unanswered", PAYMENTS),
        ("crossing-unanswered", BILLING),
    ]


# The evidence: each crossing with its answer, or the statements that would answer it.

LEFT_OUT = "Test files are left out: every relation here is between code files that are no tests."
PORT_STATEMENT_OUT = (
    '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; through = "...";'
    ' definition = "..."; }'
)
REASON_STATEMENT_OUT = (
    '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; reason = "..."; }'
)


def head_of(text: str, start: str) -> str:
    """The line of the text that starts with `start`."""
    (line,) = [line for line in text.splitlines() if line.startswith(start)]
    return line


def test_a_crossing_answered_by_a_reference_says_which_one():
    given = facts(references=(INVOICES_TYPED,))

    text = render_crossings(given, a_part(USES_BILLING))

    assert head_of(text, "- Your part uses").endswith(
        "; answered by the reference Payments::Payments::invoices -> Billing::InvoicePort"
    )


def test_a_crossing_answered_by_a_port_says_the_port_and_its_definition():
    given = facts(
        references=(("Payments::Payments::requests", "Payments::PaymentRequestsPort"),),
        answers=(a_statement(BILLING, "in", port="requests"),),
    )

    text = render_crossings(given, a_part(USED_BY_BILLING))

    assert head_of(text, "- `Billing::Billing` uses your part").endswith(
        "; answered by the port requests (Payments::PaymentRequestsPort)"
    )


def test_a_port_still_to_be_written_is_said_so():
    given = facts(
        answers=(a_statement(BILLING, "out", port="billing", definition="Billing::InvoicePort"),)
    )

    text = render_crossings(given, a_part(USES_BILLING))

    assert head_of(text, "- Your part uses").endswith(
        "; answered by the port billing (Billing::InvoicePort), to be written by MAGE"
    )


def test_a_crossing_answered_by_a_reason_gives_the_reason():
    given = facts(answers=(a_statement(BILLING, "out", reason="Only a log line is shared."),))

    text = render_crossings(given, a_part(USES_BILLING))

    assert head_of(text, "- Your part uses").endswith(
        '; answered by your stated reason: "Only a log line is shared."'
    )


def test_a_crossing_mage_answers_itself_says_so():
    inherits = a_crossing(
        "Shared::Shared", outward=False, counts=(("inherits", 1),), inside_files=("a.py",)
    )
    deferred = a_crossing(
        "Shared::Shared",
        outward=True,
        counts=(("inherits", 1),),
        inside_files=tuple(GATEWAY_FILES),
    )

    text = render_crossings(facts(), a_part(inherits, deferred))

    assert head_of(text, "- `Shared::Shared` uses your part").endswith(
        "; answered by MAGE itself, nothing is owed: every relation is an inherits: Shared::Shared "
        "builds on your part's code"
    )
    assert head_of(text, "- Your part uses").endswith(
        "; answered by MAGE itself, nothing is owed: deferred to the piece Gateway::Gateway, whose "
        "files hold every end inside your part"
    )


def test_an_unanswered_crossing_shows_the_statements_that_would_answer_it():
    text = render_crossings(facts(), a_part(USES_BILLING))

    assert head_of(text, "- Your part uses").endswith(
        f"; not answered: {PORT_STATEMENT_OUT}, or {REASON_STATEMENT_OUT}"
    )


def test_an_unanswered_inward_crossing_names_its_direction_in_the_statements():
    text = render_crossings(facts(), a_part(USED_BY_BILLING))

    line = head_of(text, "- `Billing::Billing` uses your part")
    assert (
        'other = "Billing::Billing"; direction = "in"; through = "..."; definition = "..."' in line
    )
    assert 'other = "Billing::Billing"; direction = "in"; reason = "..."' in line


def test_an_unanswered_outward_crossing_to_code_in_no_part_offers_no_definition():
    outside = a_crossing(NO_PART, outward=True)

    line = head_of(render_crossings(facts(), a_part(outside)), "- Your part uses")

    assert f'@Mage::Crossing {{ other = "{NO_PART}"; direction = "out"; through = "..."; }}' in line
    assert "definition" not in line


def test_the_examples_follow_the_crossings_line_as_the_boundary_words_them():
    text = render_crossings(facts(), a_part(USES_BILLING))

    assert "\n  - services/payments/api.py charge() calls services/billing.py issue()" in text


def test_the_crossings_come_in_the_boundarys_order_and_the_heads_read_as_the_boundarys():
    crossings = (
        a_crossing(NO_PART, outward=True),
        USED_BY_BILLING,
        USES_BILLING,
        a_crossing("Alpha::Alpha", outward=True),
    )

    text = render_crossings(facts(), a_part(*crossings))

    heads = [line for line in text.splitlines() if line.startswith("- ")]
    boundary_heads = [
        line for line in render_boundary(crossings).splitlines() if line.startswith("- ")
    ]
    assert [head.split("; ")[0] for head in heads] == boundary_heads


def test_the_text_says_test_files_are_left_out_only_where_there_is_a_crossing():
    assert render_crossings(facts(), a_part(USES_BILLING)).startswith(f"{LEFT_OUT}\n- ")
    assert render_crossings(facts(), a_part()) == render_boundary(())


# What it uses.


def used(*symbols: tuple[str, str, str]) -> Crossing:
    return replace(USES_BILLING, used=symbols)


def test_what_a_crossing_uses_is_listed_with_each_symbols_kind_and_file():
    crossing = used(
        ("services/billing.py", "Billing", "class"),
        ("services/billing.py", "issue_invoice()", "function"),
    )

    text = render_crossings(facts(), a_part(crossing))

    assert (
        "\n  - what it uses: Billing (class, services/billing.py), "
        "issue_invoice() (function, services/billing.py)"
    ) in text


def test_a_symbol_whose_kind_the_graph_does_not_give_is_shown_with_its_file_alone():
    crossing = used(("services/billing.py", "issue_invoice()", ""))

    text = render_crossings(facts(), a_part(crossing))

    assert "\n  - what it uses: issue_invoice() (services/billing.py)" in text


def test_no_what_it_uses_line_where_the_graph_names_no_symbol():
    assert "what it uses" not in render_crossings(facts(), a_part(USES_BILLING))


def test_what_it_uses_stops_at_ten_and_counts_the_rest():
    symbols = tuple(("services/billing.py", f"f{n:02d}()", "function") for n in range(13))

    text = render_crossings(facts(), a_part(used(*symbols)))

    line = head_of(text, "  - what it uses:")
    assert line.count("(function, services/billing.py)") == 10
    assert "f09()" in line
    assert "f10()" not in line
    assert line.endswith(" and 3 more")


def test_what_it_uses_with_exactly_ten_says_nothing_more():
    symbols = tuple(("services/billing.py", f"f{n:02d}()", "function") for n in range(10))

    line = head_of(render_crossings(facts(), a_part(used(*symbols))), "  - what it uses:")

    assert line.count("(function") == 10
    assert "more" not in line


# Where the code lies.

IN_THE_PIECE = (
    "  - its code lies in your piece `Gateway::Gateway`, which has an agent of its own: the port "
    "on your part def is yours to write now, and its `bind` comes in your connecting work"
)


def in_the_piece(crossing: Crossing = USES_BILLING) -> Crossing:
    return replace(crossing, inside_files=tuple(GATEWAY_FILES))


def test_a_crossing_whose_code_lies_in_a_piece_with_an_agent_of_its_own_says_so():
    text = render_crossings(facts(), a_part(in_the_piece()))

    assert f"\n{IN_THE_PIECE}" in text


def test_the_piece_line_holds_for_an_inward_crossing_too():
    text = render_crossings(facts(), a_part(in_the_piece(USED_BY_BILLING)))

    assert f"\n{IN_THE_PIECE}" in text


def test_a_crossing_deferred_to_its_piece_has_no_piece_line_since_nothing_is_owed():
    deferred = replace(in_the_piece(), counts=(("inherits", 1),))

    text = render_crossings(facts(), a_part(deferred))

    assert "deferred to the piece" in text
    assert "its code lies in your piece" not in text


def test_a_crossing_the_part_itself_makes_as_well_as_its_piece_has_no_piece_line():
    """The part owes the answer for its own files, so the evidence must not say the crossing lies
    in the piece (mtk-p6m.66)."""
    both = replace(USES_BILLING, inside_files=("services/payments/api.py", *GATEWAY_FILES))

    assert "its code lies in your piece" not in render_crossings(facts(), a_part(both))


def test_a_crossing_with_its_code_in_two_pieces_has_no_piece_line():
    two = {
        "Gateway::Gateway": GATEWAY_FILES,
        "Payments::Cart": frozenset({"services/payments/cart.py"}),
    }
    crossing = replace(USES_BILLING, inside_files=("services/payments/cart.py", *GATEWAY_FILES))

    assert "its code lies in your piece" not in render_crossings(
        facts(), a_part(crossing, own_agent=two)
    )


def test_a_crossing_all_inherits_into_code_in_the_part_has_no_piece_line_since_nothing_is_owed():
    inherited = replace(in_the_piece(USED_BY_BILLING), counts=(("inherits", 1),))

    text = render_crossings(facts(), a_part(inherited))

    assert "builds on your part's code" in text
    assert "its code lies in your piece" not in text


def test_no_piece_line_where_the_code_lies_in_no_piece_with_an_agent_of_its_own():
    elsewhere = {"Payments::Cart": frozenset({"services/payments/cart.py"})}

    assert "its code lies in your piece" not in render_crossings(
        facts(), a_part(in_the_piece(), own_agent=elsewhere)
    )


# What to read first.

TWO_EXAMPLES = (
    RelationExample(
        "services/payments/api.py", "charge()", "calls", "services/billing.py", "issue()"
    ),
    RelationExample(
        "services/payments/cart.py", "total()", "calls", "services/billing.py", "tax()"
    ),
)


def test_a_crossing_answered_by_a_reason_lists_both_files_of_every_example_to_read_first():
    given = facts(answers=(a_statement(BILLING, "out", reason="Only a log line is shared."),))
    crossing = replace(USES_BILLING, examples=TWO_EXAMPLES)

    text = render_crossings(given, a_part(crossing))

    assert (
        f"\n  - {READ_FIRST} `services/payments/api.py`, `services/billing.py`, "
        "`services/payments/cart.py`"
    ) in text


def test_a_crossing_answered_by_a_port_or_a_reference_or_by_mage_has_nothing_to_read_first():
    by_a_port = facts(
        references=(("Payments::Payments::requests", "Payments::PaymentRequestsPort"),),
        answers=(a_statement(BILLING, "in", port="requests"),),
    )
    by_a_reference = facts(references=(INVOICES_TYPED,))

    assert READ_FIRST not in render_crossings(by_a_port, a_part(USED_BY_BILLING))
    assert READ_FIRST not in render_crossings(by_a_reference, a_part(USES_BILLING))
    assert READ_FIRST not in render_crossings(facts(), a_part(USES_BILLING))  # unanswered


def test_the_text_is_the_same_for_the_same_input():
    given = facts(answers=(a_statement(BILLING, "out", reason="r"),))
    part = a_part(USES_BILLING, USED_BY_BILLING)

    assert render_crossings(given, part) == render_crossings(given, part)
