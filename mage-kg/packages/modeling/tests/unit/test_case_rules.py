"""MAGE's exact checks over verification cases, use cases and cited requirements (requirements
and views design, sections 4.2 to 4.5), and whose a test file is.

Each rule is shown on a model that passes beside the one that fails. The models are facts built
by hand, as in `test_exact_checks.py`; one test reads the forms of steps 5 and 6 through
`FakeSysmlTool`, which `SysmlToolContract` holds to the real tool.
"""

from collections.abc import Mapping
from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, NodeObservation
from mage_core.sysml import (
    Case,
    ElementKind,
    ModelElement,
    ModelFacts,
    NoRequirements,
    NotAUseCase,
    NotVerifying,
    Perform,
    Satisfaction,
    Source,
    SpecificationMark,
)
from mage_core.testing.sysml import FakeSysmlTool, step_5
from mage_modeling.cases import (
    cited_files,
    part_files,
    reach_groups,
    reach_needed,
    unobserved_claims,
    whose_test,
)
from mage_modeling.checks import CheckInput, exact_checks

SYSTEM_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
VERIFICATION_FILE = "Bookshop/PaymentsVerification.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
VIEWS_FILE = "Bookshop/Views.sysml"
MODEL_FILES = frozenset(
    {
        "Mage.sysml",
        SYSTEM_FILE,
        PAYMENTS_FILE,
        BILLING_FILE,
        VERIFICATION_FILE,
        REQUIREMENTS_FILE,
        VIEWS_FILE,
    }
)

PAYMENTS_CODE = "services/payments/api.py"
BILLING_CODE = "services/billing.py"
PAYMENTS_TEST = "tests/test_payments.py"
BILLING_TEST = "tests/test_billing.py"
DOCUMENT = "docs/requirements.md"
CODE = frozenset({PAYMENTS_CODE, BILLING_CODE, PAYMENTS_TEST})
TESTS = frozenset({PAYMENTS_TEST})
KEPT = CODE | {DOCUMENT}
TEXT = "# Requirements\n\nAn order is\n   charged once, never twice.\n"
TEST_TEXT = (
    "def test_an_order_is_charged_once() -> None:\n"
    "    charged = charge_twice()\n"
    "    assert charged.count == 1\n"
    "    assert charged.receipt.sent\n"
)
OBSERVED = Source(PAYMENTS_TEST, "assert charged.count == 1")
GRAPH = CodeGraph(
    nodes=(
        GraphNode(
            "payments_test_fn",
            "test_an_order_is_charged_once()",
            "function",
            "python",
            PAYMENTS_TEST,
            1,
            end_line=4,
            observations=(
                NodeObservation(3, "assert", "assert charged.count == 1"),
                NodeObservation(4, "assert", "assert charged.receipt.sent"),
            ),
        ),
    ),
    relations=(),
)

CASE = "PaymentsVerification::ChargedOnceIsHeld"
REQUIREMENT = "BookshopRequirements::ChargedOnce"
USE_CASE = "BookshopRequirements::PayForOrder"
WAY_IN = "Payments::ChargeOrder"


def an_element(
    qualified_name: str,
    kind: ElementKind,
    document: str,
    *,
    realizations: tuple[str, ...] = (),
    sources: tuple[Source, ...] = (),
) -> ModelElement:
    return ModelElement(
        qualified_name, kind, document, "Documented.", None, realizations, (), sources
    )


ELEMENTS = (
    an_element("Bookshop::Bookshop", "part def", SYSTEM_FILE),
    an_element("Bookshop::Bookshop::payments", "part", SYSTEM_FILE),
    an_element("Bookshop::Bookshop::billing", "part", SYSTEM_FILE),
    an_element("BookshopContext::Customer", "part def", SYSTEM_FILE),
    an_element(
        "Payments::Payments", "part def", PAYMENTS_FILE, realizations=("services/payments/**",)
    ),
    an_element(WAY_IN, "action def", PAYMENTS_FILE),
    an_element("Billing::Billing", "part def", BILLING_FILE, realizations=(BILLING_CODE,)),
    an_element(
        CASE,
        "verification def",
        VERIFICATION_FILE,
        realizations=(PAYMENTS_TEST,),
        sources=(OBSERVED,),
    ),
    an_element(
        REQUIREMENT,
        "requirement def",
        REQUIREMENTS_FILE,
        sources=(Source(DOCUMENT, "An order is charged once,"),),
    ),
    an_element("BookshopRequirements::chargedOnce", "requirement", REQUIREMENTS_FILE),
    an_element(USE_CASE, "use case def", REQUIREMENTS_FILE),
    an_element("BookshopViews::requirements", "view", VIEWS_FILE),
)
VERIFIES = Case(
    CASE, "verification", VERIFICATION_FILE, "Payments::Payments", (), (REQUIREMENT,), ()
)
PAYS = Case(
    USE_CASE,
    "use case",
    REQUIREMENTS_FILE,
    "Bookshop::Bookshop",
    ("BookshopContext::Customer",),
    (),
    (WAY_IN,),
    "The order is charged.",
)
SATISFIED = Satisfaction(REQUIREMENT, "Payments::Payments", "Bookshop::Bookshop")
USAGES = (
    ("Bookshop::Bookshop::billing", "Billing::Billing"),
    ("Bookshop::Bookshop::payments", "Payments::Payments"),
    ("BookshopRequirements::chargedOnce", REQUIREMENT),
)  # the system's main parts are used, so the rules over pieces have nothing to say; the
# requirement has its one usage
FACTS = ModelFacts(
    elements=ELEMENTS,
    libraries=frozenset(),
    references=USAGES,
    cases=(PAYS, VERIFIES),
    satisfactions=(SATISFIED,),
    performs=(Perform("Payments::Payments", "Payments::Payments::chargeOrder", WAY_IN, ()),),
)  # the way in is performed by the part it arrives at, as in the toy


def a_model(
    facts: ModelFacts = FACTS,
    *,
    code: frozenset[str] = CODE,
    tests: frozenset[str] = TESTS,
    held: frozenset[str] = frozenset(
        {"parts", "structure", "behavior", "verification", "requirements", "views"}
    ),
    test_reach: Mapping[str, Mapping[str, int]] | None = None,
    texts: Mapping[str, str] | None = None,
    graph: CodeGraph | None = GRAPH,
    part: str | None = None,
) -> CheckInput:
    """The bookshop with a verification case of Payments' test, a cited requirement that the
    case verifies and Payments satisfies, and a use case of Payments' one way in: every rule of
    step 5 holds of it."""
    return CheckInput(
        problems=(),
        facts=facts,
        kept=KEPT | code,
        code=code,
        ids_before={},
        part=part,
        own_agent_pieces=frozenset(),
        model_files=MODEL_FILES,
        tests=tests,
        held=held,
        test_reach={PAYMENTS_TEST: {"Payments::Payments": 2}} if test_reach is None else test_reach,
        texts={DOCUMENT: TEXT, PAYMENTS_TEST: TEST_TEXT} if texts is None else texts,
        graph=graph,
    )


def found(given: CheckInput, code: str) -> list[str]:
    return [p.where for p in exact_checks(given) if p.code == code]


def message_of(given: CheckInput, code: str) -> str:
    (message,) = [p.message for p in exact_checks(given) if p.code == code]
    return message


def with_elements(*elements: ModelElement, facts: ModelFacts = FACTS) -> ModelFacts:
    return replace(facts, elements=(*facts.elements, *elements))


def moved(qualified_name: str, document: str) -> ModelFacts:
    return replace(
        FACTS,
        elements=tuple(
            replace(e, document=document) if e.qualified_name == qualified_name else e
            for e in FACTS.elements
        ),
    )


def test_the_bookshop_passes_every_rule_of_step_5():
    assert exact_checks(a_model()) == ()


# element-misplaced


@pytest.mark.parametrize(
    ("qualified_name", "elsewhere"),
    [
        (CASE, PAYMENTS_FILE),
        (CASE, "Bookshop/Payments/Verification.sysml"),
        (CASE, "Bookshop/Verification.sysml"),
        (REQUIREMENT, PAYMENTS_FILE),
        ("BookshopRequirements::chargedOnce", VERIFICATION_FILE),
        (USE_CASE, SYSTEM_FILE),
        ("BookshopViews::requirements", REQUIREMENTS_FILE),
    ],
)
def test_a_case_a_requirement_or_a_view_outside_the_file_of_its_step_is_misplaced(
    qualified_name: str, elsewhere: str
):
    assert found(a_model(), "element-misplaced") == []
    assert found(a_model(moved(qualified_name, elsewhere)), "element-misplaced") == [qualified_name]


def test_a_misplaced_element_is_told_the_file_it_belongs_in():
    message = message_of(a_model(moved(REQUIREMENT, PAYMENTS_FILE)), "element-misplaced")
    assert f"{REQUIREMENT}" in message
    assert "`Bookshop/Requirements.sysml`" in message
    assert "concern" not in message  # no pass writes one


@pytest.mark.parametrize("kind", ["viewpoint def", "view def"])
def test_a_viewpoint_lies_in_the_file_of_its_step_too(kind: ElementKind):
    placed = a_model(with_elements(an_element("A::Placed", kind, VIEWS_FILE)))
    misplaced = a_model(with_elements(an_element("A::Placed", kind, PAYMENTS_FILE)))

    assert found(placed, "element-misplaced") == []
    assert found(misplaced, "element-misplaced") == ["A::Placed"]


@pytest.mark.parametrize("document", [REQUIREMENTS_FILE, PAYMENTS_FILE])
def test_a_concern_has_no_file_of_its_step_for_no_pass_writes_one(document: str):
    # `kind-not-allowed` refuses it in every pass: it is never told a file to be moved to
    model = a_model(with_elements(an_element("A::Placed", "concern def", document)))

    assert found(model, "element-misplaced") == []
    assert found(model, "kind-not-allowed") == ["A::Placed"]


def test_an_element_is_misplaced_whatever_the_pass():
    given = replace(a_model(moved(CASE, PAYMENTS_FILE)), held=frozenset())
    assert found(given, "element-misplaced") == [CASE]


def test_no_element_is_misplaced_while_the_systems_file_cannot_be_told():
    given = replace(a_model(moved(CASE, PAYMENTS_FILE)), model_files=MODEL_FILES | {"Shop.sysml"})
    assert found(given, "element-misplaced") == []


# verification-unbacked


def with_case(case: Case) -> ModelFacts:
    return replace(FACTS, cases=(PAYS, case))


def test_a_verification_case_with_no_subject_is_unbacked():
    given = a_model(with_case(replace(VERIFIES, subject=None)))
    assert found(given, "verification-unbacked") == [CASE]
    assert "subject" in message_of(given, "verification-unbacked")


def realizing(*patterns: str) -> ModelFacts:
    return replace(
        FACTS,
        elements=tuple(
            replace(e, realizations=patterns) if e.qualified_name == CASE else e
            for e in FACTS.elements
        ),
    )


@pytest.mark.parametrize("patterns", [(), (PAYMENTS_CODE,)], ids=["none", "code alone"])
def test_a_verification_case_that_realizes_no_test_file_is_unbacked(patterns: tuple[str, ...]):
    given = a_model(realizing(*patterns))
    assert found(given, "verification-unbacked") == [CASE]
    assert "realizes no test file" in message_of(given, "verification-unbacked")


def test_a_test_file_with_no_relation_into_the_cases_subject_leaves_the_case_unbacked():
    elsewhere = a_model(test_reach={PAYMENTS_TEST: {"Billing::Billing": 3}})

    assert found(a_model(), "verification-unbacked") == []
    assert found(elsewhere, "verification-unbacked") == [CASE]
    message = message_of(elsewhere, "verification-unbacked")
    assert PAYMENTS_TEST in message
    assert "Payments::Payments" in message


def test_the_rules_over_tests_are_not_checked_without_the_reach_of_tests():
    given = replace(a_model(with_case(replace(VERIFIES, subject=None))), test_reach=None)
    assert found(given, "verification-unbacked") == []


# subject-not-reached-most

REFUNDS_CODE = "services/payments/refunds.py"
REFUNDS_TEST = "tests/test_refunds.py"
IN_PLACE = (
    an_element("Payments::Checkout", "part def", PAYMENTS_FILE, realizations=(PAYMENTS_CODE,)),
    an_element("Payments::Refunds", "part def", PAYMENTS_FILE, realizations=(REFUNDS_CODE,)),
)
"""Two pieces Payments models in place, in its own file: Checkout holds `api.py`, Refunds
`refunds.py`, and Payments both."""
ROOT_CASE = "BookshopVerification::Whole"
ROOT_FILE = "Bookshop/BookshopVerification.sysml"


def subject_of(
    subject: str,
    reach: Mapping[str, int],
    *,
    case: Case = VERIFIES,
    more: Mapping[str, Mapping[str, int]] | None = None,
    elements: tuple[ModelElement, ...] = (),
    facts: ModelFacts = FACTS,
) -> CheckInput:
    """The bookshop (`facts`) with the pieces in place, its case typed by `subject`, and Payments'
    test reaching each definition of `reach` (other test files' reach in `more`)."""
    facts = replace(
        with_elements(*IN_PLACE, *elements, facts=facts),
        cases=(PAYS, replace(case, subject=subject)),
    )
    tests = TESTS | frozenset(more or {})
    return a_model(
        facts,
        code=CODE | {REFUNDS_CODE} | tests,
        tests=tests,
        test_reach={PAYMENTS_TEST: reach, **(more or {})},
    )


def test_tests_that_reach_two_pieces_in_place_have_the_part_as_their_subject():
    reach = {"Payments::Payments": 3, "Payments::Checkout": 2, "Payments::Refunds": 1}

    assert found(subject_of("Payments::Payments", reach), "subject-not-reached-most") == []
    assert found(subject_of("Payments::Checkout", reach), "subject-not-reached-most") == [CASE]
    assert found(subject_of("Payments::Refunds", reach), "subject-not-reached-most") == [CASE]


def test_tests_whose_every_relation_lands_in_one_piece_have_that_piece_as_their_subject():
    reach = {"Payments::Payments": 2, "Payments::Checkout": 2}

    assert found(subject_of("Payments::Checkout", reach), "subject-not-reached-most") == []
    refused = subject_of("Payments::Payments", reach)
    assert found(refused, "subject-not-reached-most") == [CASE]
    assert message_of(refused, "subject-not-reached-most") == (
        f"The tests of {CASE} reach Payments::Checkout most: 2 relations with its 1 code file, "
        "and Payments::Payments 2 with its 2 (the most relations, then the fewest files): type "
        "the subject by Payments::Checkout."
    )


def test_a_subject_that_is_another_part_reached_by_the_tests_is_refused():
    reach = {"Payments::Payments": 3, "Payments::Checkout": 1, "Billing::Billing": 2}

    refused = subject_of("Billing::Billing", reach)
    assert found(refused, "verification-unbacked") == []  # the test does reach Billing
    assert found(refused, "subject-not-reached-most") == [CASE]
    assert message_of(refused, "subject-not-reached-most") == (
        f"The subject of {CASE} is typed by Billing::Billing, and the subject is your part, a "
        "piece modelled in place in its file, or the system at the system: here "
        "Payments::Checkout, Payments::Payments or Payments::Refunds. Its tests reach "
        "Payments::Payments most: type the subject by Payments::Payments."
    )
    assert found(subject_of("Payments::Payments", reach), "subject-not-reached-most") == []


def test_the_systems_case_has_the_systems_definition_as_its_subject():
    whole = an_element(ROOT_CASE, "verification def", ROOT_FILE, realizations=(PAYMENTS_TEST,))
    root = replace(VERIFIES, qualified_name=ROOT_CASE, document=ROOT_FILE)
    reach = {"Bookshop::Bookshop": 2, "Payments::Payments": 2, "Payments::Checkout": 2}

    by_system = subject_of("Bookshop::Bookshop", reach, case=root, elements=(whole,))
    by_part = subject_of("Payments::Payments", reach, case=root, elements=(whole,))
    assert found(by_system, "subject-not-reached-most") == []
    assert found(by_part, "subject-not-reached-most") == [ROOT_CASE]
    assert "the system at the system: here Bookshop::Bookshop" in message_of(
        by_part, "subject-not-reached-most"
    )


def test_the_reach_of_a_cases_test_files_is_summed():
    reach = {"Payments::Payments": 2, "Payments::Checkout": 2}
    more = {REFUNDS_TEST: {"Payments::Payments": 3, "Payments::Refunds": 3}}

    def typed(subject: str) -> CheckInput:
        return subject_of(subject, reach, more=more, facts=realizing(PAYMENTS_TEST, REFUNDS_TEST))

    # each file alone reaches one piece most; together they reach Payments most (5 against 3)
    assert found(typed("Payments::Payments"), "subject-not-reached-most") == []
    assert found(typed("Payments::Checkout"), "subject-not-reached-most") == [CASE]
    assert found(typed("Payments::Refunds"), "subject-not-reached-most") == [CASE]


def test_tests_that_reach_no_candidate_are_left_to_the_unbacked_case():
    given = subject_of("Payments::Payments", {"Billing::Billing": 3})

    assert found(given, "subject-not-reached-most") == []
    assert found(given, "verification-unbacked") == [CASE]


# a test file of the system's that the graph relates to no code (a test that asserts an HTTP
# response through a framework's dispatch, which the graph does not see)

HTTP_TEST = "tests/test_http.py"
HTTP_CASE = "BookshopVerification::RespondsOverHttp"
NOT_IN_GRAPH = "It asserts the responses of the web layer, which the framework dispatches to."
HTTP_TEXT = 'def test_the_home_page_answers() -> None:\n    assert get("/").status == 200\n'


def blind(
    *,
    subject: str = "Bookshop::Bookshop",
    document: str = ROOT_FILE,
    not_in_graph: str | None = None,
    reach: Mapping[str, int] | None = None,
    part: str | None = None,
) -> CheckInput:
    """The bookshop with one more test file, `tests/test_http.py`, realized by a case of the
    system's (by default) that says `not_in_graph`, and that the graph relates to no code at all
    (by default): the system's definition holds every code file, and it has no relation with it."""
    name = f"{document.removeprefix('Bookshop/').removesuffix('.sysml')}::RespondsOverHttp"
    case = Case(name, "verification", document, subject, (), (), (), not_in_graph=not_in_graph)
    facts = replace(
        with_elements(
            an_element(
                name,
                "verification def",
                document,
                realizations=(HTTP_TEST,),
                sources=(Source(HTTP_TEST, 'assert get("/").status == 200'),),
            )
        ),
        cases=(*FACTS.cases, case),
    )
    return a_model(
        facts,
        code=CODE | {HTTP_TEST},
        tests=TESTS | {HTTP_TEST},
        test_reach={
            PAYMENTS_TEST: {"Payments::Payments": 2, "Bookshop::Bookshop": 2},
            HTTP_TEST: {"Bookshop::Bookshop": 0} if reach is None else reach,
        },
        texts={DOCUMENT: TEXT, PAYMENTS_TEST: TEST_TEXT, HTTP_TEST: HTTP_TEXT},
        part=part,
    )


def test_a_systems_case_whose_test_reaches_no_code_is_unbacked_without_a_reason():
    assert found(blind(), "verification-unbacked") == [HTTP_CASE]
    assert found(blind(not_in_graph=""), "verification-unbacked") == [HTTP_CASE]
    assert found(blind(not_in_graph="  "), "verification-unbacked") == [HTTP_CASE]


def test_a_systems_case_whose_test_reaches_no_code_passes_once_it_says_why_the_graph_is_blind():
    assert exact_checks(blind(not_in_graph=NOT_IN_GRAPH)) == ()


def test_the_unbacked_systems_case_is_told_to_say_why_the_graph_does_not_see_its_test():
    message = message_of(blind(), "verification-unbacked")

    assert HTTP_TEST in message
    assert "no code" in message
    assert '@Mage::NotInGraph { reason = "..."; }' in message
    assert "@Mage::NotVerifying" in message  # for a test file that asserts nothing
    assert "type the subject by the part the test reaches" not in message  # there is none


def test_a_reason_does_not_back_a_systems_case_whose_test_reaches_code():
    # the test reaches the code of no part (code no part holds), so the system is its subject
    reached = blind(not_in_graph=NOT_IN_GRAPH, reach={"Bookshop::Bookshop": 1})

    assert found(reached, "verification-unbacked") == []
    assert found(reached, "statement-unneeded") == [HTTP_CASE]
    assert "reaches" in message_of(reached, "statement-unneeded")
    assert exact_checks(blind(reach={"Bookshop::Bookshop": 1})) == ()


def test_a_reason_does_not_back_a_parts_case_whose_test_reaches_none_of_its_code():
    parts = blind(
        subject="Payments::Payments",
        document=VERIFICATION_FILE,
        not_in_graph=NOT_IN_GRAPH,
        reach={"Payments::Payments": 0},
    )
    name = "PaymentsVerification::RespondsOverHttp"

    assert found(parts, "verification-unbacked") == [name]
    assert found(parts, "statement-unneeded") == [name]
    assert "the system's" in message_of(parts, "statement-unneeded")


def test_without_its_case_the_blind_test_is_untied_and_a_statement_unties_it():
    # what the checks accept: a statement that the file verifies nothing (the rubric refuses it
    # for a file that asserts something, so for such a file the case above is the answer)
    given = blind()
    no_case = FACTS  # the bookshop as it is, with no case of the HTTP test
    stated = replace(
        no_case, not_verifying=(NotVerifying("BookshopVerification", HTTP_TEST, "A stub."),)
    )

    assert found(replace(given, facts=no_case), "test-untied") == [HTTP_TEST]
    assert exact_checks(replace(given, facts=stated)) == ()


def test_a_reason_in_a_systems_case_is_not_judged_without_the_reach_of_tests():
    given = blind(not_in_graph=NOT_IN_GRAPH, reach={"Bookshop::Bookshop": 1})
    assert found(replace(given, test_reach=None), "statement-unneeded") == []


# test-untied

TWO_TESTS = CODE | {BILLING_TEST}
BOTH_REACH = {PAYMENTS_TEST: {"Payments::Payments": 2}, BILLING_TEST: {"Billing::Billing": 1}}


def with_two_tests(facts: ModelFacts = FACTS, **changes: object) -> CheckInput:
    given = a_model(facts, code=TWO_TESTS, tests=TESTS | {BILLING_TEST}, test_reach=BOTH_REACH)
    return replace(given, **changes)


def stating(*statements: NotVerifying) -> ModelFacts:
    return replace(FACTS, not_verifying=statements)


def test_a_test_file_no_verification_case_realizes_is_untied():
    assert found(a_model(), "test-untied") == []
    assert found(with_two_tests(), "test-untied") == [BILLING_TEST]
    assert "@Mage::NotVerifying" in message_of(with_two_tests(), "test-untied")


def test_a_reason_why_a_test_file_verifies_nothing_unties_it_and_an_empty_one_does_not():
    reasoned = stating(NotVerifying("PaymentsVerification", BILLING_TEST, "It is a stub."))
    empty = stating(NotVerifying("PaymentsVerification", BILLING_TEST, "  "))

    assert found(with_two_tests(reasoned), "test-untied") == []
    assert found(with_two_tests(empty), "test-untied") == [BILLING_TEST]


def test_in_a_parts_own_turn_only_its_own_test_files_must_be_tied():
    in_payments = with_two_tests(part="Payments::Payments")
    in_billing = with_two_tests(part="Billing::Billing")

    assert found(in_payments, "test-untied") == []
    assert found(in_billing, "test-untied") == [BILLING_TEST]


def test_the_root_ties_every_test_file():
    reaching_no_part = with_two_tests(test_reach={PAYMENTS_TEST: {"Payments::Payments": 2}})
    in_billing = replace(reaching_no_part, part="Billing::Billing")

    assert found(reaching_no_part, "test-untied") == [BILLING_TEST]
    assert found(in_billing, "test-untied") == []  # the root's, not Billing's


# test-answered-twice

OTHER_CASE = "PaymentsVerification::ChargedAgain"
SECOND = an_element(
    OTHER_CASE, "verification def", VERIFICATION_FILE, realizations=(PAYMENTS_TEST,)
)
SECOND_CASE = replace(VERIFIES, qualified_name=OTHER_CASE, verifies=())


def with_second_case(facts: ModelFacts = FACTS) -> ModelFacts:
    return replace(with_elements(SECOND, facts=facts), cases=(*facts.cases, SECOND_CASE))


def test_a_test_file_realized_by_two_cases_is_answered_twice():
    assert found(a_model(), "test-answered-twice") == []
    given = a_model(with_second_case())
    assert found(given, "test-answered-twice") == [PAYMENTS_TEST]
    assert CASE in message_of(given, "test-answered-twice")
    assert OTHER_CASE in message_of(given, "test-answered-twice")


def test_a_test_file_realized_by_a_case_and_stated_with_a_reason_is_answered_twice():
    def stated(reason: str) -> CheckInput:
        return a_model(
            replace(FACTS, not_verifying=(NotVerifying("Payments", PAYMENTS_TEST, reason),))
        )

    assert found(stated("It is a stub."), "test-answered-twice") == [PAYMENTS_TEST]
    assert "@Mage::NotVerifying" in message_of(stated("It is a stub."), "test-answered-twice")
    assert found(stated(" "), "test-answered-twice") == []  # an empty reason is no statement


def test_a_test_file_stated_with_a_reason_and_realized_by_no_case_is_answered_once():
    stated = stating(NotVerifying("PaymentsVerification", BILLING_TEST, "It is a stub."))

    assert found(with_two_tests(stated), "test-answered-twice") == []


def test_another_parts_test_answered_twice_is_not_reported_in_this_parts_turn():
    billing_case = replace(
        SECOND_CASE,
        qualified_name="BillingVerification::Twice",
        subject="Billing::Billing",
    )
    billing_element = an_element(
        billing_case.qualified_name,
        "verification def",
        VERIFICATION_FILE,
        realizations=(BILLING_TEST,),
    )
    billing_first = replace(billing_case, qualified_name="BillingVerification::Once", verifies=())
    billing_first_element = replace(billing_element, qualified_name=billing_first.qualified_name)
    facts = replace(
        with_elements(billing_element, billing_first_element),
        cases=(*FACTS.cases, billing_case, billing_first),
    )

    assert found(with_two_tests(facts), "test-answered-twice") == [BILLING_TEST]
    assert found(with_two_tests(facts, part="Payments::Payments"), "test-answered-twice") == []
    assert found(with_two_tests(facts, part="Billing::Billing"), "test-answered-twice") == [
        BILLING_TEST
    ]


def test_a_test_file_answered_twice_is_not_checked_unless_the_duty_of_verification_holds():
    given = a_model(with_second_case(), held=frozenset({"requirements"}))

    assert found(given, "test-answered-twice") == []


# verify-missing


def quoted_from(path: str, *, verified: bool, facts: ModelFacts = FACTS) -> ModelFacts:
    """The requirement quoted from `path`; Payments' case verifies it only when `verified`."""
    cases = tuple(
        replace(case, verifies=case.verifies if verified else ())
        if case.qualified_name == CASE
        else case
        for case in facts.cases
    )
    return replace(cited(Source(path, "test_charge"), facts=facts), cases=cases)


def test_a_requirement_quoted_from_a_test_its_case_verifies_passes():
    assert found(a_model(quoted_from(PAYMENTS_TEST, verified=True)), "verify-missing") == []


def test_a_requirement_quoted_from_a_test_its_case_does_not_verify_is_missing_its_verify():
    given = a_model(quoted_from(PAYMENTS_TEST, verified=False))

    assert found(given, "verify-missing") == [REQUIREMENT]
    message = message_of(given, "verify-missing")
    assert CASE in message
    assert PAYMENTS_TEST in message
    assert "verify" in message


def test_a_requirement_quoted_from_a_test_two_cases_realize_needs_one_of_them_to_verify_it():
    facts = with_second_case(quoted_from(PAYMENTS_TEST, verified=True))
    unverifying = with_second_case(quoted_from(PAYMENTS_TEST, verified=False))

    assert found(a_model(facts), "verify-missing") == []
    assert found(a_model(unverifying), "verify-missing") == [REQUIREMENT]


def test_a_requirement_quoted_from_a_test_no_case_realizes_is_left_to_the_untied_test():
    facts = quoted_from(PAYMENTS_TEST, verified=False, facts=realizing())

    assert found(a_model(facts), "verify-missing") == []


def test_a_requirement_quoted_from_a_document_needs_no_verify():
    assert found(a_model(quoted_from(DOCUMENT, verified=False)), "verify-missing") == []


def test_a_requirement_missing_its_verify_is_not_checked_unless_the_duty_of_requirements_holds():
    given = a_model(quoted_from(PAYMENTS_TEST, verified=False), held=frozenset({"verification"}))

    assert found(given, "verify-missing") == []


# way-in-uncovered

ISSUE = an_element("Billing::IssueInvoice", "action def", BILLING_FILE)


def test_a_way_in_that_is_a_step_of_no_use_case_is_uncovered():
    given = a_model(with_elements(ISSUE))

    assert found(a_model(), "way-in-uncovered") == []
    assert found(given, "way-in-uncovered") == ["Billing::IssueInvoice"]
    assert "@Mage::NotAUseCase" in message_of(given, "way-in-uncovered")


def test_a_reason_why_a_way_in_is_no_use_case_covers_it_and_an_empty_one_does_not():
    def stated(reason: str) -> CheckInput:
        statement = NotAUseCase("BookshopRequirements", "Billing::IssueInvoice", reason)
        return a_model(replace(with_elements(ISSUE), not_use_cases=(statement,)))

    assert found(stated("Only Payments calls it."), "way-in-uncovered") == []
    assert found(stated(""), "way-in-uncovered") == ["Billing::IssueInvoice"]


def test_with_no_duty_held_neither_test_files_nor_ways_in_are_checked():
    given = replace(with_two_tests(with_elements(ISSUE)), held=frozenset())

    assert found(given, "test-untied") == []
    assert found(given, "way-in-uncovered") == []


def test_each_duty_is_held_by_its_own_name():
    given = with_two_tests(with_elements(ISSUE))

    assert found(replace(given, held=frozenset({"verification"})), "way-in-uncovered") == []
    assert found(replace(given, held=frozenset({"requirements"})), "test-untied") == []


# actor-not-outside


@pytest.mark.parametrize("actor", ["Payments::Payments", "Bookshop::Bookshop", "Nowhere::Thing"])
def test_an_actor_typed_by_no_definition_of_the_systems_outside_is_not_outside(actor: str):
    given = a_model(replace(FACTS, cases=(replace(PAYS, actors=(actor,)), VERIFIES)))

    assert found(a_model(), "actor-not-outside") == []
    assert found(given, "actor-not-outside") == [USE_CASE]
    assert actor in message_of(given, "actor-not-outside")


@pytest.mark.parametrize(
    "context",
    ["BookshopContext::BookshopContext", "BookshopContext::Environment"],
    ids=["named context", "other name"],
)
def test_an_actor_typed_by_the_contexts_definition_is_refused_while_card_provider_passes(
    context: str,
):
    card_provider = "BookshopContext::CardProvider"
    usage = f"{context}::bookshop"
    base = replace(
        with_elements(
            an_element(card_provider, "part def", SYSTEM_FILE),
            an_element(context, "part def", SYSTEM_FILE),
            an_element(usage, "part", SYSTEM_FILE),
        ),
        references=(*USAGES, (usage, "Bookshop::Bookshop")),
    )
    by_provider = a_model(replace(base, cases=(replace(PAYS, actors=(card_provider,)), VERIFIES)))
    by_context = a_model(replace(base, cases=(replace(PAYS, actors=(context,)), VERIFIES)))

    assert exact_checks(by_provider) == ()
    assert found(by_context, "actor-not-outside") == [USE_CASE]
    message = message_of(by_context, "actor-not-outside")
    assert context in message
    assert "context" in message


def test_an_actor_typed_by_a_port_definition_in_the_systems_file_is_refused():
    port = "Bookshop::PaymentPort"
    card_provider = "BookshopContext::CardProvider"
    base = with_elements(
        an_element(port, "port def", SYSTEM_FILE),
        an_element(card_provider, "part def", SYSTEM_FILE),
    )
    by_provider = a_model(replace(base, cases=(replace(PAYS, actors=(card_provider,)), VERIFIES)))
    by_port = a_model(replace(base, cases=(replace(PAYS, actors=(port,)), VERIFIES)))

    assert exact_checks(by_provider) == ()
    assert found(by_port, "actor-not-outside") == [USE_CASE]
    message = message_of(by_port, "actor-not-outside")
    assert port in message
    assert "port def" in message
    assert "part definition" in message


def test_without_a_part_usage_typed_by_the_system_only_the_systems_definition_is_excluded():
    # Even a definition named BookshopContext (or specializing Bookshop::Bookshop) is no context
    # definition unless it has a part usage typed by Bookshop::Bookshop.
    named_context = "BookshopContext::BookshopContext"
    base = replace(
        with_elements(an_element(named_context, "part def", SYSTEM_FILE)),
        references=(*USAGES, (named_context, "Bookshop::Bookshop")),
    )
    by_named_context = a_model(
        replace(base, cases=(replace(PAYS, actors=(named_context,)), VERIFIES))
    )
    by_system = a_model(
        replace(base, cases=(replace(PAYS, actors=("Bookshop::Bookshop",)), VERIFIES))
    )

    assert exact_checks(by_named_context) == ()
    assert found(by_system, "actor-not-outside") == [USE_CASE]


# source-missing and quote-not-found


def cited(*sources: Source, facts: ModelFacts = FACTS) -> ModelFacts:
    return replace(
        facts,
        elements=tuple(
            replace(e, sources=sources) if e.qualified_name == REQUIREMENT else e
            for e in facts.elements
        ),
    )


@pytest.mark.parametrize(
    "sources",
    [
        (),
        (Source(DOCUMENT, "An order is charged once,"), Source(PAYMENTS_TEST, "test_charge")),
        (Source("docs/missing.md", "An order is charged once,"),),
    ],
    ids=["none", "two", "a file the index did not keep"],
)
def test_a_requirement_needs_one_source_in_a_kept_file(sources: tuple[Source, ...]):
    assert found(a_model(), "source-missing") == []
    assert found(a_model(cited(*sources)), "source-missing") == [REQUIREMENT]


def test_a_source_that_names_ordinary_code_is_refused_while_a_test_or_document_passes():
    quote = "An order is charged once,"
    from_code = a_model(
        cited(Source(BILLING_CODE, quote)), texts={BILLING_CODE: quote, PAYMENTS_TEST: TEST_TEXT}
    )
    from_test = replace(a_model(cited(OBSERVED)), kept=CODE)  # a line the test observes on
    from_document = a_model(
        cited(Source(DOCUMENT, quote)), texts={DOCUMENT: TEXT, PAYMENTS_TEST: TEST_TEXT}
    )
    from_readme = replace(
        a_model(cited(Source("README", quote)), texts={"README": quote, PAYMENTS_TEST: TEST_TEXT}),
        kept=CODE | {"README"},
    )

    assert exact_checks(from_document) == ()
    assert exact_checks(from_test) == ()
    assert exact_checks(from_readme) == ()
    assert found(from_code, "source-missing") == [REQUIREMENT]
    assert found(from_code, "quote-not-found") == []
    assert found(replace(from_code, texts=None), "source-missing") == [REQUIREMENT]
    message = message_of(from_code, "source-missing")
    assert BILLING_CODE in message
    assert "document or a test file" in message
    assert "never from other code" in message


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "LICENSE.txt",
        "requirements.txt",
        "deploy/requirements-dev.txt",
        "constraints.txt",
        ".gitignore",
        "gradle/wrapper/gradle-wrapper.jar",
        "favicon.png",
    ],
)
def test_a_source_that_names_a_kept_non_document_file_is_refused(path: str):
    quote = "some text"
    given = replace(
        a_model(cited(Source(path, quote)), texts={path: quote}),
        kept=KEPT | {path},
    )

    assert found(given, "source-missing") == [REQUIREMENT]
    assert found(given, "quote-not-found") == []
    assert found(replace(given, texts=None), "source-missing") == [REQUIREMENT]
    message = message_of(given, "source-missing")
    assert path in message
    assert "not a document or a test file" in message


@pytest.mark.parametrize(
    "quote",
    ["An order is charged once,", "  An order   is\tcharged once, ", "charged once, never twice."],
)
def test_a_quote_is_found_with_its_white_space_collapsed(quote: str):
    assert found(a_model(cited(Source(DOCUMENT, quote))), "quote-not-found") == []


@pytest.mark.parametrize("quote", ["An order is charged twice.", "", "   "])
def test_a_quote_that_is_empty_or_not_in_the_file_is_not_found(quote: str):
    assert found(a_model(cited(Source(DOCUMENT, quote))), "quote-not-found") == [REQUIREMENT]


def test_a_quote_of_a_file_that_could_not_be_read_is_not_found():
    given = a_model(texts={})
    assert found(given, "quote-not-found") == [REQUIREMENT]
    assert "could not read" in message_of(given, "quote-not-found")


def test_quotes_are_not_checked_without_the_texts():
    given = replace(a_model(cited(Source(DOCUMENT, "Never."))), texts=None)
    assert found(given, "quote-not-found") == []


# satisfy-unbacked


def satisfied_by(by: str) -> ModelFacts:
    return replace(FACTS, satisfactions=(Satisfaction(REQUIREMENT, by, "Bookshop::Bookshop"),))


def test_a_satisfy_by_a_part_that_holds_no_files_of_the_verifying_cases_subject_is_unbacked():
    given = a_model(satisfied_by("Billing::Billing"))

    assert found(a_model(), "satisfy-unbacked") == []
    assert found(given, "satisfy-unbacked") == [REQUIREMENT]
    message = message_of(given, "satisfy-unbacked")
    assert "Billing::Billing" in message
    assert CASE in message


def test_the_systems_own_definition_holds_every_file():
    assert found(a_model(satisfied_by("Bookshop::Bookshop")), "satisfy-unbacked") == []


def test_a_part_that_holds_the_subjects_files_may_satisfy_what_its_piece_is_tested_for():
    gateway = an_element(
        "Gateway::Gateway",
        "part def",
        "Bookshop/Payments/Gateway.sysml",
        realizations=(PAYMENTS_CODE,),
    )
    facts = replace(
        with_elements(gateway), cases=(PAYS, replace(VERIFIES, subject="Gateway::Gateway"))
    )
    by_gateway = a_model(facts, test_reach={PAYMENTS_TEST: {"Gateway::Gateway": 2}})

    assert found(by_gateway, "satisfy-unbacked") == []  # Payments holds Gateway's file
    unheld = replace(
        facts, satisfactions=(SATISFIED, Satisfaction(REQUIREMENT, "Billing::Billing", "X"))
    )
    assert found(replace(by_gateway, facts=unheld), "satisfy-unbacked") == [REQUIREMENT]


def test_a_satisfy_of_a_requirement_no_case_verifies_is_left_to_the_grader():
    unverified = replace(
        satisfied_by("Billing::Billing"), cases=(PAYS, replace(VERIFIES, verifies=()))
    )
    assert found(a_model(unverified), "satisfy-unbacked") == []


# statement-unneeded


def test_a_statement_that_a_file_verifies_nothing_must_name_a_test_file():
    unneeded = stating(NotVerifying("PaymentsVerification", BILLING_CODE, "It is code."))

    assert found(a_model(), "statement-unneeded") == []
    assert found(a_model(unneeded), "statement-unneeded") == ["PaymentsVerification"]


def test_a_statement_that_a_way_in_is_no_use_case_must_name_an_action_definition():
    unneeded = NotAUseCase("BookshopRequirements", "Billing::Billing", "It is a part.")

    assert found(a_model(replace(FACTS, not_use_cases=(unneeded,))), "statement-unneeded") == [
        "BookshopRequirements"
    ]


# the forms of steps 5 and 6, as the contract holds them to the real tool


async def test_the_contracts_model_of_steps_5_and_6_breaks_one_source_rule_and_refuses_a_concern():
    # the contract's model (shared with the tools' contract tests, so left as it is) declares
    # its three action definitions and no `perform`; Payments performs each, as a real model does
    facts = replace(
        await FakeSysmlTool().facts(step_5()),
        performs=tuple(
            Perform(
                "Payments::Payments",
                f"Payments::Payments::{name[0].lower()}{name[1:]}",
                f"Payments::{name}",
                (),
            )
            for name in ("ChargeOrder", "Refund", "Settle")
        ),
    )
    tests = frozenset({PAYMENTS_TEST, "tests/conftest.py"})
    code = tests | {PAYMENTS_CODE}
    given = CheckInput(
        problems=(),
        facts=facts,
        kept=code | {DOCUMENT},
        code=code,
        ids_before={},
        part=None,
        own_agent_pieces=frozenset(),
        model_files=frozenset(d.path for d in step_5()),
        tests=tests,
        held=frozenset({"parts", "structure", "behavior", "verification", "requirements", "views"}),
        test_reach={PAYMENTS_TEST: {"Payments::Payments": 1}, "tests/conftest.py": {}},
        texts={DOCUMENT: "An order is charged once. Refunds are recorded."},
    )

    assert [(p.code, p.where) for p in exact_checks(given)] == [
        # its case cites no line, and no test text is given: nothing is owed (`mtk-dq6.51`)
        ("kind-not-allowed", "BookshopRequirements::FairCharges"),  # a concern: no pass writes one
        ("member-misplaced", "BookshopRequirements::FairCharges"),  # nor is it a member there
        # the contract's model satisfies OrderIsPaid in a part definition, with no `by`
        ("satisfy-by-definition", "BookshopRequirements::OrderIsPaid"),
        ("source-missing", "BookshopRequirements::OrderIsPaid"),  # none
        ("source-missing", "BookshopRequirements::RefundIsRecorded"),  # two
    ]


# whose a test file is


def test_a_test_file_belongs_to_the_part_it_has_the_most_relations_with():
    files = {"Billing::Billing": frozenset({"a.py"}), "Payments::Payments": frozenset({"b.py"})}
    assert whose_test({"Billing::Billing": 1, "Payments::Payments": 3}, files) == (
        "Payments::Payments"
    )


def test_of_two_parts_with_as_many_relations_the_test_belongs_to_the_one_with_fewer_files():
    files = {
        "Payments::Payments": frozenset({"api.py", "gateway.py"}),
        "Gateway::Gateway": frozenset({"gateway.py"}),
    }
    assert whose_test({"Payments::Payments": 2, "Gateway::Gateway": 2}, files) == (
        "Gateway::Gateway"
    )


def test_of_two_parts_alike_in_relations_and_files_the_test_belongs_to_the_first_by_name():
    files = {"Billing::Billing": frozenset({"a.py"}), "Audit::Audit": frozenset({"b.py"})}
    assert whose_test({"Billing::Billing": 1, "Audit::Audit": 1}, files) == "Audit::Audit"


def test_a_test_file_that_reaches_no_part_belongs_to_the_root():
    files = {"Billing::Billing": frozenset({"a.py"})}
    assert whose_test({}, files) is None
    assert whose_test({"Billing::Billing": 0}, files) is None


def test_only_a_part_with_a_file_of_its_own_can_own_a_test_file():
    files = {"Payments::Payments": frozenset({"api.py"})}
    # Checkout, a piece declared in Payments' own file, is reached but owns nothing
    assert whose_test({"Payments::Checkout": 5, "Payments::Payments": 1}, files) == (
        "Payments::Payments"
    )


# What the runner reads for the rules


CHECKOUT = an_element(
    "Payments::Checkout", "part def", PAYMENTS_FILE, realizations=(PAYMENTS_CODE,)
)


def test_the_parts_that_can_own_a_test_file_are_those_with_a_file_of_their_own_and_code():
    facts = with_elements(CHECKOUT, an_element("Audit::Audit", "part def", "Bookshop/Audit.sysml"))

    assert part_files(facts, MODEL_FILES, CODE, TESTS) == {
        "Billing::Billing": frozenset({BILLING_CODE}),
        "Payments::Payments": frozenset({PAYMENTS_CODE}),  # its test file left out
    }  # not the system, nor Checkout (in Payments' file), nor Audit (no code file)


def test_the_reach_of_a_test_file_is_counted_against_the_parts_and_every_cases_subject():
    facts = replace(
        with_elements(CHECKOUT), cases=(PAYS, replace(VERIFIES, subject="Payments::Checkout"))
    )
    system_case = replace(VERIFIES, qualified_name="V::Whole", subject="Bookshop::Bookshop")

    assert reach_groups(facts, MODEL_FILES, CODE, TESTS) == {
        "Billing::Billing": frozenset({BILLING_CODE}),
        "Payments::Checkout": frozenset({PAYMENTS_CODE}),
        "Payments::Payments": frozenset({PAYMENTS_CODE}),
    }
    with_system = replace(facts, cases=(*facts.cases, system_case))
    assert reach_groups(with_system, MODEL_FILES, CODE, TESTS)["Bookshop::Bookshop"] == (
        CODE - TESTS  # the system's own definition holds every file
    )


def test_the_reach_of_a_test_file_is_counted_against_the_pieces_in_place_and_the_systems_case():
    facts = with_elements(*IN_PLACE)  # the case's subject is Payments
    code = CODE | {REFUNDS_CODE}

    assert reach_groups(facts, MODEL_FILES, code, TESTS) == {
        "Billing::Billing": frozenset({BILLING_CODE}),
        "Payments::Checkout": frozenset({PAYMENTS_CODE}),
        "Payments::Payments": frozenset({PAYMENTS_CODE, REFUNDS_CODE}),
        "Payments::Refunds": frozenset({REFUNDS_CODE}),
    }
    root = replace(VERIFIES, qualified_name=ROOT_CASE, document=ROOT_FILE, subject=None)
    with_root = replace(facts, cases=(*facts.cases, root))
    assert reach_groups(with_root, MODEL_FILES, code, TESTS)["Bookshop::Bookshop"] == code - TESTS


def test_the_reach_of_test_files_is_needed_once_a_case_exists_or_the_duty_holds():
    no_case = replace(FACTS, cases=(PAYS,))

    assert reach_needed(FACTS, frozenset())
    assert reach_needed(no_case, frozenset({"verification"}))
    assert not reach_needed(no_case, frozenset({"requirements", "structure"}))


def test_the_files_to_read_are_the_kept_files_a_requirements_or_a_cases_source_names():
    # a case cites the lines its test observes on (`mtk-dq6.51`), so its sources are read too
    other = an_element(
        "R::Other",
        "requirement def",
        REQUIREMENTS_FILE,
        sources=(Source(" README.md ", "x"), Source(".env", "x")),
    )
    sourced_case = an_element(
        "V::Cited", "verification def", VERIFICATION_FILE, sources=(Source("NOTES.md", "x"),)
    )

    assert cited_files(with_elements(other, sourced_case), KEPT | {"README.md", "NOTES.md"}) == (
        frozenset({DOCUMENT, "README.md", "NOTES.md", PAYMENTS_TEST})
    )


# use-case-unformed

PAYMENTS_PART = "Payments::Payments"
REFUND = an_element("Payments::Refund", "action def", PAYMENTS_FILE)


def with_use_case(**changes: object) -> CheckInput:
    return a_model(replace(FACTS, cases=(replace(PAYS, **changes), VERIFIES)))


def test_the_use_cases_of_the_bookshop_are_well_formed_each_on_its_own():
    refunding = replace(
        PAYS, qualified_name="BookshopRequirements::RefundACharge", steps=("Payments::Refund",)
    )
    facts = replace(with_elements(REFUND), cases=(PAYS, refunding, VERIFIES))

    assert found(a_model(facts), "use-case-unformed") == []


def test_a_use_case_whose_subject_is_a_parts_definition_is_unformed():
    given = with_use_case(subject=PAYMENTS_PART)

    assert found(given, "use-case-unformed") == [USE_CASE]
    message = message_of(given, "use-case-unformed")
    assert PAYMENTS_PART in message
    assert "Bookshop::Bookshop" in message


def test_a_use_case_with_no_subject_is_unformed():
    given = with_use_case(subject=None)

    assert found(given, "use-case-unformed") == [USE_CASE]
    assert "subject" in message_of(given, "use-case-unformed")


def test_a_use_case_with_no_actor_is_unformed():
    given = with_use_case(actors=())

    assert found(given, "use-case-unformed") == [USE_CASE]
    assert "actor" in message_of(given, "use-case-unformed")


@pytest.mark.parametrize("step", [PAYMENTS_PART, "Actions::Action", "Nowhere::Way"])
def test_a_use_case_with_a_step_that_is_no_action_definition_of_the_model_is_unformed(step: str):
    given = with_use_case(steps=(WAY_IN, step))

    assert found(given, "use-case-unformed") == [USE_CASE]
    message = message_of(given, "use-case-unformed")
    assert step in message
    assert "action def" in message


def test_a_use_case_with_several_faults_is_one_problem_that_names_each():
    given = with_use_case(subject=PAYMENTS_PART, actors=(), steps=(PAYMENTS_PART,))

    assert found(given, "use-case-unformed") == [USE_CASE]
    message = message_of(given, "use-case-unformed")
    assert "subject" in message
    assert "actor" in message
    assert "action def" in message


def test_a_verification_case_is_no_use_case_and_is_not_held_to_its_form():
    facts = replace(FACTS, cases=(PAYS, replace(VERIFIES, actors=(), steps=(PAYMENTS_PART,))))

    assert found(a_model(facts), "use-case-unformed") == []


def test_a_use_cases_subject_is_judged_only_once_the_system_has_a_name():
    nameless = replace(
        a_model(replace(FACTS, cases=(replace(PAYS, subject=PAYMENTS_PART), VERIFIES))),
        model_files=frozenset({"Mage.sysml"}),
    )
    subjectless = replace(
        a_model(replace(FACTS, cases=(replace(PAYS, subject=None), VERIFIES))),
        model_files=frozenset({"Mage.sysml"}),
    )

    assert found(nameless, "use-case-unformed") == []
    assert found(subjectless, "use-case-unformed") == [USE_CASE]


# requirement-has-members


def a_member(name: str, kind: ElementKind = "other") -> ModelElement:
    return an_element(f"{REQUIREMENT}::{name}", kind, REQUIREMENTS_FILE)


@pytest.mark.parametrize("kind", ["other", "attribute"])
def test_an_element_a_requirement_definition_owns_is_a_member_it_may_not_have(kind: ElementKind):
    given = a_model(with_elements(a_member("amount", kind)))

    assert found(a_model(), "requirement-has-members") == []
    assert found(given, "requirement-has-members") == [f"{REQUIREMENT}::amount"]
    assert REQUIREMENT in message_of(given, "requirement-has-members")


def test_each_member_of_a_requirement_definition_is_a_problem_of_its_own():
    given = a_model(with_elements(a_member("bookshop"), a_member("amount", "attribute")))

    assert found(given, "requirement-has-members") == [
        f"{REQUIREMENT}::amount",
        f"{REQUIREMENT}::bookshop",
    ]


def test_a_requirement_usage_a_definition_of_another_name_and_a_case_member_are_no_members():
    other = an_element(
        "BookshopRequirements::ChargedOnceMore", "requirement def", REQUIREMENTS_FILE
    )
    in_case = an_element(f"{CASE}::amount", "attribute", VERIFICATION_FILE)

    assert found(a_model(with_elements(other, in_case)), "requirement-has-members") == []


# requirement-usage-missing, requirement-usage-repeated


def untyped(usage: str) -> ModelFacts:
    return replace(FACTS, references=tuple(r for r in FACTS.references if r[0] != usage))


def test_a_requirement_of_the_requirements_file_with_no_usage_is_missing_one():
    given = a_model(untyped("BookshopRequirements::chargedOnce"))

    assert found(a_model(), "requirement-usage-missing") == []
    assert found(given, "requirement-usage-missing") == [REQUIREMENT]
    message = message_of(given, "requirement-usage-missing")
    assert "MAGE could not write" in message
    assert "directly in the package" in message


def test_a_missing_usage_is_a_duty_of_the_requirements_pass_only():
    given = a_model(untyped("BookshopRequirements::chargedOnce"), held=frozenset({"verification"}))

    assert found(given, "requirement-usage-missing") == []


def test_a_requirement_outside_the_requirements_file_is_only_misplaced():
    facts = replace(
        untyped("BookshopRequirements::chargedOnce"),
        elements=tuple(
            replace(e, document=PAYMENTS_FILE) if e.qualified_name == REQUIREMENT else e
            for e in FACTS.elements
        ),
    )

    assert found(a_model(facts), "requirement-usage-missing") == []
    assert found(a_model(facts), "element-misplaced") == [REQUIREMENT]


def test_a_second_usage_of_a_requirement_is_repeated():
    second = an_element("BookshopRequirements::chargedOnce2", "requirement", REQUIREMENTS_FILE)
    third = an_element("BookshopRequirements::alsoChargedOnce", "requirement", REQUIREMENTS_FILE)
    facts = replace(
        with_elements(second, third),
        references=(
            *FACTS.references,
            (second.qualified_name, REQUIREMENT),
            (third.qualified_name, REQUIREMENT),
        ),
    )
    given = a_model(facts)

    assert found(a_model(), "requirement-usage-repeated") == []
    # the first in name order is kept; each other one is the problem
    assert found(given, "requirement-usage-repeated") == [
        "BookshopRequirements::chargedOnce",
        "BookshopRequirements::chargedOnce2",
    ]
    assert all(
        "BookshopRequirements::alsoChargedOnce" in p.message and "one usage" in p.message
        for p in exact_checks(given)
        if p.code == "requirement-usage-repeated"
    )


# use-case-unformed: objectives and untyped steps, actor-not-outside: untyped actors


def test_a_use_case_with_no_objective_is_unformed():
    given = with_use_case(objective=None)

    assert found(given, "use-case-unformed") == [USE_CASE]
    assert "objective" in message_of(given, "use-case-unformed")


def test_a_use_case_whose_objective_has_no_doc_is_unformed():
    given = with_use_case(objective="")

    assert found(given, "use-case-unformed") == [USE_CASE]
    assert "doc" in message_of(given, "use-case-unformed")


def test_a_use_case_with_a_documented_objective_is_formed():
    assert found(with_use_case(objective="Whoever pays is invoiced."), "use-case-unformed") == []


def untyped_in_the_use_case(*names: str, kinds: tuple[ElementKind, ...]) -> CheckInput:
    members = tuple(
        an_element(f"{USE_CASE}::{name}", kind, REQUIREMENTS_FILE)
        for name, kind in zip(names, kinds, strict=True)
    )
    return with_use_case_in(with_elements(*members), untyped=names)


def with_use_case_in(facts: ModelFacts, **changes: object) -> CheckInput:
    return a_model(replace(facts, cases=(replace(PAYS, **changes), VERIFIES)))


def test_an_untyped_step_leaves_the_use_case_unformed():
    given = untyped_in_the_use_case("settle", kinds=("action",))

    assert found(given, "use-case-unformed") == [USE_CASE]
    assert "settle" in message_of(given, "use-case-unformed")
    assert found(given, "actor-not-outside") == []


def test_an_untyped_actor_is_not_outside_while_the_use_case_stays_formed():
    given = untyped_in_the_use_case("requester", kinds=("part",))

    assert found(given, "actor-not-outside") == [USE_CASE]
    message = message_of(given, "actor-not-outside")
    assert "requester" in message
    assert "type" in message
    assert found(given, "use-case-unformed") == []


def test_a_use_case_with_only_an_untyped_actor_is_not_also_told_it_has_no_actor():
    given = with_use_case_in(
        with_elements(an_element(f"{USE_CASE}::requester", "part", REQUIREMENTS_FILE)),
        actors=(),
        untyped=("requester",),
    )

    assert found(given, "actor-not-outside") == [USE_CASE]
    assert found(given, "use-case-unformed") == []


def test_an_untyped_member_of_a_verification_case_is_no_use_case_fault():
    facts = replace(FACTS, cases=(PAYS, replace(VERIFIES, untyped=("loose",))))

    assert found(a_model(facts), "use-case-unformed") == []
    assert found(a_model(facts), "actor-not-outside") == []


# verification-early

ONLY_VERIFICATION = frozenset({"verification"})
HELD_BOTH = frozenset({"verification", "requirements"})


def with_verification_case(held: frozenset[str], **changes: object) -> CheckInput:
    facts = replace(FACTS, cases=(PAYS, replace(VERIFIES, **changes)))
    return a_model(facts, held=held)


def test_a_verification_case_that_verifies_a_requirement_before_the_requirements_pass_is_early():
    given = with_verification_case(ONLY_VERIFICATION, objective=None)

    assert found(given, "verification-early") == [CASE]
    assert "requirements" in message_of(given, "verification-early")
    assert found(replace(given, held=HELD_BOTH), "verification-early") == []


def test_with_no_duty_held_no_verification_case_is_early():
    """No duty held: the caller did not say, so the rule of a duty does not run (R34)."""
    given = with_verification_case(frozenset(), objective=None)

    assert found(given, "verification-early") == []


def test_an_objective_with_no_doc_in_the_verification_pass_is_early_too():
    given = with_verification_case(ONLY_VERIFICATION, objective="", verifies=())

    assert found(given, "verification-early") == [CASE]
    assert found(replace(given, held=HELD_BOTH), "verification-early") == []


def test_a_verification_case_with_neither_objective_nor_verify_is_not_early():
    given = with_verification_case(ONLY_VERIFICATION, objective=None, verifies=())

    assert found(given, "verification-early") == []


def test_a_use_case_with_an_objective_is_never_early():
    given = with_verification_case(ONLY_VERIFICATION, objective=None, verifies=())

    assert PAYS.objective
    assert found(given, "verification-early") == []


# satisfy-by-definition


def test_a_satisfy_by_a_part_definition_is_refused_at_the_requirement():
    facts = replace(
        FACTS,
        satisfactions=(replace(SATISFIED, by="Payments::Payments", by_definition=True),),
    )
    given = a_model(facts)

    assert found(a_model(), "satisfy-by-definition") == []
    assert found(given, "satisfy-by-definition") == [REQUIREMENT]
    assert "Payments::Payments" in message_of(given, "satisfy-by-definition")


def test_a_satisfy_by_a_part_usage_passes():
    assert found(a_model(replace(FACTS, satisfactions=(SATISFIED,))), "satisfy-by-definition") == []


# document-unaccounted and @Mage::NoRequirements (ruling R43, point 3)

README = "README.md"


def with_documents(
    *extra: str,
    statements: tuple[NoRequirements, ...] = (),
    held: frozenset[str] = HELD_BOTH,
) -> CheckInput:
    facts = replace(FACTS, no_requirements=statements)
    return replace(a_model(facts, held=held), kept=KEPT | set(extra))


def test_a_document_with_no_requirement_and_no_reason_is_unaccounted():
    given = with_documents(README)

    assert found(a_model(), "document-unaccounted") == []
    assert found(given, "document-unaccounted") == [README]
    message = message_of(given, "document-unaccounted")
    assert "@Mage::NoRequirements" in message
    assert README in message


def test_a_no_requirements_statement_with_a_reason_clears_it_and_an_empty_one_does_not():
    reasoned = with_documents(
        README,
        statements=(NoRequirements("BookshopRequirements", README, "Overview only."),),
    )
    empty = with_documents(
        README,
        statements=(NoRequirements("BookshopRequirements", README, ""),),
    )
    blank = with_documents(
        README,
        statements=(NoRequirements("BookshopRequirements", README, "   "),),
    )

    assert found(reasoned, "document-unaccounted") == []
    assert found(empty, "document-unaccounted") == [README]
    assert found(blank, "document-unaccounted") == [README]


def test_a_no_requirements_statement_for_a_cited_document_or_non_document_is_unneeded():
    on_cited = with_documents(
        statements=(NoRequirements("BookshopRequirements", DOCUMENT, "Already cited."),),
    )
    on_code = with_documents(
        statements=(NoRequirements("BookshopRequirements", BILLING_CODE, "It is code."),),
    )
    on_licence = with_documents(
        "LICENSE",
        statements=(NoRequirements("BookshopRequirements", "LICENSE", "A licence."),),
    )

    assert found(on_cited, "statement-unneeded") == ["BookshopRequirements"]
    assert "already cites" in message_of(on_cited, "statement-unneeded")
    assert found(on_code, "statement-unneeded") == ["BookshopRequirements"]
    assert found(on_licence, "statement-unneeded") == ["BookshopRequirements"]


def test_non_documents_are_not_required_to_be_accounted_for():
    given = with_documents("LICENSE", "requirements.txt", "Dockerfile")

    assert found(given, "document-unaccounted") == []


def test_document_unaccounted_is_a_duty_of_the_requirements_pass_only():
    before = with_documents(README, held=ONLY_VERIFICATION)
    empty_held = with_documents(README, held=frozenset())

    assert found(before, "document-unaccounted") == []
    assert found(empty_held, "document-unaccounted") == []


def test_documents_beyond_the_turns_cap_are_not_required():
    many = tuple(f"docs/doc_{n:03d}.md" for n in range(205))
    # DOCUMENT ("docs/requirements.md") sorts after docs/doc_199.md; first 200 are doc_000..doc_199
    given = with_documents(*many)
    unaccounted = found(given, "document-unaccounted")

    assert len(unaccounted) == 200
    assert "docs/doc_200.md" not in unaccounted


# A claim rests on an observation a test makes (`mtk-dq6.51`): a case cites one, and a requirement
# drawn from a test quotes one


def citing(qualified_name: str, *sources: Source, facts: ModelFacts = FACTS) -> ModelFacts:
    return replace(
        facts,
        elements=tuple(
            replace(e, sources=sources) if e.qualified_name == qualified_name else e
            for e in facts.elements
        ),
    )


def test_a_verification_case_that_cites_no_observation_is_unobserved():
    assert found(a_model(), "case-unobserved") == []
    assert found(a_model(citing(CASE)), "case-unobserved") == [CASE]
    message = message_of(a_model(citing(CASE)), "case-unobserved")
    assert PAYMENTS_TEST in message
    assert "@Mage::Source" in message


@pytest.mark.parametrize(
    "quote",
    ["def test_an_order_is_charged_once() -> None:", "test_an_order_is_charged_once", "charged"],
    ids=["the test's declaration", "the test's name", "a word"],
)
def test_a_case_citing_anything_but_a_whole_observation_is_refused(quote: str):
    model = a_model(citing(CASE, Source(PAYMENTS_TEST, quote)))

    assert found(model, "quote-unobserved") == [CASE]
    assert "assert charged.count == 1" in message_of(model, "quote-unobserved")


def test_a_case_may_cite_several_observations_in_one_quote():
    both = "assert charged.count == 1\n    assert charged.receipt.sent"

    assert exact_checks(a_model(citing(CASE, Source(PAYMENTS_TEST, both)))) == ()


def test_a_case_citing_a_test_file_it_does_not_realize_is_refused():
    elsewhere = Source(BILLING_TEST, "assert charged.count == 1")
    model = a_model(
        citing(CASE, elsewhere),
        texts={DOCUMENT: TEXT, PAYMENTS_TEST: TEST_TEXT, BILLING_TEST: TEST_TEXT},
    )

    assert found(model, "quote-unobserved") == [CASE]
    assert "realizes" in message_of(model, "quote-unobserved")


def test_a_case_that_realizes_no_test_file_is_told_that_alone():
    realizing_none = replace(
        FACTS,
        elements=tuple(
            replace(e, realizations=()) if e.qualified_name == CASE else e for e in FACTS.elements
        ),
    )

    assert found(a_model(realizing_none), "verification-unbacked") == [CASE]
    assert found(a_model(realizing_none), "quote-unobserved") == []


def test_a_case_that_a_specification_backs_cites_no_observation():
    mark = SpecificationMark((CASE,), VERIFICATION_FILE, "Bookshop/Payments.tla", "Payments")
    specified = replace(citing(CASE), specifications=(mark,))

    assert found(a_model(specified), "case-unobserved") == []


def test_unread_quotes_hold_no_case_to_an_observation():
    assert found(replace(a_model(citing(CASE)), graph=None), "case-unobserved") == []


def test_a_requirement_drawn_from_a_test_quotes_an_observation_and_not_a_name():
    named = a_model(citing(REQUIREMENT, Source(PAYMENTS_TEST, "test_an_order_is_charged_once")))
    observed = a_model(citing(REQUIREMENT, OBSERVED))

    assert found(named, "quote-unobserved") == [REQUIREMENT]
    assert found(observed, "quote-unobserved") == []
    assert found(observed, "observation-uncited") == []  # the case that verifies it cites it


def test_a_requirement_drawn_from_an_observation_no_verifying_case_cites_is_uncited():
    other = Source(PAYMENTS_TEST, "assert charged.receipt.sent")
    model = a_model(citing(CASE, other, facts=citing(REQUIREMENT, OBSERVED)))
    before = replace(model, held=model.held - {"requirements"})

    assert found(model, "observation-uncited") == [REQUIREMENT]
    assert CASE in message_of(model, "observation-uncited")
    assert found(before, "observation-uncited") == []


# Ruling 1 (`mtk-dq6.51`): the rule never owes what the reader cannot find

NOTHING_OBSERVED = "def test_an_order_is_charged() -> None:\n    charge_twice()\n"


def observing_nothing(facts: ModelFacts) -> CheckInput:
    empty_graph = CodeGraph(
        nodes=(
            GraphNode("p_fn", "test_an_order_is_charged()", "function", "python", PAYMENTS_TEST, 1),
        ),
        relations=(),
    )
    return a_model(
        facts,
        texts={DOCUMENT: TEXT, PAYMENTS_TEST: NOTHING_OBSERVED},
        graph=empty_graph,
    )


def test_a_case_whose_tests_observe_nothing_mage_reads_owes_no_citation():
    assert found(observing_nothing(citing(CASE)), "case-unobserved") == []
    named = citing(CASE, Source(PAYMENTS_TEST, "test_an_order_is_charged"))
    assert found(observing_nothing(named), "quote-unobserved") == []


def test_a_requirement_quoting_a_test_that_observes_nothing_mage_reads_is_no_problem():
    called = citing(REQUIREMENT, Source(PAYMENTS_TEST, "charge_twice()"))

    assert found(observing_nothing(called), "quote-unobserved") == []
    assert found(observing_nothing(called), "observation-uncited") == []


def test_what_rests_on_no_observation_mage_could_read_is_a_finding():
    called = citing(REQUIREMENT, Source(PAYMENTS_TEST, "charge_twice()"), facts=citing(CASE))
    empty_graph = CodeGraph(
        nodes=(
            GraphNode("p_fn", "test_an_order_is_charged()", "function", "python", PAYMENTS_TEST, 1),
        ),
        relations=(),
    )

    assert unobserved_claims(called, TESTS, empty_graph) == (
        f"{REQUIREMENT}: its source {PAYMENTS_TEST} observes nothing MAGE could read",
        f"{CASE}: rests on no observation MAGE could read ({PAYMENTS_TEST})",
    )
    assert unobserved_claims(called, TESTS, GRAPH) == ()


def test_a_case_that_cites_nothing_is_told_the_lines_it_may_cite():
    message = message_of(a_model(citing(CASE)), "case-unobserved")

    assert "line 3: `assert charged.count == 1`" in message
    assert "line 4: `assert charged.receipt.sent`" in message


def test_an_uncited_observation_names_the_line_the_verifying_case_would_cite():
    other = Source(PAYMENTS_TEST, "assert charged.receipt.sent")
    message = message_of(
        a_model(citing(CASE, other, facts=citing(REQUIREMENT, OBSERVED))), "observation-uncited"
    )

    assert CASE in message
    assert f"{PAYMENTS_TEST} line 3: `assert charged.count == 1`" in message


def test_the_files_to_read_hold_the_test_files_each_case_realizes():
    assert PAYMENTS_TEST in cited_files(citing(CASE), KEPT)


def test_a_cases_source_is_no_requirements_source():
    """Ruling 3 (`mtk-dq6.51`): the requirement rules read a requirement definition's sources
    only; a case's Source neither accounts for a document nor is a requirement without one."""
    from_the_test = citing(REQUIREMENT, OBSERVED)
    the_case_names_the_document = citing(
        CASE, OBSERVED, Source(DOCUMENT, "An order is charged once,"), facts=from_the_test
    )

    model = a_model(the_case_names_the_document)

    assert found(model, "document-unaccounted") == [DOCUMENT]
    assert found(model, "source-missing") == []
    assert found(model, "quote-unobserved") == [CASE]  # a document is no test file it realizes


def test_an_uncited_observation_names_the_lines_the_verifying_cases_cite_and_who_cites_it():
    # the requirements turn keeps the cases as the verification pass published them, so it is
    # told what it can do: quote a line they cite, or verify from a case that cites its line
    other = Source(PAYMENTS_TEST, "assert charged.receipt.sent")
    message = message_of(
        a_model(citing(CASE, other, facts=citing(REQUIREMENT, OBSERVED))), "observation-uncited"
    )

    assert f"{PAYMENTS_TEST} line 4: `assert charged.receipt.sent`" in message
