"""The `requirements` stage (requirements and views design, sections 4.3 and 4.4): use cases,
which are observed, and requirements, which are stated and quoted. Each test holds one rule in
the words the texts use for it."""

from pathlib import PurePosixPath

import pytest
from mage_modeling.recipe import PartRef, Turn, TurnFacts
from mage_modeling.scaffolds.requirements import (
    requirement_usages,
    requirements_refusal,
    satisfies_scaffold,
    verifies_scaffold,
)
from mage_modeling.scaffolds.verifies import quoted_verifies
from mage_modeling.stages.requirements import (
    ACTOR,
    FORM,
    REQUIREMENTS,
    SATISFY_BY_MAIN_PART,
    SATISFY_BY_PIECE,
    SATISFY_BY_SYSTEM,
    VERIFY,
    WRITTEN_SATISFY,
)
from mage_modeling.stages.results import Again, RequirementsResult, Satisfy, Verify

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
FACTS = TurnFacts(
    ("services/billing.py", "services/payments/api.py"),
    ("Bookshop.sysml", "Bookshop/Payments.sysml", "Bookshop/PaymentsVerification.sysml"),
    (),
)


def _turn() -> Turn:
    assert REQUIREMENTS.after is not None
    return REQUIREMENTS.after


def _may_write(path: str) -> bool:
    return any(PurePosixPath(path).full_match(p) for p in _turn().writable(ROOT))


INSTRUCTIONS = _turn().instructions
RUBRIC = _turn().rubric
BOTH = [pytest.param(INSTRUCTIONS, id="instructions"), pytest.param(RUBRIC, id="rubric")]


def test_the_requirements_stage_has_one_turn_and_needs_the_verification():
    assert REQUIREMENTS.name == "requirements"
    assert REQUIREMENTS.before is None
    assert REQUIREMENTS.after is not None
    assert REQUIREMENTS.needs == frozenset({"verification"})
    assert REQUIREMENTS.gives == frozenset({"requirements"})
    assert REQUIREMENTS.compute is None


def test_the_requirements_turn_is_given_the_ways_in_and_the_documents_and_holds_no_ties():
    assert _turn().evidence == ("ways in", "documents", "observations")
    assert _turn().ties is False


@pytest.mark.parametrize(
    "path",
    [
        "/Bookshop/Requirements.sysml",
        "/Bookshop.sysml",
        "/Bookshop/PaymentsVerification.sysml",
        "/Bookshop/BookshopVerification.sysml",
    ],
)
def test_the_requirements_turn_may_write_its_file_the_systems_file_and_the_cases(path: str):
    assert _may_write(path)


@pytest.mark.parametrize(
    "path", ["/Bookshop/Payments.sysml", "/Bookshop/Payments/Gateway.sysml", "/Other.sysml"]
)
def test_the_requirements_turn_may_not_write_a_parts_file(path: str):
    assert not _may_write(path)


def test_the_requirements_result_names_its_satisfies_and_its_verifies():
    assert list(RequirementsResult.model_fields) == ["summary", "satisfies", "verifies"]
    assert list(Satisfy.model_fields) == ["requirement", "by"]
    assert list(Verify.model_fields) == ["case", "requirement"]
    for kind in (RequirementsResult, Satisfy, Verify):
        assert kind.__module__ == Again.__module__  # saved conversations allow it
        assert all(field.description for field in kind.model_fields.values())


def test_a_satisfy_and_a_verify_read_back_from_what_the_agent_answered():
    answer = {
        "summary": "s",
        "satisfies": [
            {"requirement": "BookshopRequirements::PaidOrderIsInvoiced", "by": "Bookshop::Bookshop"}
        ],
        "verifies": [
            {
                "case": "BillingVerification::InvoiceNumbering",
                "requirement": "BookshopRequirements::PaidOrderIsInvoiced",
            }
        ],
    }
    assert RequirementsResult.model_validate(answer).model_dump() == answer


def test_a_satisfy_that_names_a_usage_path_is_refused():
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        Satisfy.model_validate({"requirement": "R", "by": "P", "path": "Bookshop::Bookshop::p"})


def test_the_result_paragraph_asks_for_the_satisfies_and_the_requirements_left_unsatisfied():
    assert (
        "Your result's summary names each `satisfy` with the code that does what the requirement "
        "says, and each requirement left unsatisfied and why."
    ) in _turn().instructions


def test_the_summary_names_each_satisfy_and_each_requirement_left_unsatisfied():
    description = RequirementsResult.model_fields["summary"].description or ""
    assert description == (
        "Each `satisfy`, with the code that does what the requirement says; each requirement "
        "left unsatisfied, and why. Do not paste your files: the review is handed them."
    )


def test_the_message_names_the_requirements_file_and_its_package():
    assert (
        _turn()
        .message(ROOT, FACTS, "")
        .startswith(
            "Write the use cases and the requirements of the system, `Bookshop`, in "
            "`/Bookshop/Requirements.sysml`, as the package `BookshopRequirements`."
        )
    )


def test_the_message_omits_code_files_and_lists_the_model_files():
    text = _turn().message(ROOT, FACTS, "")
    assert all(path not in text for path in FACTS.code_files)
    assert all(f"- /{path}\n" in text for path in FACTS.model_files)


def test_an_instruction_comes_first_in_the_message():
    instruction = "quote-not-found BookshopRequirements::ChargeCanBeRefunded"
    assert _turn().message(ROOT, FACTS, instruction).startswith(instruction + "\n\n")


# The principle (spec 2): what is observed is kept apart from what is stated, and a gap stays a
# gap. The user parked this step once because requirements a model writes "cannot be trusted".


def test_the_instructions_keep_what_is_observed_apart_from_what_is_stated():
    assert "A use case is observed" in INSTRUCTIONS
    assert "A requirement is stated" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_a_requirement_is_quoted_never_composed(text: str):
    assert "quoted, never composed" in text


@pytest.mark.parametrize("text", BOTH)
def test_nothing_is_written_from_code_alone(text: str):
    assert "from code alone" in text


@pytest.mark.parametrize("text", BOTH)
def test_where_the_repository_states_nothing_the_model_states_nothing(text: str):
    assert "where the repository states nothing, the model states nothing" in text.lower()


def test_the_quote_is_copied_exactly_and_the_doc_may_reword_it():
    assert "The quote is copied exactly from the file, word for word" in INSTRUCTIONS
    assert "The `doc` may reword the quote and says no more than it" in INSTRUCTIONS
    assert 'write a `"` inside it as `\\"` and a `\\` as `\\\\`' in INSTRUCTIONS


def test_a_requirement_has_exactly_one_source_and_mage_writes_its_usage():
    assert (
        'exactly one `@Mage::Source { path = "<file>"; quote = "<words of the file>"; }`'
        in INSTRUCTIONS
    )
    assert (
        "MAGE writes its one usage after your work "
        "(`requirement chargeCanBeRefunded : ChargeCanBeRefunded;`)"
    ) in INSTRUCTIONS
    assert "one usage of it (`requirement" not in INSTRUCTIONS


def test_a_quote_from_a_test_is_a_whole_line_it_observes_on_and_never_its_name():
    # a test's name is a quote that exists, and says what the test is about (`mtk-dq6.51`)
    assert "from a test, quote a whole line it observes on" in INSTRUCTIONS
    assert "never its name" in INSTRUCTIONS
    assert "(`quote-unobserved`)" in INSTRUCTIONS
    assert "(`observation-uncited`)" in INSTRUCTIONS
    assert "test's name or an assertion" not in INSTRUCTIONS
    assert "needs a source that states it" in INSTRUCTIONS


def test_the_grader_holds_a_requirements_doc_to_its_quote():
    assert "Each requirement's `doc` says no more than its quote" in RUBRIC
    assert "open the cited file" in RUBRIC


def test_the_grader_never_asks_for_a_requirement_no_file_states():
    assert "Never ask for a requirement that no file states" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_satisfy_is_a_claim_confirmed_in_the_parts_code(text: str):
    assert "`satisfy`" in text
    assert "claim" in text


def test_the_grader_opens_the_cited_source_and_the_parts_files_for_each_satisfy():
    assert "Each `satisfy` is confirmed in the part's code" in RUBRIC
    assert "open the cited source and the part's files" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_a_requirement_the_code_does_not_meet_is_kept_and_left_unsatisfied(text: str):
    assert "kept and left unsatisfied" in text


def test_the_rule_on_a_verified_requirement_comes_before_the_smallest_part():
    # two demands that pull against each other cost rounds: the exact check wins, in both texts
    assert "This comes before naming the smallest part." in INSTRUCTIONS
    assert "never ask for a piece of the subject in its place" in RUBRIC


def test_the_grader_never_asks_for_a_satisfy_for_every_requirement():
    assert "Never ask for a `satisfy` for every requirement" in RUBRIC


def test_each_missing_satisfy_is_held_to_be_a_real_gap():
    assert "Each requirement left unsatisfied is a real gap" in RUBRIC


def test_a_satisfy_names_the_requirement_and_the_part_by_their_definitions():
    assert "by their definitions, never a usage" in INSTRUCTIONS
    assert "`satisfies`" in INSTRUCTIONS
    assert "`satisfies`" in RUBRIC  # the rubric leaves the names to MAGE's refusals


def test_the_instructions_show_by_for_a_main_part_a_piece_and_the_system():
    assert f"`{SATISFY_BY_MAIN_PART}`" in INSTRUCTIONS
    assert f"`{SATISFY_BY_PIECE}`" in INSTRUCTIONS
    assert f"`{SATISFY_BY_SYSTEM}`" in INSTRUCTIONS
    assert f"`{WRITTEN_SATISFY}`" in INSTRUCTIONS  # what MAGE writes from the first


def test_a_satisfy_is_named_in_the_result_and_written_by_mage():
    assert (
        "Name each `satisfy` in your result's `satisfies`, the requirement definition and the "
        "part definition whose code does it, only where you have read the code that does it: "
        "MAGE writes it with the usage that names that part"
    ) in INSTRUCTIONS
    assert "Write `satisfy <requirement usage> by <part usage>;`" not in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_a_verify_is_named_in_the_result_and_written_by_mage(text: str):
    assert "`verifies`" in text
    assert "Add `verify" not in text


def test_the_instructions_show_a_verify_as_the_result_names_it():
    assert "Name each `verify` in your result's `verifies`" in INSTRUCTIONS
    assert f"`{VERIFY}`" in INSTRUCTIONS


def test_the_requirements_turn_has_code_write_its_usages_satisfies_and_verifies():
    # the usages first, since the other three name them
    assert _turn().scaffolds == (
        requirement_usages,
        quoted_verifies,
        satisfies_scaffold,
        verifies_scaffold,
    )
    assert _turn().refusals == (requirements_refusal,)
    assert (
        "verified by the case that realizes that test: MAGE adds that `verify` after your work"
        in (INSTRUCTIONS)
    )


def test_the_rubric_no_longer_holds_the_form_of_satisfy_and_verify():
    assert "its `by` names a part usage" not in RUBRIC
    assert "sits in the objective" not in RUBRIC


def test_the_grader_never_asks_for_a_verify_for_every_requirement_or_case():
    assert "Never ask for a `verify` for every requirement, nor for every case" in RUBRIC


@pytest.mark.parametrize("text", BOTH)
def test_a_use_case_is_what_someone_outside_the_system_gets_done(text: str):
    assert "what someone outside the system gets done" in text


def test_a_use_cases_step_is_written_plainly_inside_it():
    assert "`action chargeOrder : Payments::ChargeOrder;`, written plainly in the use case" in (
        INSTRUCTIONS
    )


@pytest.mark.parametrize("text", BOTH)
def test_a_way_in_only_another_part_calls_is_stated_as_no_use_case(text: str):
    assert "only another part calls" in text
    assert "`@Mage::NotAUseCase" in text


def test_the_statement_of_a_way_in_that_is_no_use_case_has_its_form():
    assert '`@Mage::NotAUseCase { way = "Billing::IssueInvoice"; reason = "' in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_the_agent_never_invents_a_way_in(text: str):
    assert "never invent a way in" in text.lower()


def test_the_grader_holds_a_use_cases_goal_and_actors_to_its_ways_in():
    assert "Each use case's goal" in RUBRIC
    assert "fits its steps" in RUBRIC


def test_an_actor_is_typed_by_a_definition_of_the_systems_outside():
    # the rubric leaves the typing rule to MAGE's checks; the instructions keep it
    assert "declared in the system's own file" in INSTRUCTIONS
    assert "never the system's definition" in INSTRUCTIONS


def test_an_actor_the_outside_lacks_is_added_to_the_context_package():
    assert "add one to the context package, in the system's file" in INSTRUCTIONS
    assert f"`{ACTOR}`" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_an_actor_nothing_names_is_named_for_its_role_never_invented(text: str):
    assert "the repository does not say who" in text


def test_the_instructions_name_the_codes_of_the_rules_of_the_turn():
    for code in (
        "way-in-uncovered",
        "actor-not-outside",
        "source-missing",
        "quote-not-found",
        "satisfy-unbacked",
        "statement-unneeded",
        "element-misplaced",
        "requirement-usage-missing",
        "requirement-usage-repeated",
        "document-unaccounted",
    ):
        assert f"(`{code}`)" in INSTRUCTIONS


@pytest.mark.parametrize("text", BOTH)
def test_every_listed_document_is_cited_or_stated_with_no_requirements(text: str):
    assert "@Mage::NoRequirements" in text


@pytest.mark.parametrize("text", BOTH)
def test_findings_are_not_errors(text: str):
    assert "findings" in text


def test_the_example_is_shown_whole_in_the_instructions():
    assert FORM in INSTRUCTIONS


def test_the_example_leaves_the_usages_and_the_satisfies_to_mage():
    lines = [line.strip() for line in FORM.splitlines()]
    usages = [line for line in lines if line.startswith("requirement ") and " def " not in line]
    assert (usages, [line for line in lines if line.startswith("satisfy")]) == ([], [])


def test_the_rubric_names_the_agents_files_and_what_it_may_change_in_each():
    assert "`/<System>/Requirements.sysml`" in RUBRIC
    assert "only an actor's definition" in RUBRIC
    assert "MAGE writes into the cases' objectives the `verify` lines the result names" in RUBRIC


def test_the_rubric_leaves_the_agents_file_changes_to_the_checks():
    # MAGE's checks hold the system's own file and the verification files (kept passes)
    assert "changed only actor definitions" not in RUBRIC


def test_the_rubric_leaves_the_satisfy_usage_rule_to_the_checks():
    assert "names the requirement's usage" not in RUBRIC


def test_the_rubric_asks_for_an_actor_that_fits_and_holds_the_outside_services():
    assert "- Each actor fits: the one who starts the use case" in RUBRIC
    assert "is typed by a `part def`" not in RUBRIC
    assert (
        "never ask to remove an outside service its ways go through: MAGE's checks require it"
        in RUBRIC
    )


def test_the_requirements_turn_has_code_create_its_file_with_the_package():
    from mage_modeling.scaffolds.packages import requirements_package

    assert _turn().prepare == (requirements_package,)
    assert (
        "MAGE has created `/<System>/Requirements.sysml` with its package, "
        "`package <System>Requirements`: write inside it."
    ) in INSTRUCTIONS
    assert "holding one package" not in INSTRUCTIONS
