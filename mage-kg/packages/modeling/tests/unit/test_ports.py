"""The form of a port definition: an item of a port is what arrives or leaves in one call, so no
two items of one direction have one type (rulings R39, point 2)."""

from mage_core.sysml import DirectedFeature, ModelElement, ModelFacts
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.ports import port_problems

PORT = "Billing::InvoicePort"
STRING = "ScalarValues::String"
REAL = "ScalarValues::Real"


def item(name: str, direction: str, type_: str | None, *, kind: str = "item") -> DirectedFeature:
    return DirectedFeature(PORT, name, direction, kind, type_)  # pyright: ignore[reportArgumentType]


def facts(*features: DirectedFeature) -> ModelFacts:
    definitions = (
        ModelElement(PORT, "port def", "Bookshop/Billing.sysml", "A port.", None, (), ()),
        ModelElement(
            "Billing::IssueInvoice", "action def", "Bookshop/Billing.sysml", None, None, (), ()
        ),
    )
    return ModelFacts(definitions, frozenset(), directed=features)


# The port definition of the toy's first real run (2026-11-29), as the real OpenSysML tool reads
# it: one scalar item for each argument of the call, two of them `String`.
THE_RUNS_PORT = (
    DirectedFeature(PORT, "currency", "in", "item", STRING),
    DirectedFeature(PORT, "invoice", "out", "item", "Billing::Invoice"),
    DirectedFeature(PORT, "orderId", "in", "item", STRING),
    DirectedFeature(PORT, "total", "in", "item", REAL),
    DirectedFeature("Billing::IssueInvoice", "invoices", "in", "port", PORT),
)


def test_the_runs_port_with_two_string_items_coming_in_is_refused() -> None:
    found = port_problems(facts(*THE_RUNS_PORT))

    assert [(p.code, p.where) for p in found] == [("items-share-a-type", PORT)]
    message = found[0].message
    assert "`currency` and `orderId`" in message
    assert "ScalarValues::String" in message
    assert "one call" in message
    assert "one item definition" in message
    assert "attributes" in message


def test_the_runs_port_is_refused_by_the_exact_checks() -> None:
    given = CheckInput(
        problems=(),
        facts=facts(*THE_RUNS_PORT),
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset(),
    )

    assert ("items-share-a-type", PORT) in [(p.code, p.where) for p in exact_checks(given)]


def test_one_item_of_each_type_in_each_direction_passes() -> None:
    assert (
        port_problems(
            facts(
                item("request", "in", "Billing::InvoiceRequest"),
                item("invoice", "out", "Billing::Invoice"),
                item("ok", "out", "ScalarValues::Boolean", kind="attribute"),
            )
        )
        == []
    )


def test_one_type_once_in_each_direction_passes() -> None:
    assert port_problems(facts(item("amount", "in", REAL), item("refunded", "out", REAL))) == []


def test_two_answers_of_one_type_going_out_are_refused() -> None:
    found = port_problems(
        facts(
            item("chargeResult", "out", "Gateway::ChargeResult"),
            item("refundResult", "out", "Gateway::ChargeResult"),
        )
    )

    assert [(p.code, p.where) for p in found] == [("items-share-a-type", PORT)]
    assert "its own item definition" in found[0].message


def test_an_inout_item_counts_both_ways() -> None:
    found = port_problems(facts(item("note", "inout", STRING), item("label", "out", STRING)))

    assert [p.code for p in found] == ["items-share-a-type"]


def test_two_attributes_of_one_type_in_one_direction_are_refused_as_items_are() -> None:
    found = port_problems(
        facts(item("ok", "out", "B", kind="attribute"), item("done", "out", "B", kind="attribute"))
    )

    assert [p.code for p in found] == ["items-share-a-type"]


def test_untyped_items_and_the_features_of_other_definitions_are_not_judged() -> None:
    assert (
        port_problems(
            facts(
                item("a", "in", None),
                item("b", "in", None),
                DirectedFeature("Billing::IssueInvoice", "x", "in", "item", STRING),
                DirectedFeature("Billing::IssueInvoice", "y", "in", "item", STRING),
            )
        )
        == []
    )


# --- what an earlier pass published is not this turn's (rulings R30, R34)


def test_a_port_definition_published_as_it_is_is_not_judged() -> None:
    model = facts(*THE_RUNS_PORT)

    assert port_problems(model, published=model) == []


def test_a_port_definition_the_turn_changed_is_judged() -> None:
    published = facts(*(f for f in THE_RUNS_PORT if f.name != "currency"))

    found = port_problems(facts(*THE_RUNS_PORT), published=published)

    assert [(p.code, p.where) for p in found] == [("items-share-a-type", PORT)]


def test_the_exact_checks_judge_only_what_the_turn_changed() -> None:
    model = facts(*THE_RUNS_PORT)
    given = CheckInput(
        problems=(),
        facts=model,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset(),
        published=model,
    )

    assert "items-share-a-type" not in [p.code for p in exact_checks(given)]
