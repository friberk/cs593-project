from collections.abc import Sequence

import pytest
from mage_core.runfiles import PairRelations, RelationExample
from mage_core.sysml import (
    DependencyTie,
    ElementKind,
    Joining,
    ModelElement,
    ModelFacts,
    NotConnected,
    Separation,
)
from mage_modeling.checks import Problem
from mage_modeling.ties import (
    PartPairs,
    Separations,
    heaviest,
    parts_with_pieces,
    piece_files,
    render_pairs,
    separation_problems,
    tie_problems,
    ties,
    wait_problems,
)

PAYMENTS = "Payments::Payments"
CHECKOUT = "Payments::Checkout"  # a small piece, in the part's own file
GATEWAY = "Gateway::Gateway"  # a piece with a file of its own
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"

CALL = RelationExample(
    "services/payments/api.py",
    "charge_order()",
    "calls",
    "services/payments/gateway/client.py",
    "charge()",
)
IMPORT = RelationExample(
    "services/payments/api.py",
    "api.py",
    "imports_from",
    "services/payments/gateway/client.py",
    "client.py",
)


def an_element(
    qualified_name: str,
    kind: ElementKind = "part def",
    *,
    document: str = PAYMENTS_FILE,
    realizations: tuple[str, ...] = (),
) -> ModelElement:
    return ModelElement(qualified_name, kind, document, "Documented.", None, realizations, ())


PAYMENTS_ELEMENTS = (
    an_element(PAYMENTS, realizations=("services/payments/**",)),
    an_element(CHECKOUT, realizations=("services/payments/*.py",)),
    an_element("Payments::Payments::checkout", "part"),
    an_element("Payments::Payments::gateway", "part"),
    an_element("Payments::ApiPort", "port def"),
    an_element(GATEWAY, document=GATEWAY_FILE, realizations=("services/payments/gateway/**",)),
    an_element("Gateway::ChargePort", "port def", document=GATEWAY_FILE),
    an_element("Gateway::Gateway::charges", "port", document=GATEWAY_FILE),
)


def facts(
    *,
    elements: Sequence[ModelElement] = PAYMENTS_ELEMENTS,
    joinings: Sequence[Joining] = (),
    dependencies: Sequence[DependencyTie] = (),
    references: Sequence[tuple[str, str]] = (),
    not_connected: Sequence[NotConnected] = (),
    separations: Sequence[Separation] = (),
) -> ModelFacts:
    return ModelFacts(
        tuple(elements),
        frozenset(),
        joinings=tuple(joinings),
        dependencies=tuple(dependencies),
        references=tuple(references),
        not_connected=tuple(not_connected),
        separations=tuple(separations),
    )


def related(one: str = GATEWAY, other: str = CHECKOUT) -> PairRelations:
    return PairRelations(one, other, (("calls", 3), ("imports_from", 1)), (CALL, IMPORT))


def payments_pairs(*relations: PairRelations, part: str = PAYMENTS) -> PartPairs:
    return PartPairs(part, (GATEWAY, CHECKOUT), relations)


def a_joining(
    name: str = "Payments::Payments::charging",
    ends: tuple[str | None, str | None] = (CHECKOUT, GATEWAY),
    *,
    owner: str = PAYMENTS,
    not_in_graph: str | None = None,
) -> Joining:
    return Joining(name, "connection", PAYMENTS_FILE, owner, ends, not_in_graph)


def not_connected(one: str, other: str, reason: str, owner: str = PAYMENTS) -> NotConnected:
    return NotConnected(owner, one, other, reason)


def codes(problems: Sequence[Problem]) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in problems]


def test_a_related_pair_with_a_connection_is_tied():
    model = facts(joinings=[a_joining()])
    pairs = payments_pairs(related())

    assert ties(model, pairs, GATEWAY, CHECKOUT) == ("connection Payments::Payments::charging",)
    assert tie_problems(model, [pairs]) == []


def test_a_connection_written_in_another_part_does_not_tie_this_parts_pieces():
    model = facts(joinings=[a_joining("Shop::Shop::charging", owner="Shop::Shop")])
    shop = PartPairs("Shop::Shop", (GATEWAY, CHECKOUT), (related(),))
    other = PartPairs("Till::Till", (GATEWAY, CHECKOUT), (related(),))

    assert ties(model, other, GATEWAY, CHECKOUT) == ()
    assert codes(tie_problems(model, [shop, other])) == [("relation-untied", "Till::Till")]


def test_an_unbacked_connection_is_reported_only_for_the_part_that_owns_it():
    model = facts(joinings=[a_joining("Shop::Shop::charging", owner="Shop::Shop")])
    shop = PartPairs("Shop::Shop", (GATEWAY, CHECKOUT), ())
    other = PartPairs("Till::Till", (GATEWAY, CHECKOUT), ())

    assert codes(tie_problems(model, [shop, other])) == [
        ("connection-unbacked", "Shop::Shop::charging")
    ]


def test_a_related_pair_with_only_a_dependency_is_tied():
    model = facts(
        dependencies=[DependencyTie("Payments::usesGateway", "Payments::Checkout", GATEWAY)]
    )
    pairs = payments_pairs(related())

    assert ties(model, pairs, CHECKOUT, GATEWAY) == ("dependency Payments::usesGateway",)
    assert tie_problems(model, [pairs]) == []


def test_a_reference_ties_two_pieces_with_files_of_their_own():
    elements = (
        an_element("Bookshop::Bookshop", document="Bookshop.sysml"),
        an_element(PAYMENTS, realizations=("services/payments/**",)),
        an_element("Payments::Payments::invoices", "port"),
        an_element("Billing::Billing", document="Bookshop/Billing.sysml"),
        an_element("Billing::InvoicePort", "port def", document="Bookshop/Billing.sysml"),
    )
    model = facts(
        elements=elements, references=[("Payments::Payments::invoices", "Billing::InvoicePort")]
    )
    pairs = PartPairs(
        "Bookshop::Bookshop",
        ("Billing::Billing", PAYMENTS),
        (related("Billing::Billing", PAYMENTS),),
    )

    assert ties(model, pairs, "Billing::Billing", PAYMENTS) == (
        "reference Payments::Payments::invoices -> Billing::InvoicePort",
    )
    assert tie_problems(model, [pairs]) == []


def test_two_small_pieces_are_not_tied_because_their_part_uses_both():
    model = facts(
        references=[
            ("Payments::Payments::checkout", CHECKOUT),
            ("Payments::Payments::gateway", GATEWAY),
        ]
    )
    pairs = payments_pairs(related())

    assert ties(model, pairs, GATEWAY, CHECKOUT) == ()
    (problem,) = tie_problems(model, [pairs])
    assert (problem.code, problem.where) == ("relation-untied", PAYMENTS)
    assert problem.witness_key == ("pair", GATEWAY, CHECKOUT)


def test_a_port_definition_of_the_parts_package_belongs_to_no_small_piece():
    # Checkout's port is typed by the part's shared ApiPort, which Gateway also refers to
    model = facts(
        references=[
            ("Payments::Checkout::api", "Payments::ApiPort"),
            ("Gateway::Gateway::api", "Payments::ApiPort"),
        ]
    )

    assert ties(model, payments_pairs(related()), GATEWAY, CHECKOUT) == ()


def test_a_piece_declared_inside_the_parts_definition_owns_what_is_inside_it():
    inner = "Payments::Payments::Checkout"
    model = facts(references=[("Payments::Payments::Checkout::gateway", "Gateway::ChargePort")])
    pairs = PartPairs(PAYMENTS, (GATEWAY, inner), (related(GATEWAY, inner),))

    assert ties(model, pairs, GATEWAY, inner) == (
        "reference Payments::Payments::Checkout::gateway -> Gateway::ChargePort",
    )


def test_the_package_of_a_small_piece_in_the_parts_own_file_belongs_to_no_piece():
    # `package Gateway { part def Gateway; port def ChargePort; }` written in Payments' own file
    elements = (
        an_element(PAYMENTS),
        an_element(CHECKOUT),
        an_element(GATEWAY),
        an_element("Gateway::ChargePort", "port def"),
    )
    model = facts(elements=elements, references=[("Payments::Checkout::gw", "Gateway::ChargePort")])

    assert ties(model, payments_pairs(related()), GATEWAY, CHECKOUT) == ()


def test_a_dependency_between_the_parts_usages_ties_the_pieces_they_are_typed_by():
    model = facts(
        dependencies=[
            DependencyTie(
                "Payments::Payments::d",
                "Payments::Payments::checkout",
                "Payments::Payments::gateway",
            )
        ],
        references=[
            ("Payments::Payments::checkout", CHECKOUT),
            ("Payments::Payments::gateway", GATEWAY),
        ],
    )
    pairs = payments_pairs(related())

    assert ties(model, pairs, GATEWAY, CHECKOUT) == ("dependency Payments::Payments::d",)
    assert tie_problems(model, [pairs]) == []


def test_a_dependency_between_another_parts_usages_does_not_tie_this_parts_pieces():
    model = facts(
        dependencies=[
            DependencyTie("Shop::Shop::d", "Shop::Shop::checkout", "Shop::Shop::gateway")
        ],
        references=[("Shop::Shop::checkout", CHECKOUT), ("Shop::Shop::gateway", GATEWAY)],
    )

    assert ties(model, payments_pairs(related()), GATEWAY, CHECKOUT) == ()


def test_a_dependency_on_a_usage_typed_by_no_piece_ties_nothing():
    model = facts(
        dependencies=[
            DependencyTie(
                "Payments::Payments::d", "Payments::Payments::checkout", "Payments::Payments::api"
            )
        ],
        references=[
            ("Payments::Payments::checkout", CHECKOUT),
            ("Payments::Payments::api", "Payments::ApiPort"),
        ],
    )

    assert ties(model, payments_pairs(related()), GATEWAY, CHECKOUT) == ()


def test_a_part_usage_stands_for_its_piece_in_a_dependency_only():
    # `part checkout : Checkout, Gateway::Card;` in Payments' definition: no reference of Checkout's
    model = facts(
        references=[
            ("Payments::Payments::checkout", CHECKOUT),
            ("Payments::Payments::checkout", "Gateway::Card"),
        ]
    )

    assert ties(model, payments_pairs(related()), GATEWAY, CHECKOUT) == ()


def test_a_name_two_pieces_share_matches_neither_and_the_definition_matches_one():
    other_checkout = "Checkout::Checkout"
    pairs = PartPairs(
        PAYMENTS,
        (other_checkout, GATEWAY, CHECKOUT),
        (related(other_checkout, GATEWAY), related(GATEWAY, CHECKOUT)),
    )

    def untied(*statements: NotConnected) -> list[str]:
        problems = tie_problems(facts(not_connected=statements), [pairs])
        return [p.message.split(" by ")[0] for p in problems]

    both = [
        "The code graph relates the pieces Checkout (Checkout::Checkout) and Gateway "
        "(Gateway::Gateway)",
        "The code graph relates the pieces Gateway (Gateway::Gateway) and Checkout "
        "(Payments::Checkout)",
    ]
    assert untied(not_connected("Checkout", "Gateway", "Told by events.")) == both
    assert untied(not_connected("Payments::Checkout", "Gateway", "Told by events.")) == both[:1]


def test_untied_says_to_name_a_piece_by_its_definition_where_its_name_is_shared():
    pairs = PartPairs(
        PAYMENTS, ("Checkout::Checkout", GATEWAY, CHECKOUT), (related(GATEWAY, CHECKOUT),)
    )

    (problem,) = tie_problems(facts(), [pairs])

    assert problem.message.endswith(
        "or state why they are not connected, in Payments::Payments, naming a piece by its "
        "definition where another piece of Payments::Payments shares its name: "
        '@Mage::NotConnected { one = "Gateway"; other = "Payments::Checkout"; reason = "..."; }'
    )


def test_a_piece_owns_only_what_lies_under_its_own_name():
    elements = (
        an_element(PAYMENTS),
        an_element("Payments::Pay"),
        an_element("Payments::PayLater"),
        an_element(GATEWAY, document=GATEWAY_FILE),
    )
    model = facts(elements=elements, references=[("Payments::PayLater::card", GATEWAY)])
    pairs = PartPairs(
        PAYMENTS,
        (GATEWAY, "Payments::Pay", "Payments::PayLater"),
        (related(GATEWAY, "Payments::Pay"), related(GATEWAY, "Payments::PayLater")),
    )

    assert ties(model, pairs, GATEWAY, "Payments::Pay") == ()
    assert codes(tie_problems(model, [pairs])) == [("relation-untied", PAYMENTS)]


def test_a_piece_with_a_file_of_its_own_owns_only_its_own_package():
    elements = (
        an_element("Bookshop::Bookshop", document="Bookshop.sysml"),
        an_element("Pay::Pay", document="Bookshop/Pay.sysml"),
        an_element(PAYMENTS),
        an_element("Billing::Billing", document="Bookshop/Billing.sysml"),
    )
    model = facts(elements=elements, references=[("Payments::Refund", "Billing::Billing")])
    pairs = PartPairs(
        "Bookshop::Bookshop",
        ("Billing::Billing", "Pay::Pay", PAYMENTS),
        (related("Billing::Billing", "Pay::Pay"), related("Billing::Billing", PAYMENTS)),
    )

    assert ties(model, pairs, "Billing::Billing", "Pay::Pay") == ()
    assert ties(model, pairs, "Billing::Billing", PAYMENTS) == (
        "reference Payments::Refund -> Billing::Billing",
    )


def test_a_related_pair_with_no_tie_is_relation_untied_at_the_parts_definition():
    (problem,) = tie_problems(facts(), [payments_pairs(related())])

    assert problem == Problem(
        "relation-untied",
        PAYMENTS,
        "The code graph relates the pieces Gateway (Gateway::Gateway) and Checkout "
        "(Payments::Checkout) by 4 relations (3 calls, 1 imports_from), for example "
        "services/payments/api.py charge_order() calls services/payments/gateway/client.py "
        "charge(), and the model does not tie them. Tie them with a named connection through "
        "ports where something passes between them, written in Payments::Payments between its "
        "usages of the two pieces, or with a dependency where one only uses the other's code "
        "(`dependency <name> from <the piece that uses> to <the piece it uses>;`), which names "
        "the two pieces' definitions, Gateway::Gateway and Payments::Checkout, when it is "
        "written in the package of Payments::Payments, and Payments::Payments's usages of them "
        "when it is written inside the definition of Payments::Payments; or, when a piece "
        "lacks the port the connection needs, name that piece in `again` and meanwhile state "
        "the pair as not connected; or state why they are not connected, in "
        'Payments::Payments: @Mage::NotConnected { one = "Gateway"; other = "Checkout"; '
        'reason = "..."; }',
    )


def test_not_connected_with_a_reason_clears_the_pair_in_either_order():
    pairs = payments_pairs(related())
    for one, other in (("Gateway", "Checkout"), ("Checkout", "Gateway")):
        model = facts(not_connected=[not_connected(one, other, "Gateway is told by events.")])

        assert tie_problems(model, [pairs]) == []


def test_not_connected_with_a_blank_reason_does_not_count():
    pairs = payments_pairs(related())
    for reason in ("", "   "):
        model = facts(not_connected=[not_connected("Gateway", "Checkout", reason)])

        assert codes(tie_problems(model, [pairs])) == [("relation-untied", PAYMENTS)]


def test_not_connected_naming_something_that_is_no_piece_clears_nothing():
    pairs = payments_pairs(related())
    model = facts(
        not_connected=[
            not_connected("Gateway", "Ledger", "Not connected."),
            not_connected("Gateway", "Checkout", "Not connected.", owner="Shop::Shop"),
        ]
    )

    assert codes(tie_problems(model, [pairs])) == [("relation-untied", PAYMENTS)]


def test_a_statement_for_a_pair_the_graph_does_not_relate_is_statement_unneeded():
    model = facts(not_connected=[not_connected("Gateway", "Checkout", "They are far apart.")])

    (problem,) = tie_problems(model, [payments_pairs()])

    assert problem == Problem(
        "statement-unneeded",
        PAYMENTS,
        "The code graph does not relate the pieces Gateway (Gateway::Gateway) and Checkout "
        "(Payments::Checkout), so the @Mage::NotConnected statement in Payments::Payments that "
        "names them says something untrue. Remove the statement.",
    )


def test_a_statement_for_an_unrelated_pair_is_judged_in_either_order_by_name_or_definition():
    pairs = payments_pairs()
    said: set[str] = set()
    for one, other in (
        ("Gateway", "Checkout"),
        ("Checkout", "Gateway"),
        ("Gateway::Gateway", "Payments::Checkout"),
    ):
        model = facts(not_connected=[not_connected(one, other, "Not connected.")])

        problems = tie_problems(model, [pairs])
        assert codes(problems) == [("statement-unneeded", PAYMENTS)]
        said.add(problems[0].message)
    assert len(said) == 1  # the message names the pair in one order whatever the statement's


def test_each_statement_for_an_unrelated_pair_is_one_problem():
    model = facts(
        not_connected=[
            not_connected("Gateway", "Checkout", "One."),
            not_connected("Checkout", "Gateway", "Another."),
        ]
    )

    assert len(tie_problems(model, [payments_pairs()])) == 2


def test_a_statement_for_a_related_pair_is_never_statement_unneeded():
    model = facts(
        joinings=[a_joining()], not_connected=[not_connected("Gateway", "Checkout", "Told.")]
    )

    assert tie_problems(model, [payments_pairs(related())]) == []
    assert tie_problems(facts(not_connected=model.not_connected), [payments_pairs(related())]) == []


def test_a_statement_naming_something_that_is_no_piece_is_not_statement_unneeded():
    model = facts(
        not_connected=[
            not_connected("Gateway", "Ledger", "Not connected."),
            not_connected("Ledger", "Billing", "Not connected."),
            not_connected("Gateway", "Gateway", "Not connected."),
        ]
    )

    assert tie_problems(model, [payments_pairs()]) == []


def test_a_statement_of_another_part_is_not_this_parts_statement_unneeded():
    model = facts(
        not_connected=[not_connected("Gateway", "Checkout", "Not connected.", owner="Shop::Shop")]
    )

    assert tie_problems(model, [payments_pairs()]) == []


def test_a_short_name_two_pieces_share_is_judged_for_neither_and_the_definition_for_one():
    other_checkout = "Checkout::Checkout"
    pairs = PartPairs(
        PAYMENTS, (other_checkout, GATEWAY, CHECKOUT), (related(other_checkout, GATEWAY),)
    )

    def unneeded(*statements: NotConnected) -> list[str]:
        problems = tie_problems(facts(not_connected=statements), [pairs])
        return [p.message.split(", so")[0] for p in problems if p.code == "statement-unneeded"]

    assert unneeded(not_connected("Checkout", "Gateway", "Told by events.")) == []
    assert unneeded(not_connected("Payments::Checkout", "Gateway", "Told by events.")) == [
        "The code graph does not relate the pieces Gateway (Gateway::Gateway) and Checkout "
        "(Payments::Checkout)"
    ]


def test_a_connection_between_unrelated_pieces_is_connection_unbacked():
    (problem,) = tie_problems(facts(joinings=[a_joining()]), [payments_pairs()])

    assert problem == Problem(
        "connection-unbacked",
        "Payments::Payments::charging",
        "The connection Payments::Payments::charging joins the pieces Checkout "
        "(Payments::Checkout) and Gateway (Gateway::Gateway), which the code graph does not "
        "relate. Remove it, or say why it holds although the graph shows nothing, inside it: "
        '@Mage::NotInGraph { reason = "..."; }',
    )


def test_an_unnamed_unbacked_connection_is_told_by_its_owner_and_pieces():
    unnamed = a_joining("Payments::Payments::@5")

    (problem,) = tie_problems(facts(joinings=[unnamed]), [payments_pairs()])

    assert problem == Problem(
        "connection-unbacked",
        "Payments::Payments::@5",
        "The connection Payments::Payments::@5, the unnamed connection in Payments::Payments "
        "between its usages of Checkout and Gateway, joins the pieces Checkout "
        "(Payments::Checkout) and Gateway (Gateway::Gateway), which the code graph does not "
        "relate. Remove it, or give it a name and say why it holds although the graph shows "
        'nothing, inside it: @Mage::NotInGraph { reason = "..."; }',
    )


def test_not_in_graph_with_a_reason_clears_it_and_a_blank_one_does_not():
    def problems(reason: str) -> list[tuple[str, str]]:
        model = facts(joinings=[a_joining(not_in_graph=reason)])
        return codes(tie_problems(model, [payments_pairs()]))

    assert problems("The framework wires them at start-up.") == []
    assert problems("") == [("connection-unbacked", "Payments::Payments::charging")]
    assert problems("  ") == [("connection-unbacked", "Payments::Payments::charging")]


def test_a_connection_to_the_parts_own_port_is_not_judged():
    model = facts(
        joinings=[
            a_joining("Payments::Payments::api", (CHECKOUT, None)),
            a_joining("Payments::Payments::inside", (CHECKOUT, CHECKOUT)),
        ]
    )

    assert tie_problems(model, [payments_pairs()]) == []


def test_a_piece_without_code_files_is_in_no_pair():
    elements = (*PAYMENTS_ELEMENTS, an_element("Payments::Ledger", realizations=("docs/*.md",)))
    model = facts(elements=elements)
    code = frozenset({"services/payments/api.py", "services/payments/gateway/client.py"})

    found = piece_files(model, (CHECKOUT, GATEWAY, "Payments::Ledger", "Payments::Nowhere"), code)

    assert found == {
        CHECKOUT: frozenset({"services/payments/api.py"}),
        GATEWAY: frozenset({"services/payments/gateway/client.py"}),
    }


def test_parts_with_pieces_reads_files_under_the_folder_and_definitions_in_the_file():
    elements = (
        an_element("Bookshop::Bookshop", document="Bookshop.sysml"),
        an_element("BookshopContext::CardProvider", document="Bookshop.sysml"),
        an_element("Billing::Billing", document="Bookshop/Billing.sysml"),
        an_element("Billing::InvoicePort", "port def", document="Bookshop/Billing.sysml"),
        *PAYMENTS_ELEMENTS,
    )
    model_files = frozenset(
        {"Mage.sysml", "Bookshop.sysml", "Bookshop/Billing.sysml", PAYMENTS_FILE, GATEWAY_FILE}
    )

    assert parts_with_pieces(facts(elements=elements), model_files) == {
        "Bookshop::Bookshop": ("Billing::Billing", PAYMENTS),
        PAYMENTS: (GATEWAY, CHECKOUT),
    }


def test_render_pairs_says_how_each_pair_is_tied_and_lists_unbacked_joinings():
    model = facts(
        joinings=[a_joining("Payments::Payments::refunds", (CHECKOUT, "Payments::Ledger"))],
        dependencies=[DependencyTie("Payments::usesGateway", CHECKOUT, GATEWAY)],
        not_connected=[not_connected("Ledger", "Gateway", "Ledger only keeps records.")],
    )
    pairs = PartPairs(
        PAYMENTS,
        (GATEWAY, CHECKOUT, "Payments::Ledger"),
        (
            related(),
            PairRelations(GATEWAY, "Payments::Ledger", (("calls", 1),), (CALL,)),
            PairRelations("Payments::Ledger", "Payments::Zero", (("calls", 1),), (CALL,)),
        ),
    )

    assert render_pairs(model, [pairs]) == (
        "Payments::Payments: the code graph relates these pairs of its pieces:\n"
        "- Gateway and Checkout: 4 relations (3 calls, 1 imports_from); tied by dependency "
        "Payments::usesGateway\n"
        "  - services/payments/api.py charge_order() calls services/payments/gateway/client.py "
        "charge()\n"
        "  - services/payments/api.py api.py imports_from services/payments/gateway/client.py "
        "client.py\n"
        "- Gateway and Ledger: 1 relation (1 calls); stated not connected: Ledger only keeps "
        "records.\n"
        "  - services/payments/api.py charge_order() calls services/payments/gateway/client.py "
        "charge()\n"
        "The graph does not relate the other 1 pair of these pieces: they need no tie and no "
        "statement.\n"
        "Connections the graph does not back:\n"
        "- connection Payments::Payments::refunds joins Checkout and Ledger"
    )
    assert render_pairs(model, [pairs]) == render_pairs(model, [pairs])


def test_render_pairs_marks_a_pair_the_model_does_not_tie():
    text = render_pairs(facts(), [payments_pairs(related())])

    assert "- Gateway and Checkout: 4 relations (3 calls, 1 imports_from); not tied\n" in text
    assert text.endswith("Connections the graph does not back: none.")


def test_render_pairs_without_facts_gives_the_evidence_and_says_the_model_cannot_be_read():
    assert render_pairs(None, [payments_pairs(related())]) == (
        "The model cannot be read now (OpenSysML reports errors in it), so how it ties each "
        "pair is not shown.\n"
        "Payments::Payments: the code graph relates these pairs of its pieces:\n"
        "- Gateway and Checkout: 4 relations (3 calls, 1 imports_from)\n"
        "  - services/payments/api.py charge_order() calls services/payments/gateway/client.py "
        "charge()\n"
        "  - services/payments/api.py api.py imports_from services/payments/gateway/client.py "
        "client.py"
    )


def test_render_pairs_of_a_part_whose_pieces_the_graph_does_not_relate():
    assert render_pairs(facts(), [payments_pairs()]) == (
        "Payments::Payments: the code graph relates no pair of its pieces.\n"
        "The graph does not relate the 1 pair of these pieces: they need no tie and no "
        "statement.\n"
        "Connections the graph does not back: none."
    )


def test_render_pairs_gives_the_number_of_pairs_the_graph_does_not_relate_not_the_list():
    pieces = (GATEWAY, CHECKOUT, "Payments::Ledger", "Payments::Reports")
    text = render_pairs(facts(), [PartPairs(PAYMENTS, pieces, (related(),))])

    assert (
        "\nThe graph does not relate the other 5 pairs of these pieces: they need no tie and no "
        "statement.\n"
    ) in text
    assert "Ledger and Reports" not in text


def test_render_pairs_has_no_line_for_unrelated_pairs_when_every_pair_is_related():
    text = render_pairs(facts(), [payments_pairs(related())])

    assert "does not relate the" not in text


def test_render_pairs_without_facts_and_with_no_part_says_the_model_cannot_be_read():
    assert render_pairs(None, []) == (
        "The model cannot be read now (OpenSysML reports errors in it), so how it ties each "
        "pair is not shown.\n"
        "Its parts' pieces cannot be listed until it can be read."
    )


def test_render_pairs_with_no_part_with_pieces():
    assert render_pairs(facts(), []) == "No part here has pieces, so no pair is to be tied."


def counted(one: str, other: str, count: int) -> PairRelations:
    return PairRelations(one, other, (("calls", count),), (CALL,))


def pieces_a_to_g(*counts: int) -> PartPairs:
    """A part with pieces `P::A`, `P::B`, ..., each pair `(A, B)`, `(A, C)`, ... given a count."""
    names = [f"P::{letter}" for letter in "ABCDEFGH"]
    pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1 :]]
    relations = tuple(counted(a, b, count) for (a, b), count in zip(pairs, counts, strict=False))
    return PartPairs("P::P", tuple(names), relations)


def test_heaviest_stops_at_the_first_pair_that_brings_the_sum_past_half():
    part = pieces_a_to_g(5, 3, 2)  # between = 10: 5 is not more than half, 5 + 3 is

    assert heaviest(part, 10) == (("P::A", "P::B"), ("P::A", "P::C"))


def test_heaviest_takes_at_most_five_of_seven_equal_pairs():
    part = pieces_a_to_g(*[1] * 7)

    assert heaviest(part, 7) == (
        ("P::A", "P::B"),
        ("P::A", "P::C"),
        ("P::A", "P::D"),
        ("P::A", "P::E"),
    )  # four of seven are already more than half


def test_heaviest_takes_five_at_most_even_when_half_is_not_reached():
    part = pieces_a_to_g(*[1] * 8)

    assert len(heaviest(part, 100)) == 5


def test_heaviest_orders_equal_pairs_by_name():
    part = pieces_a_to_g(2, 2, 4)  # (A, B), (A, C), (A, D)

    assert heaviest(part, 8) == (("P::A", "P::D"), ("P::A", "P::B"))


def test_heaviest_is_empty_when_nothing_is_between_the_pieces():
    assert heaviest(pieces_a_to_g(4, 3), 0) == ()


def test_heaviest_is_one_pair_when_it_carries_everything():
    part = pieces_a_to_g(9)

    assert heaviest(part, 9) == (("P::A", "P::B"),)


def test_heaviest_counts_a_pair_by_all_its_kinds_of_relation():
    two_kinds = PairRelations("P::A", "P::B", (("calls", 2), ("imports_from", 2)), (CALL,))
    part = PartPairs("P::P", ("P::A", "P::B", "P::C"), (counted("P::A", "P::C", 3), two_kinds))

    assert heaviest(part, 7) == (("P::A", "P::B"),)  # 4 of 7 is more than half


def separate(one: str, other: str, reason: str, owner: str = PAYMENTS) -> Separation:
    return Separation(owner, one, other, reason)


def needing(*pairs: tuple[str, str]) -> Separations:
    return Separations(payments_pairs(related()), pairs)


NEEDED = (GATEWAY, CHECKOUT)


def test_a_needed_pair_stated_with_a_reason_is_not_reported():
    model = facts(separations=[separate("Gateway", "Checkout", "Gateway is the bank's side.")])

    assert separation_problems(model, [needing(NEEDED)]) == []


def test_a_needed_pair_not_stated_is_separation_unstated_at_the_part():
    (problem,) = separation_problems(facts(), [needing(NEEDED)])

    assert problem == Problem(
        "separation-unstated",
        PAYMENTS,
        "The pieces Gateway (Gateway::Gateway) and Checkout (Payments::Checkout) of "
        "Payments::Payments are among the pairs that carry most of the code graph's relations "
        "between its pieces: 4 relations (3 calls, 1 imports_from), for example "
        "services/payments/api.py charge_order() calls services/payments/gateway/client.py "
        "charge(). Say why they are separate pieces, in Payments::Payments: @Mage::Separate "
        '{ one = "Gateway"; other = "Checkout"; reason = "..."; }',
    )
    assert problem.witness_key == ("pair", GATEWAY, CHECKOUT)


def test_a_needed_pair_stated_with_an_empty_reason_is_not_stated():
    model = facts(separations=[separate("Gateway", "Checkout", "  ")])

    assert codes(separation_problems(model, [needing(NEEDED)])) == [
        ("separation-unstated", PAYMENTS)
    ]


def test_a_needed_pair_stated_by_short_names_in_the_other_order_is_stated():
    model = facts(separations=[separate("Checkout", "Gateway", "Told.")])

    assert separation_problems(model, [needing(NEEDED)]) == []


def test_a_needed_pair_stated_by_definitions_is_stated():
    model = facts(separations=[separate(GATEWAY, CHECKOUT, "Told.")])

    assert separation_problems(model, [needing(NEEDED)]) == []


def test_a_needed_pair_stated_by_a_short_name_another_piece_shares_is_not_stated():
    other_checkout = "Payments::Payments::Checkout"
    pieces = (GATEWAY, CHECKOUT, other_checkout)
    part = PartPairs(PAYMENTS, pieces, (related(),))
    needed = Separations(part, (NEEDED,))
    by_name = facts(separations=[separate("Gateway", "Checkout", "Told.")])
    by_definition = facts(separations=[separate("Gateway", CHECKOUT, "Told.")])

    (problem,) = separation_problems(by_name, [needed])
    assert problem.code == "separation-unstated"
    assert f'one = "Gateway"; other = "{CHECKOUT}"' in problem.message
    assert separation_problems(by_definition, [needed]) == []


def test_a_needed_pair_stated_in_another_element_is_not_stated():
    model = facts(separations=[separate("Gateway", "Checkout", "Told.", owner="Shop::Shop")])

    assert codes(separation_problems(model, [needing(NEEDED)])) == [
        ("separation-unstated", PAYMENTS)
    ]


def test_a_statement_for_a_related_pair_that_is_not_needed_is_accepted():
    model = facts(separations=[separate("Gateway", "Checkout", "Told.")])

    assert separation_problems(model, [needing()]) == []


def test_a_separation_of_two_pieces_the_graph_does_not_relate_is_statement_unneeded():
    model = facts(separations=[separate("Gateway", "Checkout", "Told.")])
    unrelated = Separations(payments_pairs(), ())

    (problem,) = separation_problems(model, [unrelated])

    assert problem == Problem(
        "statement-unneeded",
        PAYMENTS,
        "The code graph does not relate the pieces Gateway (Gateway::Gateway) and Checkout "
        "(Payments::Checkout), so the @Mage::Separate statement in Payments::Payments that "
        "names them says something untrue. Remove the statement.",
    )


def test_a_separation_naming_what_is_no_piece_or_another_part_is_not_unneeded():
    model = facts(
        separations=[
            separate("Gateway", "Ledger", "Told."),
            separate("Gateway", "Checkout", "Told.", owner="Shop::Shop"),
        ]
    )

    assert separation_problems(model, [Separations(payments_pairs(), ())]) == []


# A wait for a piece stands only while the result names that piece in `again` (plan-g3 3.17)

WAIT = "waits for Gateway to add the port charges"


def test_a_wait_for_a_piece_the_result_does_not_name_is_unnamed():
    model = facts(not_connected=[not_connected("Checkout", "Gateway", WAIT)])

    (problem,) = wait_problems(model, PAYMENTS, frozenset())

    assert problem == Problem(
        "wait-unnamed",
        PAYMENTS,
        "The pair Checkout and Gateway is stated as not connected because it waits for Gateway, "
        "but the result does not name Gateway in `again`: name it there, or tie the pair now "
        "that Gateway has run.",
    )


def test_a_wait_for_a_piece_the_result_names_stands():
    model = facts(not_connected=[not_connected("Checkout", "Gateway", WAIT)])

    assert wait_problems(model, PAYMENTS, frozenset({"Gateway"})) == []


def test_a_reason_that_does_not_wait_is_no_wait():
    model = facts(
        not_connected=[
            not_connected("Checkout", "Gateway", "The gateway is called by a framework."),
            not_connected("Checkout", "Gateway", "It never waits for Gateway."),
        ]
    )

    assert wait_problems(model, PAYMENTS, frozenset()) == []


def test_a_wait_stated_in_another_part_is_not_this_parts():
    model = facts(not_connected=[not_connected("Checkout", "Gateway", WAIT, owner="Shop::Shop")])

    assert wait_problems(model, PAYMENTS, frozenset()) == []


@pytest.mark.parametrize(
    "reason",
    [
        "waits for Gateway to add the port charges",  # the toy's form
        "  Waits for Gateway::Gateway to add the port charges",  # the piece's definition
        "waits for Gateway.",  # trailing punctuation
        "waits for Gateway, which adds the port",
    ],
    ids=["the toy's form", "a definition", "a full stop", "a comma"],
)
def test_the_piece_a_wait_names_is_read_from_its_reason(reason: str):
    model = facts(not_connected=[not_connected("Checkout", "Gateway", reason)])

    assert wait_problems(model, PAYMENTS, frozenset({"Gateway"})) == []
    assert codes(wait_problems(model, PAYMENTS, frozenset({"Billing"}))) == [
        ("wait-unnamed", PAYMENTS)
    ]
