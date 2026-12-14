from collections.abc import Sequence

from mage_core.sysml import AddVerify, Case, ModelElement, ModelFacts, Source, SysmlDocument
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.verifies import quoted_verifies

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
BILLING_TEST = "tests/test_billing.py"
PAYMENTS_TEST = "tests/test_payments.py"
REQUIREMENTS = "Bookshop/Requirements.sysml"
BILLING_FILE = "Bookshop/BillingVerification.sysml"
PAYMENTS_FILE = "Bookshop/PaymentsVerification.sysml"
NUMBERING = "BillingVerification::InvoiceNumbering"
CHARGING = "PaymentsVerification::ChargingAndRefunding"
ALSO_NUMBERING = "PaymentsVerification::AlsoNumbering"


def _requirement(name: str, source_path: str) -> tuple[ModelElement, ModelElement, tuple[str, str]]:
    """A requirement definition quoted from `source_path`, its usage, and the usage's typing."""
    package, short = "BookshopRequirements", name[:1].upper() + name[1:]
    definition = ModelElement(
        f"{package}::{short}",
        "requirement def",
        REQUIREMENTS,
        None,
        None,
        (),
        (),
        (Source(source_path, "quoted"),),
    )
    usage = ModelElement(f"{package}::{name}", "requirement", REQUIREMENTS, None, None, (), ())
    return definition, usage, (usage.qualified_name, definition.qualified_name)


def _case(
    name: str, document: str, realizes: Sequence[str], verifies: Sequence[str] = ()
) -> tuple[ModelElement, Case]:
    element = ModelElement(name, "verification def", document, None, None, tuple(realizes), ())
    return element, Case(name, "verification", document, None, (), tuple(verifies), ())


def _given(
    requirements: Sequence[tuple[ModelElement, ModelElement, tuple[str, str]]],
    cases: Sequence[tuple[ModelElement, Case]],
    tests: Sequence[str] = (BILLING_TEST, PAYMENTS_TEST),
) -> ScaffoldInput:
    elements = [e for definition, usage, _ in requirements for e in (definition, usage)]
    elements += [element for element, _ in cases]
    facts = ModelFacts(
        tuple(elements),
        frozenset(),
        references=tuple(typing for _, _, typing in requirements),
        cases=tuple(case for _, case in cases),
    )
    return ScaffoldInput(
        ROOT, facts, (SysmlDocument(REQUIREMENTS, ""),), frozenset(tests), None, None, {}
    )


def test_a_test_quoted_requirement_gets_the_verify_on_the_case_realizing_its_test() -> None:
    given = _given(
        [_requirement("invoiceIsNumbered", BILLING_TEST)],
        [_case(NUMBERING, BILLING_FILE, [BILLING_TEST])],
    )

    assert quoted_verifies(given) == (
        AddVerify(BILLING_FILE, NUMBERING, "BookshopRequirements::invoiceIsNumbered"),
    )


def test_a_requirement_the_case_already_verifies_gets_none() -> None:
    given = _given(
        [_requirement("invoiceIsNumbered", BILLING_TEST)],
        [
            _case(
                NUMBERING, BILLING_FILE, [BILLING_TEST], ["BookshopRequirements::InvoiceIsNumbered"]
            )
        ],
    )

    assert quoted_verifies(given) == ()


def test_a_document_quoted_requirement_gets_none() -> None:
    given = _given(
        [_requirement("paidOrderIsInvoiced", "docs/requirements.md")],
        [_case(NUMBERING, BILLING_FILE, [BILLING_TEST])],
    )

    assert quoted_verifies(given) == ()


def test_a_test_realized_by_no_case_gets_none() -> None:
    given = _given(
        [_requirement("invoiceIsNumbered", BILLING_TEST)],
        [_case(CHARGING, PAYMENTS_FILE, [PAYMENTS_TEST])],
    )

    assert quoted_verifies(given) == ()


def test_a_test_realized_by_two_cases_gives_a_verify_on_each() -> None:
    given = _given(
        [_requirement("invoiceIsNumbered", BILLING_TEST)],
        [
            _case(NUMBERING, BILLING_FILE, [BILLING_TEST]),
            _case(ALSO_NUMBERING, PAYMENTS_FILE, ["tests/*.py"]),
        ],
    )

    assert quoted_verifies(given) == (
        AddVerify(BILLING_FILE, NUMBERING, "BookshopRequirements::invoiceIsNumbered"),
        AddVerify(PAYMENTS_FILE, ALSO_NUMBERING, "BookshopRequirements::invoiceIsNumbered"),
    )


def test_a_requirement_one_of_two_realizing_cases_verifies_gets_none() -> None:
    given = _given(
        [_requirement("invoiceIsNumbered", BILLING_TEST)],
        [
            _case(
                NUMBERING, BILLING_FILE, [BILLING_TEST], ["BookshopRequirements::InvoiceIsNumbered"]
            ),
            _case(ALSO_NUMBERING, PAYMENTS_FILE, ["tests/*.py"]),
        ],
    )

    assert quoted_verifies(given) == ()


def test_a_requirement_with_no_usage_or_two_gets_none() -> None:
    no_usage = _requirement("invoiceIsNumbered", BILLING_TEST)
    two_usages = _requirement("paidOrderIsInvoiced", BILLING_TEST)
    second = ModelElement(
        "BookshopRequirements::again", "requirement", REQUIREMENTS, None, None, (), ()
    )
    given = _given(
        [no_usage, two_usages],
        [_case(NUMBERING, BILLING_FILE, [BILLING_TEST])],
    )
    facts = given.facts
    given = ScaffoldInput(
        ROOT,
        ModelFacts(
            (*facts.elements, second),
            frozenset(),
            references=(
                *(r for r in facts.references if r[0] != no_usage[2][0]),
                ("BookshopRequirements::again", "BookshopRequirements::PaidOrderIsInvoiced"),
            ),
            cases=facts.cases,
        ),
        given.documents,
        given.tests,
        None,
        None,
        {},
    )

    assert quoted_verifies(given) == ()
