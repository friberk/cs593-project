from mage_core.sysml import ModelElement, ModelFacts
from mage_modeling.scaffolds import free_name, lower_first


def _facts(*names: str) -> ModelFacts:
    return ModelFacts(
        tuple(ModelElement(name, "part", "Bookshop.sysml", None, None, (), ()) for name in names),
        frozenset(),
    )


def test_lower_first_lowers_only_the_first_letter() -> None:
    assert lower_first("Billing") == "billing"
    assert lower_first("InvoicePort") == "invoicePort"


def test_a_free_name_is_the_name_itself() -> None:
    facts = _facts("Bookshop::Bookshop::payments")

    assert free_name(facts, "Bookshop::Bookshop", "billing") == "billing"


def test_a_taken_name_is_numbered_from_two() -> None:
    facts = _facts("Bookshop::Bookshop::billing")

    assert free_name(facts, "Bookshop::Bookshop", "billing") == "billing2"


def test_a_name_taken_twice_is_numbered_three() -> None:
    facts = _facts("Bookshop::Bookshop::billing", "Bookshop::Bookshop::billing2")

    assert free_name(facts, "Bookshop::Bookshop", "billing") == "billing3"


def test_only_the_owners_direct_members_take_a_name() -> None:
    facts = _facts("Bookshop::Bookshop::payments::billing", "Other::Bookshop::billing")

    assert free_name(facts, "Bookshop::Bookshop", "billing") == "billing"


def test_a_name_the_batch_has_given_is_numbered_like_a_taken_one() -> None:
    facts = _facts("Bookshop::Bookshop::billing")

    assert free_name(facts, "Bookshop::Bookshop", "billing", {"billing2"}) == "billing3"
    assert free_name(facts, "Bookshop::Bookshop", "payments", {"payments"}) == "payments2"


def test_reserved_names_are_numbered_and_still_avoid_existing_and_planned_names() -> None:
    facts = _facts("Lantern::action2")

    assert free_name(facts, "Lantern", "action", {"action3"}) == "action4"
    assert free_name(facts, "Lantern", "state") == "state2"
    assert free_name(facts, "Lantern", "port") == "port2"


def test_sysml_names_are_case_sensitive_and_kerml_only_words_are_kept() -> None:
    for name in ("Action", "type", "namespace", "chains", "initial", "done"):
        assert free_name(_facts(), "Lantern", name) == name
