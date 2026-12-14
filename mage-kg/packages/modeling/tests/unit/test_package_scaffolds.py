from mage_core.sysml import AddPackage, ModelFacts, SysmlDocument
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.packages import requirements_package, verification_package

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
TESTS = frozenset({"tests/test_payments.py"})


def _given(
    part: PartRef,
    own_tests: frozenset[str] | None,
    files: tuple[str, ...] = ("Bookshop.sysml", "Bookshop/Payments.sysml"),
) -> ScaffoldInput:
    return ScaffoldInput(
        part,
        ModelFacts((), frozenset()),
        tuple(SysmlDocument(f, "") for f in files),
        frozenset(),
        own_tests,
        None,
        {},
    )


def test_a_part_with_its_own_test_files_and_no_file_gets_the_package() -> None:
    assert verification_package(_given(PAYMENTS, TESTS)) == (
        AddPackage("Bookshop/PaymentsVerification.sysml", "PaymentsVerification"),
    )


def test_a_part_with_no_test_files_of_its_own_gets_nothing() -> None:
    assert verification_package(_given(PAYMENTS, frozenset())) == ()


def test_a_turn_given_no_test_files_at_all_gets_nothing() -> None:
    assert verification_package(_given(PAYMENTS, None)) == ()


def test_an_existing_verification_file_gets_nothing() -> None:
    files = ("Bookshop.sysml", "Bookshop/PaymentsVerification.sysml")

    assert verification_package(_given(PAYMENTS, TESTS, files)) == ()


def test_the_roots_verification_file_is_named_for_the_system() -> None:
    assert verification_package(_given(ROOT, TESTS)) == (
        AddPackage("Bookshop/BookshopVerification.sysml", "BookshopVerification"),
    )


def test_the_requirements_package_is_created_when_the_file_is_missing() -> None:
    assert requirements_package(_given(ROOT, None)) == (
        AddPackage("Bookshop/Requirements.sysml", "BookshopRequirements"),
    )


def test_the_requirements_package_is_never_added_twice() -> None:
    files = ("Bookshop.sysml", "Bookshop/Requirements.sysml")

    assert requirements_package(_given(ROOT, None, files)) == ()
