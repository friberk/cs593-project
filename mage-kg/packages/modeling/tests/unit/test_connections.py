"""The rules of a connection: it is named, and it joins a port that uses to a port that offers."""

from mage_core.sysml import Joining, ModelFacts, PortTyping
from mage_modeling.connections import connection_problems
from mage_modeling.problems import Problem

CHARGE = "Gateway::ChargePort"
INVOICE = "Billing::InvoicePort"


def joining(
    name: str,
    ports: tuple[str | None, str | None],
    kind: str = "connection",
) -> Joining:
    return Joining(
        qualified_name=f"Payments::Payments::{name}",
        kind="interface" if kind == "interface" else "connection",
        document="Bookshop/Payments.sysml",
        owner="Payments::Payments",
        ends=(None, None),
        not_in_graph=None,
        ports=ports,
    )


def facts(*joinings: Joining, ports: tuple[PortTyping, ...] = ()) -> ModelFacts:
    return ModelFacts((), frozenset(), joinings=joinings, ports=ports)


TYPED = (
    PortTyping("Payments::Checkout::gateway", CHARGE, True),
    PortTyping("Gateway::Gateway::charges", CHARGE, False),
    PortTyping("Payments::Payments::invoices", INVOICE, True),
    PortTyping("Billing::Billing::invoices", INVOICE, False),
)
USES, OFFERS = "Payments::Checkout::gateway", "Gateway::Gateway::charges"
USES_INVOICES, OFFERS_INVOICES = "Payments::Payments::invoices", "Billing::Billing::invoices"


def codes(*joinings: Joining, ports: tuple[PortTyping, ...] = TYPED) -> list[str]:
    return [p.code for p in connection_problems(facts(*joinings, ports=ports))]


def test_a_named_connection_from_the_port_that_uses_to_the_one_that_offers_passes() -> None:
    assert (
        codes(
            joining("charging", (USES, OFFERS)),
            joining("invoicing", (USES_INVOICES, OFFERS_INVOICES)),
        )
        == []
    )


def test_reversed_ends_are_refused() -> None:
    found = connection_problems(facts(joining("charging", (OFFERS, USES)), ports=TYPED))

    assert found == [
        Problem(
            "connection-unconjugated",
            "Payments::Payments::charging",
            found[0].message,
        )
    ]
    assert (
        "Swap its ends, so that it goes from Payments::Checkout::gateway to "
        "Gateway::Gateway::charges." in found[0].message
    )


def message(first: str, second: str, ports: tuple[PortTyping, ...] = TYPED) -> str:
    (found,) = connection_problems(facts(joining("c", (first, second)), ports=ports))
    return found.message


def test_ends_of_two_definitions_name_the_conjugate_of_the_offered_end() -> None:
    found = message(USES, OFFERS_INVOICES)

    assert "Payments::Checkout::gateway, must be typed `~Billing::InvoicePort`" in found
    assert "~Gateway::ChargePort`, to" not in found


def test_reversed_ends_of_two_definitions_name_the_offered_ends_and_say_swap() -> None:
    found = message(OFFERS_INVOICES, USES)

    assert "Payments::Checkout::gateway, must be typed `~Billing::InvoicePort`" in found
    assert "swap its ends" in found
    assert "~Billing::InvoicePort`, to" not in found


def test_two_offered_ends_name_the_conjugate_each_could_take() -> None:
    found = message(OFFERS, OFFERS_INVOICES)

    assert "Type Gateway::Gateway::charges by `~Billing::InvoicePort`" in found
    assert "type Billing::Billing::invoices by `~Gateway::ChargePort`" in found


def test_two_conjugated_ends_name_the_definition_each_could_offer() -> None:
    found = message(USES, USES_INVOICES)

    assert "Type Payments::Payments::invoices by `Gateway::ChargePort`" in found
    assert "type Payments::Checkout::gateway by `Billing::InvoicePort`" in found


def test_two_offered_ends_are_refused() -> None:
    typed = (*TYPED, PortTyping("Gateway::Other::charges", CHARGE, False))

    assert codes(joining("c", ("Gateway::Other::charges", OFFERS)), ports=typed) == [
        "connection-unconjugated"
    ]


def test_two_conjugated_ends_are_refused() -> None:
    typed = (*TYPED, PortTyping("Payments::Other::gateway", CHARGE, True))

    assert codes(joining("c", (USES, "Payments::Other::gateway")), ports=typed) == [
        "connection-unconjugated"
    ]


def test_ends_typed_by_two_definitions_are_refused() -> None:
    assert codes(joining("c", (USES, OFFERS_INVOICES))) == ["connection-unconjugated"]


def test_an_unnamed_connection_is_refused_at_its_positional_name() -> None:
    found = connection_problems(facts(joining("@3", (USES, OFFERS)), ports=TYPED))

    assert [(p.code, p.where) for p in found] == [("connection-unnamed", "Payments::Payments::@3")]


def test_an_unnamed_interface_usage_is_refused_too() -> None:
    assert codes(joining("@1", (None, None), "interface")) == ["connection-unnamed"]


def test_an_interface_usage_with_any_ends_is_not_judged_for_conjugation() -> None:
    assert codes(joining("link", (OFFERS, USES), "interface")) == []


def test_an_end_with_no_port_is_not_judged() -> None:
    assert codes(joining("c", (None, OFFERS))) == []
    assert codes(joining("c", (USES, None))) == []


def test_an_end_typed_by_a_librarys_port_definition_is_not_judged() -> None:
    # a library's port definition gives no PortTyping, so one end has no typing
    assert codes(joining("c", (OFFERS, "Library::Port::p")), ports=TYPED) == []
