"""The requirements turn's scaffolds and its refusal (`scaffolds.requirements`): a requirement's one
usage is written from the model; each `satisfy` and `verify` the turn's result names is written
with the usages that name its requirement and its part; and an entry of the result that names
what the model does not have, or a part it uses more than once, sends the turn back."""

from collections.abc import Mapping, Sequence

from mage_core.sysml import (
    AddRequirement,
    AddSatisfy,
    AddVerify,
    Case,
    ElementKind,
    ModelElement,
    ModelFacts,
    Satisfaction,
)
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.requirements import (
    requirement_usages,
    requirements_refusal,
    satisfies_scaffold,
    verifies_scaffold,
)

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
SYSTEM_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
BILLING_VERIFICATION = "Bookshop/BillingVerification.sysml"
PACKAGE = "BookshopRequirements"
PAID = "BookshopRequirements::PaidOrderIsInvoiced"
PAID_USAGE = "BookshopRequirements::paidOrderIsInvoiced"
REFUNDED = "BookshopRequirements::ChargeCanBeRefunded"
REFUNDED_USAGE = "BookshopRequirements::chargeCanBeRefunded"
NUMBERING = "BillingVerification::InvoiceNumbering"

# The toy's parts tree: the context uses the system, the system its two main parts, and Payments
# its piece Checkout (in place) and its piece Gateway (a file of its own).
PARTS: tuple[tuple[str, ElementKind, str], ...] = (
    ("Bookshop", "package", SYSTEM_FILE),
    ("Bookshop::Bookshop", "part def", SYSTEM_FILE),
    ("Bookshop::Bookshop::payments", "part", SYSTEM_FILE),
    ("Bookshop::Bookshop::billing", "part", SYSTEM_FILE),
    ("BookshopContext", "package", SYSTEM_FILE),
    ("BookshopContext::BookshopContext", "part def", SYSTEM_FILE),
    ("BookshopContext::BookshopContext::bookshop", "part", SYSTEM_FILE),
    ("Payments", "package", PAYMENTS_FILE),
    ("Payments::Payments", "part def", PAYMENTS_FILE),
    ("Payments::Checkout", "part def", PAYMENTS_FILE),
    ("Payments::Payments::checkout", "part", PAYMENTS_FILE),
    ("Billing", "package", "Bookshop/Billing.sysml"),
    ("Billing::Billing", "part def", "Bookshop/Billing.sysml"),
    ("Payments::ChargeOrder", "action def", PAYMENTS_FILE),
    (PACKAGE, "package", REQUIREMENTS_FILE),
    (PAID, "requirement def", REQUIREMENTS_FILE),
    (PAID_USAGE, "requirement", REQUIREMENTS_FILE),
    (REFUNDED, "requirement def", REQUIREMENTS_FILE),
    (REFUNDED_USAGE, "requirement", REQUIREMENTS_FILE),
    (NUMBERING, "verification def", BILLING_VERIFICATION),
    ("BookshopRequirements::PayForAnOrder", "use case def", REQUIREMENTS_FILE),
    ("BookshopRequirements::PayForAnOrder::requester", "part", REQUIREMENTS_FILE),
)
TYPES: tuple[tuple[str, str], ...] = (
    ("Bookshop::Bookshop::payments", "Payments::Payments"),
    ("Bookshop::Bookshop::billing", "Billing::Billing"),
    ("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop"),
    ("Payments::Payments::checkout", "Payments::Checkout"),
    (PAID_USAGE, PAID),
    (REFUNDED_USAGE, REFUNDED),
    # an actor is a part usage too, but in a use case, never a part definition
    ("BookshopRequirements::PayForAnOrder::requester", "Payments::Payments"),
)
CASES = (Case(NUMBERING, "verification", BILLING_VERIFICATION, "Billing::Billing", (), (), ()),)


def _element(name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(name, kind, document, None, None, (), ())


def _given(
    *,
    result: Mapping[str, object] | None = None,
    without: Sequence[str] = (),
    more: Sequence[tuple[str, ElementKind, str]] = (),
    types: Sequence[tuple[str, str]] = (),
    satisfactions: Sequence[Satisfaction] = (),
    cases: Sequence[Case] = CASES,
) -> ScaffoldInput:
    kept = [part for part in PARTS if part[0] not in without]
    elements = tuple(_element(name, kind, document) for name, kind, document in (*kept, *more))
    facts = ModelFacts(
        elements,
        frozenset(),
        references=tuple(
            (usage, typed) for usage, typed in (*TYPES, *types) if usage not in without
        ),
        cases=tuple(cases),
        satisfactions=tuple(satisfactions),
    )
    return ScaffoldInput(ROOT, facts, (), frozenset(), None, None, result or {})


def _satisfies(*pairs: tuple[str, str]) -> Mapping[str, object]:
    return {
        "summary": "s",
        "satisfies": [{"requirement": r, "by": by} for r, by in pairs],
        "verifies": [],
    }


def _verifies(*pairs: tuple[str, str]) -> Mapping[str, object]:
    return {
        "summary": "s",
        "satisfies": [],
        "verifies": [{"case": case, "requirement": r} for case, r in pairs],
    }


# --- a requirement's usage ----------------------------------------------------------------------


def test_a_requirement_definition_without_a_usage_gets_one_named_after_it() -> None:
    given = _given(without=[PAID_USAGE])

    assert requirement_usages(given) == (
        AddRequirement(REQUIREMENTS_FILE, PACKAGE, "paidOrderIsInvoiced", "PaidOrderIsInvoiced"),
    )


def test_a_requirement_definition_with_a_usage_gets_none() -> None:
    assert requirement_usages(_given()) == ()


def test_a_usage_takes_a_free_name_when_its_own_is_taken() -> None:
    given = _given(
        without=[PAID_USAGE], more=[("BookshopRequirements::paidOrderIsInvoiced", "other", "x")]
    )

    assert requirement_usages(given) == (
        AddRequirement(REQUIREMENTS_FILE, PACKAGE, "paidOrderIsInvoiced2", "PaidOrderIsInvoiced"),
    )


def test_a_requirement_definition_outside_the_requirements_file_gets_no_usage() -> None:
    given = _given(more=[("Payments::Refunds", "requirement def", PAYMENTS_FILE)])

    assert requirement_usages(given) == ()


# --- `satisfy` ----------------------------------------------------------------------------------


def test_a_satisfy_by_a_main_part_is_written_by_the_systems_usage_of_it() -> None:
    given = _given(result=_satisfies((REFUNDED, "Payments::Payments")))

    assert satisfies_scaffold(given) == (
        AddSatisfy(
            REQUIREMENTS_FILE, PACKAGE, "chargeCanBeRefunded", "Bookshop::Bookshop::payments"
        ),
    )


def test_a_satisfy_by_a_piece_is_written_by_its_parts_usage_of_it() -> None:
    given = _given(result=_satisfies((REFUNDED, "Payments::Checkout")))

    assert satisfies_scaffold(given) == (
        AddSatisfy(
            REQUIREMENTS_FILE, PACKAGE, "chargeCanBeRefunded", "Payments::Payments::checkout"
        ),
    )


def test_a_satisfy_by_the_system_is_written_by_the_contexts_usage_of_it() -> None:
    given = _given(result=_satisfies((PAID, "Bookshop::Bookshop")))

    assert satisfies_scaffold(given) == (
        AddSatisfy(
            REQUIREMENTS_FILE,
            PACKAGE,
            "paidOrderIsInvoiced",
            "BookshopContext::BookshopContext::bookshop",
        ),
    )


def test_a_satisfy_already_in_the_model_is_not_written_again() -> None:
    given = _given(
        result=_satisfies((REFUNDED, "Payments::Payments")),
        satisfactions=[Satisfaction(REFUNDED, "Payments::Payments", PACKAGE)],
    )

    assert satisfies_scaffold(given) == ()


def test_a_satisfy_named_twice_in_the_result_is_written_once() -> None:
    given = _given(
        result=_satisfies((REFUNDED, "Payments::Payments"), (REFUNDED, "Payments::Payments"))
    )

    assert len(satisfies_scaffold(given)) == 1


def test_no_satisfy_is_written_before_the_agent_has_answered() -> None:
    assert satisfies_scaffold(_given()) == ()


def test_a_satisfy_code_cannot_write_is_left_to_the_refusal() -> None:
    given = _given(
        result=_satisfies(
            ("BookshopRequirements::Nothing", "Payments::Payments"),
            (REFUNDED, "Payments::Nothing"),
            (REFUNDED, "Billing::Billing"),  # used by no part definition here (below)
        ),
        without=["Bookshop::Bookshop::billing"],
    )

    assert satisfies_scaffold(given) == ()


# --- `verify` -----------------------------------------------------------------------------------


def test_a_verify_is_written_into_the_cases_objective_by_the_requirements_usage() -> None:
    given = _given(result=_verifies((NUMBERING, PAID)))

    assert verifies_scaffold(given) == (AddVerify(BILLING_VERIFICATION, NUMBERING, PAID_USAGE),)


def test_a_verify_the_case_already_has_is_not_written_again() -> None:
    verified = Case(NUMBERING, "verification", BILLING_VERIFICATION, None, (), (PAID,), ())
    given = _given(result=_verifies((NUMBERING, PAID)), cases=[verified])

    assert verifies_scaffold(given) == ()


def test_a_verify_named_twice_in_the_result_is_written_once() -> None:
    given = _given(result=_verifies((NUMBERING, PAID), (NUMBERING, PAID)))

    assert len(verifies_scaffold(given)) == 1


def test_a_verify_code_cannot_write_is_left_to_the_refusal() -> None:
    given = _given(
        result=_verifies(
            ("BillingVerification::Nothing", PAID), (NUMBERING, "BookshopRequirements::Nothing")
        )
    )

    assert verifies_scaffold(given) == ()


# --- the refusal --------------------------------------------------------------------------------


def test_answers_code_can_write_are_not_refused() -> None:
    result = {
        "summary": "s",
        "satisfies": [
            {"requirement": PAID, "by": "Bookshop::Bookshop"},
            {"requirement": REFUNDED, "by": "Payments::Checkout"},
        ],
        "verifies": [{"case": NUMBERING, "requirement": PAID}],
    }

    assert requirements_refusal(_given(result=result)) == ()


def test_a_satisfy_of_no_requirement_definition_is_refused() -> None:
    given = _given(result=_satisfies(("BookshopRequirements::Nothing", "Payments::Payments")))

    (sentence,) = requirements_refusal(given)
    assert "BookshopRequirements::Nothing" in sentence
    assert "no requirement definition" in sentence
    assert "name the requirement definition by its qualified name" in sentence  # the way out


def test_a_verify_of_no_requirement_definition_is_refused() -> None:
    given = _given(result=_verifies((NUMBERING, PAID_USAGE)))

    (sentence,) = requirements_refusal(given)
    assert PAID_USAGE in sentence
    assert "no requirement definition" in sentence
    assert "name the requirement definition by its qualified name" in sentence  # the way out


def test_a_satisfy_by_no_part_definition_is_refused() -> None:
    given = _given(result=_satisfies((REFUNDED, "Bookshop::Bookshop::payments")))

    (sentence,) = requirements_refusal(given)
    assert "Bookshop::Bookshop::payments" in sentence
    assert "no part definition" in sentence
    assert "name the part definition by its qualified name" in sentence  # the way out


def test_a_satisfy_by_a_part_with_no_usage_is_refused() -> None:
    given = _given(
        result=_satisfies((REFUNDED, "Billing::Billing")), without=["Bookshop::Bookshop::billing"]
    )

    (sentence,) = requirements_refusal(given)
    assert "Billing::Billing" in sentence
    assert "no usage" in sentence
    assert "name the part above it, or one of its pieces" in sentence  # the way out


def test_a_satisfy_by_a_part_used_twice_is_refused_naming_both_usages() -> None:
    given = _given(
        result=_satisfies((REFUNDED, "Payments::Checkout")),
        more=[("Payments::Payments::checkout2", "part", PAYMENTS_FILE)],
        types=[("Payments::Payments::checkout2", "Payments::Checkout")],
    )

    (sentence,) = requirements_refusal(given)
    assert "Payments::Payments::checkout and Payments::Payments::checkout2" in sentence
    assert "the part above it" in sentence


def test_a_satisfy_the_model_already_holds_is_not_refused_for_a_part_used_twice() -> None:
    given = _given(
        result=_satisfies((REFUNDED, "Payments::Checkout")),
        more=[("Payments::Payments::checkout2", "part", PAYMENTS_FILE)],
        types=[("Payments::Payments::checkout2", "Payments::Checkout")],
        satisfactions=[Satisfaction(REFUNDED, "Payments::Checkout", PACKAGE)],
    )

    assert requirements_refusal(given) == ()
    assert satisfies_scaffold(given) == ()


def test_a_verify_the_case_already_has_is_not_refused() -> None:
    verified = Case(NUMBERING, "verification", BILLING_VERIFICATION, None, (), (PAID,), ())
    given = _given(result=_verifies((NUMBERING, PAID)), cases=[verified])

    assert requirements_refusal(given) == ()


def test_a_verify_by_no_verification_case_is_refused() -> None:
    given = _given(result=_verifies(("BookshopRequirements::PayForAnOrder", PAID)))

    (sentence,) = requirements_refusal(given)
    assert "BookshopRequirements::PayForAnOrder" in sentence
    assert "no verification case" in sentence
    assert "name a verification case by its qualified name" in sentence  # the way out


def test_an_answer_naming_a_requirement_without_one_usage_is_left_to_the_exact_checks() -> None:
    # `requirement-usage-missing` and `requirement-usage-repeated` say what is wrong in the model;
    # the entry is written once the requirement has its one usage
    no_usage = _given(
        result=_satisfies(("Payments::Refunds", "Payments::Payments")),
        more=[("Payments::Refunds", "requirement def", PAYMENTS_FILE)],
    )
    two_usages = _given(
        result=_satisfies((PAID, "Bookshop::Bookshop")),
        more=[("BookshopRequirements::paidOrderIsInvoiced2", "requirement", REQUIREMENTS_FILE)],
        types=[("BookshopRequirements::paidOrderIsInvoiced2", PAID)],
    )

    assert requirements_refusal(no_usage) == ()
    assert satisfies_scaffold(no_usage) == ()
    assert requirements_refusal(two_usages) == ()
    assert satisfies_scaffold(two_usages) == ()


def test_a_result_with_no_answers_refuses_nothing() -> None:
    assert requirements_refusal(_given(result={})) == ()
