"""A cutting turn's port scaffold and refusal: a `@Mage::Crossing` statement that names a port its
part does not have yet, and the port definition that types it, is written as that port."""

from dataclasses import replace

import pytest
from mage_core.sysml import AddPort, CrossingAnswer, ElementKind, ModelElement, ModelFacts
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.ports import ports_refusal, ports_scaffold

PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
DEFINITION = "Payments::Payments"
BILLING = "Billing::Billing"

_ELEMENTS: tuple[tuple[str, ElementKind, str], ...] = (
    ("Billing", "package", "Bookshop/Billing.sysml"),
    ("Payments", "package", "Bookshop/Payments.sysml"),
    ("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
    ("Billing::InvoicePort", "port def", "Bookshop/Billing.sysml"),
    ("Billing::Invoice", "item def", "Bookshop/Billing.sysml"),
    ("Payments::Payments", "part def", "Bookshop/Payments.sysml"),
    ("Payments::RequestsPort", "port def", "Bookshop/Payments.sysml"),
    ("Payments::Checkout", "part def", "Bookshop/Payments.sysml"),
)


def _given(
    *answers: CrossingAnswer,
    elements: tuple[tuple[str, ElementKind, str], ...] = (),
    part: PartRef = PAYMENTS,
) -> ScaffoldInput:
    named = (*_ELEMENTS, *elements)
    facts = ModelFacts(
        tuple(
            ModelElement(name, kind, document, None, None, (), ()) for name, kind, document in named
        ),
        frozenset(),
        crossing_answers=answers,
    )
    return ScaffoldInput(part, facts, (), frozenset(), None, None, {})


def _uses(port: str = "invoices", definition: str = "Billing::InvoicePort") -> CrossingAnswer:
    return CrossingAnswer(DEFINITION, BILLING, "out", port, definition, "")


def _used(port: str = "requests", definition: str = "Payments::RequestsPort") -> CrossingAnswer:
    return CrossingAnswer(DEFINITION, BILLING, "in", port, definition, "")


@pytest.mark.parametrize("word", ["action", "state", "port"])
def test_a_crossing_cannot_make_code_write_a_reserved_port_name(word: str) -> None:
    assert ports_scaffold(_given(_uses(port=word))) == ()


def test_a_part_that_uses_another_gets_a_conjugated_port_typed_by_the_others_definition():
    assert ports_scaffold(_given(_uses())) == (
        AddPort("Bookshop/Payments.sysml", DEFINITION, "invoices", "Billing::InvoicePort", True),
    )


def test_a_part_that_is_used_gets_the_port_it_offers_typed_by_its_own_definition_by_the_bare_name():
    # inside `package Payments` the part definition `Payments` shadows the package, so the
    # definition is written as the owner's scope resolves it
    assert ports_scaffold(_given(_used())) == (
        AddPort("Bookshop/Payments.sysml", DEFINITION, "requests", "RequestsPort", False),
    )


def test_a_port_the_part_already_has_gets_no_edit():
    given = _given(_uses(), elements=(("Payments::Payments::invoices", "port", "p.sysml"),))

    assert ports_scaffold(given) == ()


def test_a_statement_that_names_a_reason_and_no_port_gets_no_edit():
    reason = CrossingAnswer(DEFINITION, BILLING, "out", "", "", "only the tests call it")

    assert ports_scaffold(_given(reason)) == ()


def test_a_statement_that_names_a_port_and_no_definition_gets_no_edit():
    assert ports_scaffold(_given(_uses(definition=""))) == ()


def test_a_statement_of_another_part_gets_no_edit():
    other = CrossingAnswer(
        "Billing::Billing", "Payments::Payments", "in", "x", "Billing::InvoicePort", ""
    )

    assert ports_scaffold(_given(other)) == ()


def test_a_definition_that_is_no_port_definition_gets_no_edit():
    assert ports_scaffold(_given(_uses(definition="Billing::Invoice"))) == ()


def test_the_others_definition_used_inward_gets_no_edit():
    assert ports_scaffold(_given(_used(definition="Billing::InvoicePort"))) == ()


def test_the_parts_own_definition_used_outward_gets_no_edit():
    assert ports_scaffold(_given(_uses(definition="Payments::RequestsPort"))) == ()


def test_a_port_named_by_two_statements_with_two_definitions_gets_no_edit():
    clash = replace(_uses(definition="Billing::InvoicePort"), other="Orders::Orders")
    elements: tuple[tuple[str, ElementKind, str], ...] = (
        ("Orders", "package", "Bookshop/Orders.sysml"),
        ("Orders::Orders", "part def", "Bookshop/Orders.sysml"),
        ("Orders::OrdersPort", "port def", "Bookshop/Orders.sysml"),
    )
    other_definition = replace(clash, definition="Orders::OrdersPort")

    assert ports_scaffold(_given(_uses(), other_definition, elements=elements)) == ()


def test_a_port_named_by_two_statements_with_one_definition_is_written_once():
    twice = replace(_uses(), direction="out")

    assert len(ports_scaffold(_given(_uses(), twice))) == 1


def test_a_name_that_is_no_plain_name_gets_no_edit():
    assert ports_scaffold(_given(_uses(port="the invoices"))) == ()


def test_the_root_and_a_part_whose_definition_is_not_declared_get_none():
    root = PartRef("", "Bookshop.sysml", True)
    missing = PartRef("Bookshop/Orders", "Bookshop/Orders.sysml", False)

    assert ports_scaffold(_given(_uses(), part=root)) == ()
    assert ports_scaffold(_given(_uses(), part=missing)) == ()


def test_a_port_that_exists_and_a_definition_that_is_no_port_definition_is_refused():
    given = _given(
        _uses(definition="Billing::Invoice"),
        elements=(("Payments::Payments::invoices", "port", "p.sysml"),),
    )

    (sentence,) = ports_refusal(given)

    assert "Billing::Billing" in sentence
    assert "Billing::Invoice" in sentence
    assert "names no port definition" in sentence
    assert "Name one of its port definitions, or leave `definition` out." in sentence  # the way out


def test_a_port_that_exists_and_the_others_definition_used_inward_is_refused():
    given = _given(
        _used(definition="Billing::InvoicePort"),
        elements=(("Payments::Payments::requests", "port", "p.sysml"),),
    )

    (sentence,) = ports_refusal(given)

    assert "Billing::InvoicePort is no port definition of Payments::Payments" in sentence
    assert "Name one of its port definitions, or leave `definition` out." in sentence  # the way out


def test_a_statement_whose_port_does_not_exist_is_not_refused_the_exact_checks_say_it():
    assert ports_refusal(_given(_uses(definition="Billing::Invoice"))) == ()


def test_the_toys_answers_are_not_refused():
    toys = _given(
        _uses(),
        _used(),
        elements=(
            ("Payments::Payments::invoices", "port", "p.sysml"),
            ("Payments::Payments::requests", "port", "p.sysml"),
        ),
    )

    assert ports_refusal(toys) == ()


def test_a_statement_with_no_definition_is_not_refused():
    given = _given(
        _uses(definition=""), elements=(("Payments::Payments::invoices", "port", "p.sysml"),)
    )

    assert ports_refusal(given) == ()
