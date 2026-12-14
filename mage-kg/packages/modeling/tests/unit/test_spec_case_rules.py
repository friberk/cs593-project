"""The model's own rules hold a specification's attachment: every way in covered by a specification
or stated as left out, the file the attachment lies in, its library, its cases, and the properties
no document states, kept as marked requirements (group 4, `cases` and `checks`).

Each rule is shown on a model that passes beside the one that fails. The models are facts built by
hand; a part's reading is the one the checker would give of its module.
"""

from dataclasses import replace

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import (
    Case,
    ElementKind,
    ModelElement,
    ModelFacts,
    NotSpecified,
    Perform,
    PropertyMark,
    Source,
    SpecificationMark,
    Step,
)
from mage_modeling.cases import is_step_file
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.specs import PartSpec, SpecInputs

SYSTEM_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
SPECIFICATIONS_FILE = "Bookshop/Specifications.sysml"
MODEL_FILES = frozenset(
    {"Mage.sysml", SYSTEM_FILE, PAYMENTS_FILE, BILLING_FILE, SPECIFICATIONS_FILE}
)
HELD = frozenset({"parts", "structure", "behavior", "specification", "verdicts"})

CHARGE = "Payments::ChargeOrder"
REFUND = "Payments::Refund"
INVOICE = "Billing::IssueInvoice"
PAYMENTS = "Payments::Payments"
BILLING = "Billing::Billing"
CASE = "BookshopSpecifications::BillingSpecification"
PROPERTY = "BookshopSpecifications::InvoicedOnce"


def an_element(qualified_name: str, kind: ElementKind, document: str) -> ModelElement:
    return ModelElement(qualified_name, kind, document, "Documented.", None, (), ())


def performs(performer: str, action: str) -> Perform:
    return Perform(performer, f"{performer}::{action.split('::')[-1]}", action, ())


ELEMENTS = (
    an_element("Bookshop::Bookshop", "part def", SYSTEM_FILE),
    an_element(PAYMENTS, "part def", PAYMENTS_FILE),
    an_element(BILLING, "part def", BILLING_FILE),
    an_element(CHARGE, "action def", PAYMENTS_FILE),
    an_element(REFUND, "action def", PAYMENTS_FILE),
    an_element(INVOICE, "action def", BILLING_FILE),
)
PERFORMS = (
    performs(PAYMENTS, CHARGE),
    performs(PAYMENTS, REFUND),
    performs(BILLING, INVOICE),
)
SPECIFIED = (
    SpecificationMark((CHARGE, REFUND), SPECIFICATIONS_FILE, "Bookshop/Payments.tla", "Payments"),
    SpecificationMark((INVOICE,), SPECIFICATIONS_FILE, "Bookshop/Billing.tla", "Billing"),
)
FACTS = ModelFacts(
    elements=ELEMENTS,
    libraries=frozenset(),
    performs=PERFORMS,
    specifications=SPECIFIED,
)


NO_FILL = SpecInputs((), CodeGraph((), ()), {}, {})
"""Specifications given, and no part has a Fill: what the runner gives from the specification
pass on when no part has one. `None` is a caller that did not say (rulings R34)."""


def a_model(
    facts: ModelFacts = FACTS,
    *,
    held: frozenset[str] = HELD,
    specifications: SpecInputs | None = NO_FILL,
) -> CheckInput:
    return CheckInput(
        problems=(),
        facts=facts,
        kept=frozenset(),
        code=frozenset(),
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=MODEL_FILES,
        held=held,
        specifications=specifications,
    )


def found(given: CheckInput, code: str) -> list[str]:
    return [p.where for p in exact_checks(given) if p.code == code]


def message_of(given: CheckInput, code: str) -> str:
    (message,) = [p.message for p in exact_checks(given) if p.code == code]
    return message


def an_operator(name: str) -> SpecOperator:
    return SpecOperator(name, 0, 1, frozenset(), frozenset(), frozenset())


def inputs(module: str, *operators: str) -> SpecInputs:
    """The specification of one part, whose module defines `operators`."""
    reading = SpecReading(module, (), (), (), tuple(an_operator(name) for name in operators))
    part = PartSpec(f"{module}::{module}", module, (), reading, (), ())
    return SpecInputs((part,), CodeGraph((), ()), {}, {})


# spec-missing


def test_the_attachment_of_every_way_in_passes():
    assert found(a_model(), "spec-missing") == []


def test_a_way_in_no_specification_is_about_is_missing_its_specification():
    uncovered = replace(
        FACTS, specifications=(replace(SPECIFIED[0], about=(CHARGE,)), SPECIFIED[1])
    )
    given = a_model(uncovered)

    assert found(given, "spec-missing") == [REFUND]
    message = message_of(given, "spec-missing")
    assert PAYMENTS in message
    assert "@Mage::NotSpecified" in message


def test_a_way_in_is_covered_by_the_specification_of_another_part():
    """A composition's mark is about the union of its leaves' ways in."""
    composed = replace(
        FACTS,
        specifications=(
            SpecificationMark(
                (CHARGE, REFUND, INVOICE), SPECIFICATIONS_FILE, "Bookshop/Payments.tla", "Payments"
            ),
        ),
    )
    assert found(a_model(composed), "spec-missing") == []


def test_a_part_stated_as_not_specified_is_missing_nothing():
    stated = NotSpecified((PAYMENTS,), "Nothing of it is worth a specification.")
    without = replace(FACTS, specifications=(SPECIFIED[1],))

    assert found(a_model(without), "spec-missing") == [CHARGE, REFUND]
    assert found(a_model(replace(without, not_specified=(stated,))), "spec-missing") == []


def test_a_statement_with_an_empty_reason_excuses_nothing():
    stated = NotSpecified((PAYMENTS,), " ")
    without = replace(FACTS, specifications=(SPECIFIED[1],), not_specified=(stated,))

    assert found(a_model(without), "spec-missing") == [CHARGE, REFUND]


def test_a_statement_for_one_part_does_not_excuse_the_ways_in_of_another():
    stated = NotSpecified((BILLING,), "Nothing of it is worth a specification.")
    without = replace(FACTS, specifications=(), not_specified=(stated,))

    assert found(a_model(without), "spec-missing") == [CHARGE, REFUND]


def test_no_way_in_is_missing_its_specification_before_the_verdicts_duty_holds():
    bare = replace(FACTS, specifications=())
    assert found(a_model(bare, held=HELD - {"verdicts"}), "spec-missing") == []
    assert found(a_model(bare), "spec-missing") == sorted([CHARGE, REFUND, INVOICE])


def test_no_statement_is_unneeded_before_the_verdicts_duty_holds():
    given = a_model(not_specified(PAYMENTS), held=HELD - {"verdicts"})
    assert found(given, "statement-unneeded") == []


def test_no_way_in_is_missing_its_specification_when_no_specifications_are_given():
    bare = replace(FACTS, specifications=())
    assert found(a_model(bare), "spec-missing") == [INVOICE, CHARGE, REFUND]
    assert found(a_model(bare, specifications=None), "spec-missing") == []


def test_no_statement_is_judged_unneeded_when_no_specifications_are_given():
    stated = replace(FACTS, not_specified=(NotSpecified((PAYMENTS,), "No reason needed."),))
    assert found(a_model(stated), "statement-unneeded") == [PAYMENTS]
    assert found(a_model(stated, specifications=None), "statement-unneeded") == []


def test_a_way_in_no_part_performs_needs_no_specification():
    unperformed = replace(FACTS, performs=PERFORMS[:2], specifications=SPECIFIED[:1])
    assert found(a_model(unperformed), "spec-missing") == []


# statement-unneeded for a NotSpecified


def not_specified(*about: str) -> ModelFacts:
    stated = NotSpecified(about, "Nothing of it is worth a specification.")
    return replace(FACTS, specifications=SPECIFIED[:1], not_specified=(stated,))


def test_a_part_stated_as_not_specified_that_performs_nothing_has_an_unneeded_statement():
    nothing = replace(
        not_specified(PAYMENTS), performs=(performs(BILLING, INVOICE),), specifications=()
    )
    assert found(a_model(nothing), "statement-unneeded") == [PAYMENTS]
    assert "@Mage::NotSpecified" in message_of(a_model(nothing), "statement-unneeded")


def test_a_part_stated_as_not_specified_whose_every_way_in_is_covered_has_an_unneeded_statement():
    assert found(a_model(not_specified(PAYMENTS)), "statement-unneeded") == [PAYMENTS]


def test_a_part_stated_as_not_specified_with_a_way_in_left_over_has_no_unneeded_statement():
    left = replace(not_specified(BILLING), specifications=SPECIFIED[:1])
    assert found(a_model(left), "statement-unneeded") == []


SYSTEM = "Bookshop::Bookshop"


def with_pieces(facts: ModelFacts) -> ModelFacts:
    """The system with its two pieces, Billing and Payments: a part that performs nothing."""
    usages = (f"{SYSTEM}::billing", BILLING), (f"{SYSTEM}::payments", PAYMENTS)
    return replace(
        facts,
        elements=(*facts.elements, *(an_element(u, "part", SYSTEM_FILE) for u, _ in usages)),
        references=(*facts.references, *usages),
    )


def test_a_part_with_pieces_stated_as_not_specified_and_specified_by_no_case_needs_its_statement():
    """The verdicts pass states why a composition the generator does not follow has no
    specification (rulings R31): no way in of its own is left over, and the statement is needed."""
    stated = replace(with_pieces(FACTS), not_specified=(NotSpecified((SYSTEM,), "Not followed."),))
    assert found(a_model(stated), "statement-unneeded") == []


def test_a_part_with_pieces_its_own_specification_case_attaches_has_an_unneeded_statement():
    case = Case(
        "BookshopSpecifications::BookshopSpecification",
        "verification",
        SPECIFICATIONS_FILE,
        SYSTEM,
        (),
        (),
        (),
    )
    attached = SpecificationMark(
        (case.qualified_name,), SPECIFICATIONS_FILE, "Bookshop/Bookshop.tla", "Bookshop"
    )
    stated = replace(
        with_pieces(FACTS),
        cases=(case,),
        specifications=(*SPECIFIED, attached),
        not_specified=(NotSpecified((SYSTEM,), "Not followed."),),
    )
    assert found(a_model(stated), "statement-unneeded") == [SYSTEM]
    assert "is specified" in message_of(a_model(stated), "statement-unneeded")


def test_a_boundary_call_left_out_is_no_statement_about_a_part():
    step = "Payments::ChargeOrder::askInvoice"
    assert found(a_model(not_specified(step)), "statement-unneeded") == []


# The file of the attachment


def a_case(document: str = SPECIFICATIONS_FILE) -> ModelFacts:
    case = Case(CASE, "verification", document, BILLING, (), (), ())
    elements = (*ELEMENTS, an_element(CASE, "verification def", document))
    return replace(FACTS, elements=elements, cases=(case,))


def test_the_specifications_file_holds_no_part():
    assert is_step_file("Bookshop/Specifications.sysml", "Bookshop")
    assert not is_step_file("Payments/Specifications.sysml", "Bookshop")


def test_a_specification_case_lies_in_the_specifications_file():
    assert found(a_model(a_case()), "element-misplaced") == []


def test_a_specification_case_elsewhere_is_misplaced():
    given = a_model(a_case(PAYMENTS_FILE))
    assert found(given, "element-misplaced") == [CASE]


def test_a_requirement_lies_in_the_specifications_file():
    elements = (*ELEMENTS, an_element(PROPERTY, "requirement def", SPECIFICATIONS_FILE))
    assert found(a_model(replace(FACTS, elements=elements)), "element-misplaced") == []


def test_a_use_case_in_the_specifications_file_is_misplaced():
    elements = (*ELEMENTS, an_element("X::Uses", "use case def", SPECIFICATIONS_FILE))
    assert found(a_model(replace(FACTS, elements=elements)), "element-misplaced") == ["X::Uses"]


# The library


def test_the_verification_methods_library_is_allowed_once_the_specification_duty_holds():
    facts = replace(FACTS, libraries=frozenset({"VerificationCases"}))
    assert found(a_model(facts), "library-not-allowed") == []
    assert found(a_model(facts, held=HELD - {"specification"}), "library-not-allowed") == [
        "VerificationCases"
    ]


# A specification case is backed by its specification


def test_a_case_with_a_specification_about_its_subjects_ways_in_is_backed():
    given = a_model(a_case(), specifications=None)
    assert found(replace(given, test_reach={}), "verification-unbacked") == []


def test_a_case_with_no_specification_and_no_test_file_is_unbacked():
    unmarked = replace(a_case(), specifications=())
    given = replace(a_model(unmarked), test_reach={})
    assert found(given, "verification-unbacked") == [CASE]


def test_a_specification_of_another_part_does_not_back_the_case():
    elsewhere = replace(a_case(), specifications=SPECIFIED[:1])
    given = replace(a_model(elsewhere), test_reach={})
    assert found(given, "verification-unbacked") == [CASE]


# The exemption of a marked property from source-missing


def a_property(*, marked: bool = True, operator: str = "InvoicedOnce") -> ModelFacts:
    mark = PropertyMark(PROPERTY, (PROPERTY,), "Billing", operator, "No document states it.")
    elements = (*ELEMENTS, an_element(PROPERTY, "requirement def", SPECIFICATIONS_FILE))
    return replace(FACTS, elements=elements, property_marks=(mark,) if marked else ())


def test_a_requirement_with_no_source_and_no_mark_is_missing_its_source():
    given = a_model(a_property(marked=False), specifications=inputs("Billing", "InvoicedOnce"))
    assert found(given, "source-missing") == [PROPERTY]


def test_a_marked_requirement_whose_module_defines_its_operator_needs_no_source():
    given = a_model(a_property(), specifications=inputs("Billing", "InvoicedOnce"))
    assert found(given, "source-missing") == []


def test_a_mark_whose_operator_the_module_does_not_define_exempts_nothing():
    given = a_model(a_property(), specifications=inputs("Billing", "SomethingElse"))
    assert found(given, "source-missing") == [PROPERTY]


def test_a_mark_whose_module_is_no_specified_part_exempts_nothing():
    given = a_model(a_property(), specifications=inputs("Payments", "InvoicedOnce"))
    assert found(given, "source-missing") == [PROPERTY]


def test_a_marked_property_is_not_exempt_when_no_specifications_are_given():
    """A caller that gives no specifications says nothing of the module the mark names, so the
    mark cannot be confirmed: the requirement is held to its sources like any other."""
    assert found(a_model(a_property(), specifications=None), "source-missing") == [PROPERTY]
    unmarked = a_model(a_property(marked=False), specifications=None)
    assert found(unmarked, "source-missing") == [PROPERTY]


def test_a_marked_requirement_is_still_held_to_the_sources_it_has():
    facts = a_property()
    twice = (Source("docs/a.md", "one"), Source("docs/a.md", "two"))
    facts = replace(
        facts,
        elements=tuple(
            replace(e, sources=twice) if e.qualified_name == PROPERTY else e for e in facts.elements
        ),
    )
    given = a_model(facts, specifications=inputs("Billing", "InvoicedOnce"))
    assert found(given, "source-missing") == [PROPERTY]


def test_a_composition_that_leaves_out_an_action_of_a_part_below_it_needs_its_statement():
    """Payments has a piece and performs its ways in itself, in a form the skeleton does not
    follow (rulings R40): the system's composition is specified from the leaves, and its
    statement says what it leaves out."""
    checkout = "Payments::Checkout"
    case = Case(
        "BookshopSpecifications::BookshopSpecification",
        "verification",
        SPECIFICATIONS_FILE,
        SYSTEM,
        (),
        (),
        (),
    )
    attached = SpecificationMark(
        (case.qualified_name,), SPECIFICATIONS_FILE, "Bookshop/Bookshop.tla", "Bookshop"
    )
    base = with_pieces(FACTS)
    stated = replace(
        base,
        elements=(
            *base.elements,
            an_element(checkout, "part def", PAYMENTS_FILE),
            an_element(f"{PAYMENTS}::checkout", "part", PAYMENTS_FILE),
        ),
        references=(*base.references, (f"{PAYMENTS}::checkout", checkout)),
        # a form the skeleton does not follow: Payments' own actions are left out (rulings R40)
        steps=(Step(CHARGE, "together", "fork", None, None),),
        cases=(case,),
        specifications=(*SPECIFIED, attached),
        not_specified=(NotSpecified((SYSTEM,), "It leaves out Payments' own actions."),),
    )

    assert found(a_model(stated), "statement-unneeded") == []
