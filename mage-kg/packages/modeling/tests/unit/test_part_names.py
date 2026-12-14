"""No part definition's short name is another's with an ending MAGE names a part's specification
files with (`mage_modeling.part_names`): the two parts' files would share a name once the checker
reads them together (`mtk-r1u.67`). The facts are built by hand."""

from mage_core.sysml import ElementKind, ModelElement, ModelFacts
from mage_modeling.part_names import ENDINGS, part_name_problems


def element(name: str, document: str, kind: ElementKind = "part def") -> ModelElement:
    return ModelElement(name, kind, document, f"{name}.", None, (), ())


def model(*elements: ModelElement) -> ModelFacts:
    return ModelFacts(elements=elements, libraries=frozenset())


SHOP = (
    element("Shop", "Shop.sysml", "package"),
    element("Shop::Shop", "Shop.sysml"),
    element("ShopContext", "Shop.sysml", "package"),
    element("ShopContext::Customer", "Shop.sysml"),
    element("Payments", "Shop/Payments.sysml", "package"),
    element("Payments::Payments", "Shop/Payments.sysml"),
    element("Payments::Checkout", "Shop/Payments.sysml"),
    element("Billing", "Shop/Billing.sysml", "package"),
    element("Billing::Billing", "Shop/Billing.sysml"),
)


def found(facts: ModelFacts, published: ModelFacts | None = None) -> list[tuple[str, str, str]]:
    return [(p.code, p.where, p.also or "") for p in part_name_problems(facts, published=published)]


def test_parts_whose_names_are_apart_pass() -> None:
    assert found(model(*SHOP)) == []


def test_the_endings_are_those_of_the_specification_files() -> None:
    assert ENDINGS == ("State", "System", "Fill", "Own", "OwnState", "OwnFill")


def test_a_piece_named_as_another_part_with_an_ending_is_found_at_the_piece() -> None:
    for ending in ENDINGS:
        facts = model(*SHOP, element(f"Payments::Billing{ending}", "Shop/Payments.sysml"))
        assert found(facts) == [
            ("part-name-collides", f"Payments::Billing{ending}", "Shop/Billing.sysml")
        ]


def test_a_system_named_as_a_part_with_an_ending_asks_to_rename_the_part() -> None:
    facts = model(
        element("PaymentsSystem", "PaymentsSystem.sysml", "package"),
        element("PaymentsSystem::PaymentsSystem", "PaymentsSystem.sysml"),
        element("Payments", "PaymentsSystem/Payments.sysml", "package"),
        element("Payments::Payments", "PaymentsSystem/Payments.sysml"),
    )
    (problem,) = part_name_problems(facts)
    assert (problem.code, problem.where, problem.also) == (
        "part-name-collides",
        "Payments::Payments",
        "PaymentsSystem.sysml",
    )
    assert problem.message == (
        "`PaymentsSystem` is `Payments` with `System` after it, and MAGE names the files of a "
        "part's specification with that ending, so the two parts' files would share a name: "
        "give `Payments` another name (the system's name stays, since its file and folder are "
        "named by it), and update its references."
    )


def test_a_piece_s_message_says_which_to_rename() -> None:
    facts = model(*SHOP, element("Payments::BillingFill", "Shop/Payments.sysml"))
    (problem,) = part_name_problems(facts)
    assert problem.message == (
        "`BillingFill` is `Billing` with `Fill` after it, and MAGE names the files of a part's "
        "specification with that ending, so the two parts' files would share a name: give "
        "`BillingFill` another name, and update its references."
    )


def test_an_outside_part_is_no_part_of_the_system() -> None:
    facts = model(*SHOP, element("ShopContext::BillingSystem", "Shop.sysml"))
    assert found(facts) == []


def test_only_part_definitions_count() -> None:
    facts = model(*SHOP, element("Payments::BillingState", "Shop/Payments.sysml", "port def"))
    assert found(facts) == []


def test_a_name_with_the_ending_as_published_asks_to_rename_the_new_one() -> None:
    piece = element("Payments::BillingState", "Shop/Payments.sysml")
    facts = model(*SHOP, piece)
    published = model(*(e for e in SHOP if not e.qualified_name.startswith("Billing")), piece)
    assert found(facts, published) == [
        ("part-name-collides", "Billing::Billing", "Shop/Payments.sysml")
    ]


def test_two_names_as_published_are_not_the_turn_s_to_change() -> None:
    facts = model(*SHOP, element("Payments::BillingState", "Shop/Payments.sysml"))
    assert found(facts, facts) == []
