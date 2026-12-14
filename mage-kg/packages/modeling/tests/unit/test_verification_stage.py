"""The `verification` stage (requirements and views design, section 4.2): each part's tests as
verification cases. Each test holds one rule in the words the texts use for it."""

from pathlib import PurePosixPath

import pytest
from mage_modeling.recipe import PartRef, Turn, TurnFacts
from mage_modeling.stages.results import Again, VerificationResult
from mage_modeling.stages.verification import FORM, SYSTEM_FORM, VERIFICATION

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", is_root=False)
FACTS = TurnFacts(
    ("services/payments/api.py",),
    ("Bookshop.sysml", "Bookshop/Billing.sysml", "Bookshop/Payments.sysml", "Mage.sysml"),
    (),
)


def _turn() -> Turn:
    assert VERIFICATION.after is not None
    return VERIFICATION.after


INSTRUCTIONS = _turn().instructions
RUBRIC = _turn().rubric
BOTH = [pytest.param(INSTRUCTIONS, id="instructions"), pytest.param(RUBRIC, id="rubric")]


def test_the_verification_stage_has_one_turn_after_the_pieces_and_needs_the_behavior():
    assert VERIFICATION.name == "verification"
    assert VERIFICATION.before is None
    assert VERIFICATION.after is not None
    assert VERIFICATION.needs == frozenset({"behavior"})
    assert VERIFICATION.gives == frozenset({"verification"})
    assert VERIFICATION.compute is None


def test_the_verification_turn_is_given_its_tests_and_holds_no_ties():
    assert _turn().evidence == ("tests",)
    assert _turn().ties is False


@pytest.mark.parametrize(
    ("part", "file"),
    [
        (PAYMENTS, "/Bookshop/PaymentsVerification.sysml"),
        (GATEWAY, "/Bookshop/GatewayVerification.sysml"),
        (ROOT, "/Bookshop/BookshopVerification.sysml"),
    ],
)
def test_a_verification_turn_may_write_only_its_parts_verification_file(part: PartRef, file: str):
    assert _turn().writable(part) == (file,)


def test_a_verification_turn_may_not_write_its_parts_own_file():
    patterns = _turn().writable(PAYMENTS)
    assert not any(PurePosixPath("/Bookshop/Payments.sysml").full_match(p) for p in patterns)


def test_the_verification_result_has_a_summary_alone():
    assert list(VerificationResult.model_fields) == ["summary"]
    assert VerificationResult.__module__ == Again.__module__  # saved conversations allow it
    assert all(field.description for field in VerificationResult.model_fields.values())


def test_the_result_paragraph_asks_for_a_summary_and_no_list_of_cases():
    assert "Your result's summary says in a few sentences what you did and why.\n" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_a_part_with_no_test_file_of_its_own_is_not_told_what_to_do_since_it_has_no_turn(
    text: str,
):
    assert "no test file of its own" not in text


def test_the_summary_says_what_was_done_and_never_speaks_of_a_part_without_tests():
    description = VerificationResult.model_fields["summary"].description or ""
    assert description == (
        "A few sentences on what you did and why. Do not paste your files: the review is "
        "handed them."
    )
    assert "no test file" not in description


def test_the_message_names_the_parts_verification_file_and_its_package():
    text = _turn().message(PAYMENTS, FACTS, "")
    assert text.startswith(
        "Write the verification cases of your part, `Payments`, in "
        "`/Bookshop/PaymentsVerification.sysml`, as the package `PaymentsVerification`."
    )


def test_the_roots_message_says_its_test_files_are_those_that_reach_no_part():
    note = "Your part is the system itself: your test files are those that reach no part."
    assert note in _turn().message(ROOT, FACTS, "")
    assert note not in _turn().message(PAYMENTS, FACTS, "")


def test_the_message_carries_the_evidence_before_the_model_files():
    facts = TurnFacts(FACTS.code_files, FACTS.model_files, (), "Your part's test files:\n- x\n")
    text = _turn().message(PAYMENTS, facts, "")
    assert "services/payments/api.py" not in text
    assert text.index("Your part's test files:") < text.index(
        "The model files in your working folder:"
    )


def test_an_instruction_comes_first_in_the_message():
    instruction = "Bookshop/PaymentsVerification.sysml: 1 problem"
    assert _turn().message(PAYMENTS, FACTS, instruction).startswith(instruction + "\n\n")


# The texts (spec 4.2). A grader with a vague criterion sends an agent round and round: each
# criterion is one a grader answers by opening files, and the texts say what it may not ask for.


@pytest.mark.parametrize("text", BOTH)
def test_a_case_is_what_a_group_of_tests_check_never_a_case_per_test_function(text: str):
    assert "never a case per test function" in text


def test_a_case_says_in_one_sentence_what_its_tests_check():
    assert "a `doc` that says, in one sentence, what its tests check" in INSTRUCTIONS
    assert "the `doc` says what the tests assert" in INSTRUCTIONS


def test_the_grader_opens_the_test_files_to_hold_a_cases_sentence():
    assert "open each test file the case realizes, whole" in RUBRIC
    assert "A sentence that claims what no assertion checks does not pass" in RUBRIC


def test_the_grader_never_asks_for_a_case_per_test_function():
    assert "Never ask for a case per test function" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_the_subject_is_the_part_and_the_realization_names_the_test_files(text: str):
    assert "subject" in text
    assert "realiz" in text
    assert "piece modelled in place" in text


def test_the_subject_and_the_realization_are_shown_in_the_instructions():
    assert "`subject payments : Payments::Payments;`" in INSTRUCTIONS
    assert '`@Mage::Realization { path = "..."; }` for each test file it holds' in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_a_test_file_that_checks_nothing_is_stated_with_its_reason(text: str):
    assert "(a fixture, a helper" in text
    assert "`@Mage::NotVerifying" in text


def test_the_statement_of_a_file_that_checks_nothing_has_its_form():
    assert (
        '`@Mage::NotVerifying { path = "<test file>"; reason = "<why it checks nothing>"; }`'
        in INSTRUCTIONS
    )
    assert "A statement with an empty reason is no statement." in INSTRUCTIONS


def test_a_file_that_checks_something_gets_a_case_never_a_statement():
    assert "A file that checks something gets a case, never a statement." in INSTRUCTIONS
    assert "A file with an assertion that checks the part's code needs a case" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_only_the_parts_own_test_files_are_its_to_answer(text: str):
    assert "a test file that the evidence lists under another part is that part's" in text


@pytest.mark.parametrize("text", [pytest.param(INSTRUCTIONS, id="instructions")])
def test_the_verification_pass_writes_no_objective_verify_or_verdict(text: str):
    assert "no objective, no `verify`, no requirement and no verdict" in text


def test_the_rubric_never_asks_for_an_objective_verify_requirement_or_verdict():
    assert (
        "Never ask for an objective, a `verify`, a requirement or a verdict: the next pass "
        "writes them, and MAGE's checks refuse them here."
    ) in RUBRIC


def test_a_verdict_is_refused_by_the_checks():
    assert "`VerificationCases`, which the exact checks refuse" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_code_no_test_checks_is_a_finding_and_not_a_gap_to_fill(text: str):
    assert "is a finding MAGE reports" in text


def test_the_grader_never_asks_for_a_case_for_code_no_test_checks():
    assert "Never ask for a case for code no test checks" in RUBRIC


def test_the_instructions_name_the_codes_of_the_rules_of_the_turn():
    for code in ("test-untied", "verification-unbacked", "statement-unneeded", "element-misplaced"):
        assert f"(`{code}`)" in INSTRUCTIONS


def test_the_instructions_name_the_code_of_a_test_file_answered_twice():
    assert "(`test-answered-twice`)" in INSTRUCTIONS


def test_the_example_is_shown_whole_in_the_instructions():
    assert FORM in INSTRUCTIONS
    assert "verification def ChargingAndRefunding" in FORM
    assert "@Mage::NotVerifying" in FORM
    assert '@Mage::Source { path = "tests/test_payments.py"; quote = "assert ' in FORM


def test_a_case_cites_the_lines_its_tests_observe_on_and_claims_no_more():
    # a case is held to what its tests check, not only to their file (`mtk-dq6.51`)
    assert "**A case rests on what its tests observe.**" in INSTRUCTIONS
    assert "(`case-unobserved`)" in INSTRUCTIONS
    assert "(`quote-unobserved`)" in INSTRUCTIONS
    assert "claims no more than the cited lines check" in INSTRUCTIONS
    assert 'write a `"` inside it as `\\"` and a `\\` as `\\\\`' in INSTRUCTIONS


def test_the_rubric_names_the_agents_file():
    assert "The agent's file is the one the message names" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_the_subject_is_what_the_tests_reach_most_and_the_checks_hold_it(text: str):
    assert "reach most" in text
    assert "(`subject-not-reached-most`)" in text


def test_the_instructions_say_how_the_subject_is_decided():
    assert (
        "the one with the most relations from the case's test files (summed over them), then the "
        "one with the fewer code files" in INSTRUCTIONS
    )
    assert "`subject checkout : Payments::Checkout;`" in INSTRUCTIONS


def test_the_example_types_its_case_by_the_piece_its_tests_reach():
    assert "subject checkout : Payments::Checkout;" in FORM
    assert "every relation it has into Payments lands in the files of `Checkout`" in INSTRUCTIONS


def test_the_grader_never_asks_for_another_subject_than_the_checks_accept():
    assert "never ask for another subject than the one the checks accept" in RUBRIC


def test_the_verification_turn_has_code_create_its_file_with_the_package():
    from mage_modeling.scaffolds.packages import verification_package

    assert _turn().prepare == (verification_package,)
    assert (
        "MAGE has created your file with its package, `package <Part>Verification`, when your "
        "part has a test file of its own: write your cases inside it."
    ) in INSTRUCTIONS
    assert "holding one package" not in INSTRUCTIONS


# a test file of the system's that the code graph relates to no code


def test_at_the_system_a_test_the_graph_relates_to_no_code_gets_a_case_that_says_why():
    assert "the code graph relates it to no code file, test files aside" in INSTRUCTIONS
    assert (
        '`@Mage::NotInGraph { reason = "<what the test exercises, and why the graph does not '
        'see it>"; }`'
    ) in INSTRUCTIONS
    assert SYSTEM_FORM in INSTRUCTIONS
    assert "subject bookshop : Bookshop::Bookshop;" in SYSTEM_FORM
    assert "@Mage::NotInGraph" in SYSTEM_FORM


def test_a_test_the_graph_relates_to_no_code_and_that_asserts_nothing_is_still_stated():
    assert "A file that asserts nothing is still stated with `@Mage::NotVerifying`" in INSTRUCTIONS
    assert "a file that asserts nothing needs a `@Mage::NotVerifying`" in RUBRIC


def test_the_reason_why_the_graph_is_blind_is_for_the_systems_case_alone():
    assert "only in the system's case" in INSTRUCTIONS
    assert "(`statement-unneeded`)" in INSTRUCTIONS
    assert "lists it apart" in INSTRUCTIONS


def test_the_grader_holds_the_reason_why_the_graph_is_blind_to_the_test_file():
    assert "relates to no code file may say `@Mage::NotInGraph`" in RUBRIC
    assert "the reason says truly why the graph does not see what it exercises" in RUBRIC
