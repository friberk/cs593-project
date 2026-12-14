"""The rules of an import: no wildcard of a package of the model, and always private."""

from mage_core.sysml import Import, ModelFacts, TopMember
from mage_modeling.imports import import_problems
from mage_modeling.problems import Problem


def facts(*imports: Import) -> ModelFacts:
    return ModelFacts((), frozenset(), imports=imports)


def an_import(
    imported: str,
    *,
    wildcard: bool,
    visibility: str = "private",
    library: bool = False,
    owner: str = "Payments",
) -> Import:
    return Import(
        owner=owner,
        document="Bookshop/Payments.sysml",
        imported=imported,
        wildcard=wildcard,
        visibility=visibility,  # type: ignore[arg-type]
        library=library,
    )


def codes(*imports: Import) -> list[str]:
    return [p.code for p in import_problems(facts(*imports))]


def test_a_private_wildcard_of_a_package_of_the_model_is_refused() -> None:
    found = import_problems(facts(an_import("Billing", wildcard=True)))

    assert [(p.code, p.where) for p in found] == [("import-wildcard", "Payments")]
    assert "qualified names" in found[0].message


def test_a_private_wildcard_of_a_library_passes() -> None:
    assert codes(an_import("ScalarValues", wildcard=True, library=True)) == []


def test_a_private_import_of_one_element_passes() -> None:
    assert codes(an_import("Billing::Invoice", wildcard=False)) == []


def test_a_public_import_is_refused_even_of_a_library() -> None:
    found = import_problems(
        facts(an_import("ScalarValues", wildcard=True, visibility="public", library=True))
    )

    assert [(p.code, p.where) for p in found] == [("import-not-private", "Payments")]
    assert "private import" in found[0].message


def test_a_protected_import_of_one_element_is_refused() -> None:
    assert codes(an_import("Billing::Invoice", wildcard=False, visibility="protected")) == [
        "import-not-private"
    ]


def test_a_public_wildcard_of_a_package_of_the_model_is_both() -> None:
    assert sorted(codes(an_import("Billing", wildcard=True, visibility="public"))) == [
        "import-not-private",
        "import-wildcard",
    ]


def test_no_import_no_problem() -> None:
    assert import_problems(facts()) == []


def test_the_problem_is_a_problem() -> None:
    assert isinstance(import_problems(facts(an_import("Billing", wildcard=True)))[0], Problem)


def test_a_member_outside_every_package_is_refused_in_every_file_at_once() -> None:
    """OpenSysML names each unnamed member at a file's top by its place there, and cannot
    convert two at one place (a real run of 2026-11-30); the tool names one collision a round,
    MAGE's rule every such member at once."""
    tops = ModelFacts(
        (),
        frozenset(),
        top_members=(
            TopMember("Bookshop/Billing.sysml", 1, "import"),
            TopMember("Bookshop/Payments.sysml", 1, "import"),
            TopMember("Bookshop/Payments.sysml", 9, "metadata"),
        ),
    )

    found = import_problems(tops)

    assert [(p.code, p.where) for p in found] == [
        ("member-outside-package", "Bookshop/Billing.sysml:1"),
        ("member-outside-package", "Bookshop/Payments.sysml:1"),
        ("member-outside-package", "Bookshop/Payments.sysml:9"),
    ]
    assert found[0].message == (
        "Bookshop/Billing.sysml has an import at its top, outside every package: write it inside "
        "the file's package, `package Billing { … }`, as every example does. OpenSysML cannot "
        "tell two members with no name at the tops of two files apart."
    )
    assert "a metadata usage at its top" in found[2].message
