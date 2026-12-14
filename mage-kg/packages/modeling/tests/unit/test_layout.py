"""The rules of where a model's packages and files lie (task g1.10a): which package each file may
hold, that a part's file holds its part's definition, what a verification file and the
requirements file may hold, and a stub package that stands in for the context's."""

import pytest
from mage_core.sysml import ElementKind, ModelElement, ModelFacts
from mage_modeling.layout import layout_problems

SYSTEM_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"
VERIFICATION_FILE = "Bookshop/PaymentsVerification.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"

FILES = frozenset(
    {
        "Mage.sysml",
        SYSTEM_FILE,
        BILLING_FILE,
        PAYMENTS_FILE,
        GATEWAY_FILE,
        VERIFICATION_FILE,
        REQUIREMENTS_FILE,
    }
)


def an_element(name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(name, kind, document, "Documented.", None, (), ())


def a_package(name: str, document: str, *members: tuple[str, ElementKind]) -> list[ModelElement]:
    """A package and its direct members, each `(short name, kind)`."""
    return [
        an_element(name, "package", document),
        *(an_element(f"{name}::{short}", kind, document) for short, kind in members),
    ]


def a_part_package(name: str, document: str) -> list[ModelElement]:
    return a_package(name, document, (name, "part def"))


def toy(*extra: ModelElement, references: tuple[tuple[str, str], ...] = ()) -> ModelFacts:
    """The toy's layout as the exact checks see it, with `extra` elements added."""
    elements = [
        *a_package(
            "Bookshop",
            SYSTEM_FILE,
            ("Bookshop", "part def"),
        ),
        an_element("Bookshop::Bookshop::billing", "part", SYSTEM_FILE),
        an_element("Bookshop::Bookshop::payments", "part", SYSTEM_FILE),
        *a_package("BookshopContext", SYSTEM_FILE, ("BookshopContext", "part def")),
        *a_part_package("Billing", BILLING_FILE),
        *a_part_package("Payments", PAYMENTS_FILE),
        an_element("Payments::Checkout", "part def", PAYMENTS_FILE),
        *a_part_package("Gateway", GATEWAY_FILE),
        *a_package(
            "PaymentsVerification", VERIFICATION_FILE, ("ChargingAndRefunding", "verification def")
        ),
        *a_package(
            "BookshopRequirements",
            REQUIREMENTS_FILE,
            ("Paid", "requirement def"),
            ("paid", "requirement"),
            ("PayForAnOrder", "use case def"),
        ),
        *extra,
    ]
    given = (
        ("Bookshop::Bookshop::billing", "Billing::Billing"),
        ("Bookshop::Bookshop::payments", "Payments::Payments"),
        *references,
    )
    return ModelFacts(tuple(elements), frozenset(), references=given)


def found(
    facts: ModelFacts, *, files: frozenset[str] = FILES, part: str | None = None
) -> list[tuple[str, str]]:
    return sorted((p.code, p.where) for p in layout_problems(facts, files, part))


def test_the_toys_layout_has_no_problem() -> None:
    assert found(toy()) == []


# package-misnamed


def test_an_extra_top_level_package_in_a_part_s_file_is_misnamed() -> None:
    facts = toy(an_element("Helpers", "package", BILLING_FILE))

    assert found(facts) == [("package-misnamed", "Helpers")]


def test_the_message_names_the_package_the_file_holds() -> None:
    [problem] = layout_problems(toy(an_element("Helpers", "package", BILLING_FILE)), FILES, None)

    assert "`Billing`" in problem.message
    assert "Bookshop/Billing.sysml" in problem.message


def test_an_extra_top_level_package_in_the_system_s_file_is_misnamed() -> None:
    facts = toy(an_element("Outside", "package", SYSTEM_FILE))

    assert found(facts) == [("package-misnamed", "Outside")]


def test_the_system_s_file_holds_the_system_and_its_context() -> None:
    # `Bookshop` and `BookshopContext` are in `toy()` and pass
    assert found(toy()) == []


def test_a_verification_file_holds_the_package_of_its_part() -> None:
    facts = toy(an_element("PaymentsVerifications", "package", VERIFICATION_FILE))

    assert found(facts) == [("package-misnamed", "PaymentsVerifications")]


def test_the_requirements_file_holds_the_system_s_requirements_package() -> None:
    facts = toy(an_element("Requirements", "package", REQUIREMENTS_FILE))

    assert found(facts) == [("package-misnamed", "Requirements")]


def test_the_root_s_verification_file_holds_the_system_s_verification_package() -> None:
    file = "Bookshop/BookshopVerification.sysml"
    right = toy(*a_package("BookshopVerification", file))
    wrong = toy(*a_package("Verification", file))

    assert found(right, files=FILES | {file}) == []
    assert found(wrong, files=FILES | {file}) == [("package-misnamed", "Verification")]


def test_the_views_file_holds_the_system_s_views_package() -> None:
    file = "Bookshop/Views.sysml"

    assert found(toy(*a_package("BookshopViews", file)), files=FILES | {file}) == []
    assert found(toy(*a_package("Views", file)), files=FILES | {file}) == [
        ("package-misnamed", "Views")
    ]


def test_the_specifications_file_holds_the_system_s_specifications_package_and_no_part() -> None:
    """The generated attachment of a part's specification (group 4) is a step file: its package is
    `<System>Specifications`, and it holds no part, so `definition-missing` leaves it alone."""
    file = "Bookshop/Specifications.sysml"
    spec = [
        *a_package("BookshopSpecifications", file, ("PaymentsSpecification", "verification def"))
    ]

    assert found(toy(*spec), files=FILES | {file}) == []
    assert found(toy(*a_package("Specifications", file)), files=FILES | {file}) == [
        ("package-misnamed", "Specifications")
    ]


def test_a_part_s_file_in_a_deeper_folder_holds_the_package_of_its_name() -> None:
    facts = toy(an_element("Gateways", "package", GATEWAY_FILE))

    assert found(facts) == [("package-misnamed", "Gateways")]


def test_a_file_with_no_package_has_no_misnamed_package() -> None:
    facts = toy(an_element("Orphan", "part def", "Bookshop/Orphan.sysml"))

    assert [c for c, _ in found(facts, files=FILES | {"Bookshop/Orphan.sysml"})] == [
        "definition-missing"
    ]


# the files that are no SysML, and the library


def test_the_files_of_a_specification_that_are_no_sysml_are_not_judged() -> None:
    files = FILES | {
        "Bookshop/PaymentsFill.tla",
        "Bookshop/Payments.cfg",
        "Bookshop/Specifications.trace.json",
        "Bookshop/Payments/Gateway.base.trace.json",
    }

    assert found(toy(), files=files) == []


def test_the_library_file_is_not_judged() -> None:
    facts = toy(
        an_element("Mage", "package", "Mage.sysml"), an_element("Odd", "package", "Mage.sysml")
    )

    assert found(facts) == []


def test_nothing_is_judged_while_the_model_has_no_one_system_file() -> None:
    facts = toy(an_element("Helpers", "package", BILLING_FILE))
    no_system = FILES - {SYSTEM_FILE}
    two_systems = FILES | {"Other.sysml"}

    assert found(facts, files=no_system) == []
    assert found(facts, files=two_systems) == []


# definition-missing


def test_a_part_s_file_with_only_its_package_has_no_definition() -> None:
    facts = toy(an_element("Orders", "package", "Bookshop/Orders.sysml"))

    assert found(facts, files=FILES | {"Bookshop/Orders.sysml"}) == [
        ("definition-missing", "Bookshop/Orders.sysml")
    ]


def test_a_part_s_file_whose_definition_has_another_name_has_no_definition() -> None:
    facts = toy(
        an_element("Orders", "package", "Bookshop/Orders.sysml"),
        an_element("Orders::Order", "part def", "Bookshop/Orders.sysml"),
    )

    assert found(facts, files=FILES | {"Bookshop/Orders.sysml"}) == [
        ("definition-missing", "Bookshop/Orders.sysml")
    ]


def test_a_part_s_file_whose_same_named_definition_is_no_part_has_no_definition() -> None:
    facts = toy(
        an_element("Orders", "package", "Bookshop/Orders.sysml"),
        an_element("Orders::Orders", "item def", "Bookshop/Orders.sysml"),
    )

    assert [c for c, _ in found(facts, files=FILES | {"Bookshop/Orders.sysml"})] == [
        "definition-missing"
    ]


def test_a_renamed_package_leaves_the_file_without_its_definition_too() -> None:
    elements = [e for e in toy().elements if e.document != BILLING_FILE]
    facts = ModelFacts(
        (*elements, *a_part_package("Billings", BILLING_FILE)),
        frozenset(),
        references=toy().references,
    )

    assert found(facts) == [
        ("definition-missing", "Bookshop/Billing.sysml"),
        ("package-misnamed", "Billings"),
    ]


def test_a_part_s_file_with_no_definition_is_not_judged_at_a_part_s_own_checks() -> None:
    """`_missing` reports a part whose definition is absent; this rule leaves it to it."""
    facts = toy(an_element("Orders", "package", "Bookshop/Orders.sysml"))

    assert found(facts, files=FILES | {"Bookshop/Orders.sysml"}, part="Payments::Payments") == []


def test_the_step_files_and_the_system_s_file_need_no_part_definition_of_their_name() -> None:
    # the toy has no `part def PaymentsVerification::PaymentsVerification`, nor `Requirements`
    assert [c for c, _ in found(toy()) if c == "definition-missing"] == []


def test_a_main_part_declared_in_the_system_s_own_file_is_refused_at_its_usage() -> None:
    facts = toy(
        an_element("Bookshop::Orders", "part def", SYSTEM_FILE),
        an_element("Bookshop::Bookshop::orders", "part", SYSTEM_FILE),
        references=(("Bookshop::Bookshop::orders", "Bookshop::Orders"),),
    )

    assert found(facts) == [("definition-missing", "Bookshop::Bookshop::orders")]


def test_a_main_part_typed_by_a_definition_in_another_part_s_file_is_refused() -> None:
    facts = toy(
        an_element("Bookshop::Bookshop::checkout", "part", SYSTEM_FILE),
        references=(("Bookshop::Bookshop::checkout", "Payments::Checkout"),),
    )

    assert found(facts) == [("definition-missing", "Bookshop::Bookshop::checkout")]


def test_a_main_part_declared_in_the_system_s_file_is_not_judged_at_a_part_s_own_checks() -> None:
    facts = toy(
        an_element("Bookshop::Orders", "part def", SYSTEM_FILE),
        an_element("Bookshop::Bookshop::orders", "part", SYSTEM_FILE),
        references=(("Bookshop::Bookshop::orders", "Bookshop::Orders"),),
    )

    assert found(facts, part="Payments::Payments") == []


def test_the_context_s_usages_and_a_part_s_own_usages_are_not_main_parts() -> None:
    facts = toy(
        an_element("BookshopContext::CardProvider", "part def", SYSTEM_FILE),
        an_element("BookshopContext::BookshopContext::cardProvider", "part", SYSTEM_FILE),
        an_element("Payments::Payments::checkout", "part", PAYMENTS_FILE),
        references=(
            ("BookshopContext::BookshopContext::cardProvider", "BookshopContext::CardProvider"),
            ("Payments::Payments::checkout", "Payments::Checkout"),
        ),
    )

    assert found(facts) == []


# member-misplaced


def test_an_action_definition_in_a_verification_package_is_misplaced() -> None:
    facts = toy(
        an_element("PaymentsVerification::Helper", "action def", VERIFICATION_FILE),
        an_element("PaymentsVerification::Helper::step", "action", VERIFICATION_FILE),
    )

    assert found(facts) == [("member-misplaced", "PaymentsVerification::Helper")]


def test_a_part_definition_in_a_verification_package_is_misplaced() -> None:
    facts = toy(an_element("PaymentsVerification::Thing", "part def", VERIFICATION_FILE))

    assert found(facts) == [("member-misplaced", "PaymentsVerification::Thing")]


def test_a_verification_definition_in_a_verification_package_passes() -> None:
    assert (
        found(toy(an_element("PaymentsVerification::More", "verification def", VERIFICATION_FILE)))
        == []
    )


def test_a_requirement_def_a_requirement_and_a_use_case_def_pass_in_the_requirements_package() -> (
    None
):
    # `toy()` has each of the three
    assert found(toy()) == []


def test_an_action_definition_in_the_requirements_package_is_misplaced() -> None:
    facts = toy(an_element("BookshopRequirements::Charge", "action def", REQUIREMENTS_FILE))

    assert found(facts) == [("member-misplaced", "BookshopRequirements::Charge")]


def test_an_action_definition_nested_in_a_use_case_is_misplaced() -> None:
    """No other rule says where it belongs: `action-unperformed` and `way-in-uncovered` are
    cleared by a `perform` and a use case, with the definition left where it is."""
    facts = toy(
        an_element("BookshopRequirements::PayForAnOrder::Charge", "action def", REQUIREMENTS_FILE)
    )

    assert found(facts) == [("member-misplaced", "BookshopRequirements::PayForAnOrder::Charge")]


def test_the_usages_nested_in_a_use_case_pass_in_the_requirements_package() -> None:
    facts = toy(
        an_element("BookshopRequirements::PayForAnOrder::requester", "part", REQUIREMENTS_FILE),
        an_element("BookshopRequirements::PayForAnOrder::charge", "action", REQUIREMENTS_FILE),
    )

    assert found(facts) == []


CASE_DEF = "PaymentsVerification::ChargingAndRefunding"


@pytest.mark.parametrize("kind", ["action def", "part def", "item def", "verification def"])
def test_a_definition_nested_in_a_verification_definition_is_misplaced(kind: ElementKind) -> None:
    """The same hole as in a use case: `action-unperformed` and `way-in-uncovered` are cleared by
    a `perform`, and nothing else looks inside a case."""
    facts = toy(an_element(f"{CASE_DEF}::Stray", kind, VERIFICATION_FILE))

    assert found(facts) == [("member-misplaced", f"{CASE_DEF}::Stray")]


def test_the_usages_nested_in_a_verification_definition_pass() -> None:
    facts = toy(
        an_element(f"{CASE_DEF}::subject", "part", VERIFICATION_FILE),
        an_element(f"{CASE_DEF}::step", "action", VERIFICATION_FILE),
    )

    assert found(facts) == []


@pytest.mark.parametrize("kind", ["requirement def", "use case def", "view def"])
def test_a_nested_definition_that_belongs_to_another_file_is_that_rules_to_refuse(
    kind: ElementKind,
) -> None:
    """`element-misplaced` already says which file a requirement, a use case or a view belongs
    in: it is refused once, by the rule that names the file."""
    facts = toy(an_element(f"{CASE_DEF}::Stray", kind, VERIFICATION_FILE))

    assert found(facts) == []


def test_a_part_s_own_package_is_not_judged_for_its_members() -> None:
    facts = toy(an_element("Payments::Helper", "action def", PAYMENTS_FILE))

    assert found(facts) == []


# library-misplaced


def test_an_empty_package_named_like_a_context_package_is_a_stub_of_it() -> None:
    facts = toy(
        an_element("BookshopContext::Requests", "package", SYSTEM_FILE),
        an_element("Payments::Requests", "package", PAYMENTS_FILE),
    )

    [problem] = layout_problems(facts, FILES, None)

    assert (problem.code, problem.where) == ("library-misplaced", "Payments::Requests")
    assert "BookshopContext::Requests" in problem.message


def test_an_empty_package_named_like_a_context_definition_is_not_a_stub() -> None:
    """Only packages count: `BookshopContext::CardProvider` is a part definition."""
    facts = toy(
        an_element("BookshopContext::CardProvider", "part def", SYSTEM_FILE),
        an_element("Payments::CardProvider", "package", PAYMENTS_FILE),
    )

    assert found(facts) == []


def test_an_empty_package_with_no_context_package_of_its_name_passes() -> None:
    assert found(toy(an_element("Payments::Requests", "package", PAYMENTS_FILE))) == []


def test_a_package_with_a_member_is_not_judged() -> None:
    facts = toy(
        an_element("BookshopContext::Requests", "package", SYSTEM_FILE),
        an_element("Payments::Requests", "package", PAYMENTS_FILE),
        an_element("Payments::Requests::Own", "item def", PAYMENTS_FILE),
    )

    assert found(facts) == []


def test_an_element_of_no_known_kind_passes_in_the_requirements_package() -> None:
    """A named `satisfy` is of no known kind: it is no member this rule refuses."""
    facts = toy(an_element("BookshopRequirements::paid", "other", REQUIREMENTS_FILE))

    assert found(facts) == []


def test_a_concern_is_no_member_of_the_requirements_package() -> None:
    """No pass writes a concern (`kind-not-allowed` refuses it everywhere), so the package that
    holds the requirements does not make room for one."""
    facts = toy(an_element("BookshopRequirements::FairCharges", "concern def", REQUIREMENTS_FILE))

    assert [(p.code, p.where) for p in layout_problems(facts, FILES, None)] == [
        ("member-misplaced", "BookshopRequirements::FairCharges")
    ]
