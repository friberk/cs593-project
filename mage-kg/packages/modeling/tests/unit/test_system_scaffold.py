from mage_core.sysml import (
    AddPackage,
    AddPart,
    AddPartDef,
    ModelElement,
    ModelFacts,
    SysmlDocument,
)
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.system import system_scaffold

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
FILE = "Bookshop.sysml"
CONTEXT_DOC = "Bookshop and the services outside it that it talks to."


def _element(name: str, kind: str, document: str = FILE) -> ModelElement:
    return ModelElement(name, kind, document, None, None, (), ())  # type: ignore[arg-type]


def _given(
    elements: tuple[ModelElement, ...],
    references: tuple[tuple[str, str], ...] = (),
    files: tuple[str, ...] = (FILE, "Bookshop/Billing.sysml", "Bookshop/Payments.sysml"),
) -> ScaffoldInput:
    facts = ModelFacts(elements, frozenset(), references=references)
    return ScaffoldInput(
        ROOT, facts, tuple(SysmlDocument(f, "") for f in files), frozenset(), None, None, {}
    )


SYSTEM = (
    _element("Bookshop", "package"),
    _element("Bookshop::Bookshop", "part def"),
    _element("Billing", "package", "Bookshop/Billing.sysml"),
    _element("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
    _element("Payments", "package", "Bookshop/Payments.sysml"),
    _element("Payments::Payments", "part def", "Bookshop/Payments.sysml"),
)
CONTEXT = (
    _element("BookshopContext", "package"),
    _element("BookshopContext::BookshopContext", "part def"),
    _element("BookshopContext::CardProvider", "part def"),
)


def test_a_main_part_without_a_usage_gets_one_named_and_typed() -> None:
    given = _given(SYSTEM + CONTEXT)

    edits = system_scaffold(given)

    assert edits[:2] == (
        AddPart(FILE, "Bookshop::Bookshop", "billing", "Billing::Billing"),
        AddPart(FILE, "Bookshop::Bookshop", "payments", "Payments::Payments"),
    )


def test_a_main_part_with_a_usage_under_any_name_gets_none() -> None:
    given = _given(
        SYSTEM + CONTEXT + (_element("Bookshop::Bookshop::ledger", "part"),),
        references=(("Bookshop::Bookshop::ledger", "Billing::Billing"),),
    )

    edits = system_scaffold(given)

    assert not [e for e in edits if isinstance(e, AddPart) and e.type == "Billing::Billing"]
    assert AddPart(FILE, "Bookshop::Bookshop", "payments", "Payments::Payments") in edits


def test_a_usage_deeper_down_does_not_count_as_the_parts_tree() -> None:
    given = _given(
        SYSTEM + CONTEXT + (_element("Bookshop::Bookshop::x::billing", "part"),),
        references=(("Bookshop::Bookshop::x::billing", "Billing::Billing"),),
    )

    edits = system_scaffold(given)

    assert AddPart(FILE, "Bookshop::Bookshop", "billing", "Billing::Billing") in edits


def test_a_missing_context_gives_the_package_the_definition_and_its_parts_in_order() -> None:
    given = _given(SYSTEM)

    edits = system_scaffold(given)

    assert edits[2:] == (
        AddPackage(FILE, "BookshopContext"),
        AddPartDef(FILE, "BookshopContext", "BookshopContext", CONTEXT_DOC),
        AddPart(FILE, "BookshopContext::BookshopContext", "bookshop", "Bookshop::Bookshop"),
    )


def test_an_existing_context_definition_gets_only_its_missing_parts() -> None:
    given = _given(
        SYSTEM + CONTEXT + (_element("BookshopContext::BookshopContext::bookshop", "part"),),
        references=(("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop"),),
    )

    edits = system_scaffold(given)

    assert edits[2:] == (
        AddPart(
            FILE,
            "BookshopContext::BookshopContext",
            "cardProvider",
            "CardProvider",
        ),
    )


def test_a_context_that_holds_everything_gets_nothing() -> None:
    given = _given(
        SYSTEM
        + CONTEXT
        + (
            _element("Bookshop::Bookshop::billing", "part"),
            _element("Bookshop::Bookshop::payments", "part"),
            _element("BookshopContext::BookshopContext::bookshop", "part"),
            _element("BookshopContext::BookshopContext::cardProvider", "part"),
        ),
        references=(
            ("Bookshop::Bookshop::billing", "Billing::Billing"),
            ("Bookshop::Bookshop::payments", "Payments::Payments"),
            ("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop"),
            ("BookshopContext::BookshopContext::cardProvider", "BookshopContext::CardProvider"),
        ),
    )

    assert system_scaffold(given) == ()


def test_a_taken_name_gets_a_number() -> None:
    given = _given(SYSTEM + CONTEXT + (_element("Bookshop::Bookshop::billing", "part"),))

    edits = system_scaffold(given)

    assert AddPart(FILE, "Bookshop::Bookshop", "billing2", "Billing::Billing") in edits


def test_no_system_file_gives_nothing() -> None:
    given = _given(SYSTEM, files=("Bookshop/Billing.sysml",))

    assert system_scaffold(given) == ()


def test_a_system_file_with_no_system_definition_gives_nothing() -> None:
    given = _given(tuple(e for e in SYSTEM if e.qualified_name != "Bookshop::Bookshop"))

    assert system_scaffold(given) == ()


def test_a_service_named_like_the_system_gets_a_name_of_its_own() -> None:
    given = _given(
        (
            *SYSTEM,
            _element("BookshopContext", "package"),
            _element("BookshopContext::Bookshop", "part def"),
        )
    )

    edits = system_scaffold(given)

    names = [
        e.name
        for e in edits
        if isinstance(e, AddPart) and e.owner == "BookshopContext::BookshopContext"
    ]
    assert names == ["bookshop", "bookshop2"]


def test_two_main_parts_whose_usages_would_be_named_alike_are_named_apart() -> None:
    given = _given(
        SYSTEM
        + CONTEXT
        + (
            _element("billing", "package", "Bookshop/billing.sysml"),
            _element("billing::billing", "part def", "Bookshop/billing.sysml"),
        ),
        files=(FILE, "Bookshop/Billing.sysml", "Bookshop/billing.sysml"),
    )

    edits = system_scaffold(given)

    names = [e.name for e in edits if isinstance(e, AddPart) and e.owner == "Bookshop::Bookshop"]
    assert sorted(names) == ["billing", "billing2"]
