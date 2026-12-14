"""The rules over what an element is linked to: where a realization may lie."""

from typing import get_args

from mage_core.sysml import ElementKind, ModelElement, ModelFacts
from mage_modeling.links import link_problems

KEPT = frozenset(
    {"services/billing.py", "tests/test_billing.py", "tests/test_payments.py", "services/p.py"}
)
TESTS = frozenset({"tests/test_billing.py", "tests/test_payments.py"})


def facts(*elements: tuple[str, ElementKind, tuple[str, ...]]) -> ModelFacts:
    return ModelFacts(
        tuple(ModelElement(n, k, "Bookshop.sysml", "Doc.", None, r, ()) for n, k, r in elements),
        frozenset(),
    )


def problems(*elements: tuple[str, ElementKind, tuple[str, ...]]) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in link_problems(facts(*elements), KEPT, TESTS)]


def test_a_usage_with_a_realization_is_refused_and_its_definition_is_not():
    for kind in ("part", "port", "connection", "interface"):
        assert problems(("Billing::Billing::x", kind, ("services/billing.py",))) == [
            ("realization-on-usage", "Billing::Billing::x")
        ]
    assert problems(("Billing::Billing", "part def", ("services/billing.py",))) == []
    assert problems(("Billing::P", "port def", ("services/billing.py",))) == []


def test_a_realization_may_lie_on_a_definition_alone_whatever_else_the_element_is():
    for kind in get_args(ElementKind):
        found = problems(("Billing::Billing::x", kind, ("services/billing.py",)))
        if kind.endswith(" def"):
            assert found == [], kind
        else:
            assert found == [("realization-on-usage", "Billing::Billing::x")], kind


def test_a_non_case_realizing_only_test_files_is_refused():
    assert problems(("Billing::Billing", "part def", ("tests/test_billing.py",))) == [
        ("test-realized", "Billing::Billing")
    ]
    assert problems(("Billing::IssueInvoice", "action def", ("tests/test_payments.py",))) == [
        ("test-realized", "Billing::IssueInvoice")
    ]


def test_a_verification_def_may_realize_test_files():
    assert problems(("V::Case", "verification def", ("tests/test_billing.py",))) == []


def test_a_realization_reaching_code_and_tests_is_not_test_realized():
    assert problems(("Billing::Billing", "part def", ("**",))) == []


def test_a_pattern_that_matches_nothing_is_not_this_rules():
    assert problems(("Billing::Billing", "part def", ("nothing/**",))) == []
    assert problems(("Billing::Billing", "part def", ("../bad",))) == []


def test_a_context_service_with_a_realization_is_refused_at_the_definition():
    assert problems(
        ("Bookshop", "package", ()),
        ("BookshopContext", "package", ()),
        ("BookshopContext::CardProvider", "part def", ("services/p.py",)),
    ) == [("realization-outside", "BookshopContext::CardProvider")]


def test_a_context_usage_is_the_usage_rules_alone():
    assert problems(
        ("Bookshop", "package", ()),
        ("BookshopContext::BookshopContext::cardProvider", "part", ("services/p.py",)),
    ) == [("realization-on-usage", "BookshopContext::BookshopContext::cardProvider")]


def test_a_package_ending_in_context_with_no_system_beside_it_is_no_context():
    assert problems(("PaymentContext::X", "part def", ("services/p.py",))) == []


def test_an_element_with_no_realization_has_no_problem():
    assert problems(("Billing::Billing::x", "part", ()), ("Billing::Billing", "part def", ())) == []
