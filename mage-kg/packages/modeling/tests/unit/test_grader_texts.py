"""What every grader's rubric tells it, now that code hands the grader the agent's files, MAGE's
exact checks split by whose file each problem lies in, and the turn's evidence (plan g2 T20)."""

import pytest
from mage_modeling.evidence import BOUNDARY_TITLE, NEEDED_TITLE, PIECES_TITLE, READ_FIRST
from mage_modeling.recipe import Turn
from mage_modeling.stages import BEHAVIOR, STAGES, STRUCTURE, SYSTEM
from mage_modeling.stages.common import REVIEWER_OPENS_FILES
from mage_modeling.stages.requirements import REQUIREMENTS
from mage_modeling.stages.specification import SPECIFICATION
from mage_modeling.stages.verification import VERIFICATION


def _turn(turn: Turn | None) -> Turn:
    assert turn is not None
    return turn


EVERY_TURN = [
    pytest.param(turn, id=f"{stage.name}.{kind}")
    for stage in STAGES.values()
    for kind, turn in (("before", stage.before), ("after", stage.after))
    if turn is not None
]
SYSTEM_TURN = _turn(SYSTEM.before)
CUT_TURN = _turn(STRUCTURE.before)
CONNECT_TURN = _turn(STRUCTURE.after)
BEHAVIOR_TURN = _turn(BEHAVIOR.after)


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_grader_is_told_to_call_the_evidence_or_the_exact_checks_itself(turn: Turn):
    for text in (
        "`graph_evidence` yourself",
        "Call `graph_evidence`",
        "`run_exact_checks`",
        "exact checks report 0 problems",
    ):
        assert text not in turn.rubric


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_grader_is_told_to_find_the_agents_files_or_open_them_one_by_one(turn: Turn):
    for text in ("`ls`", "`glob`", "open each file with `read_file`", "find them with"):
        assert text not in turn.rubric


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_grader_is_told_what_its_first_messages_hold(turn: Turn):
    assert REVIEWER_OPENS_FILES in turn.rubric
    for part in (
        "What you are given holds, whole and as they are on disk, the agent's own files",
        "then MAGE's exact checks over its working folder, split by whose file each problem "
        "lies in",
        "and the code graph's evidence for this piece of work, when it is given any",
        "never as its summary describes them",
    ):
        assert part in REVIEWER_OPENS_FILES


def test_the_grader_is_told_the_checks_hold_the_model_as_mage_completes_it():
    assert "as MAGE completes it when the work ends" in REVIEWER_OPENS_FILES


def test_the_grader_is_told_what_mage_sends_back_is_not_its_to_judge_again():
    assert (
        'The problems listed under "In your files:" are the ones MAGE sends the agent back for'
    ) in REVIEWER_OPENS_FILES
    assert "judge what the checks and the refusals cannot" in REVIEWER_OPENS_FILES


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_every_grader_is_still_told_where_to_read_the_other_model_files_and_the_code(turn: Turn):
    assert 'under "The model files in your working folder:"' in turn.rubric
    assert "are read in the repository, where they lie, or with `read`" in turn.rubric
    assert "A `.sysml` model file is never in the repository" in turn.rubric


@pytest.mark.parametrize(
    ("turn", "title"),
    [
        (SYSTEM_TURN, PIECES_TITLE),
        (CUT_TURN, PIECES_TITLE),
        (CUT_TURN, BOUNDARY_TITLE),
        (BEHAVIOR_TURN, BOUNDARY_TITLE),
    ],
    ids=["system pieces", "cut pieces", "cut boundary", "behavior boundary"],
)
def test_a_grader_goes_through_what_the_evidence_in_its_first_message_lists(turn: Turn, title: str):
    assert f'Go through what the evidence you are given lists under "{title}"' in " ".join(
        turn.rubric.split()
    )


def test_the_connecting_grader_goes_through_every_pair_the_evidence_lists():
    rubric = " ".join(CONNECT_TURN.rubric.split())
    assert "Go through every pair the evidence you are given lists" in rubric
    assert "also when the exact checks" not in rubric
    assert "a pair that `graph_evidence` lists" not in rubric


@pytest.mark.parametrize(
    ("turn", "listed"),
    [
        (_turn(VERIFICATION.after), "the part's own test files"),
        (_turn(REQUIREMENTS.after), "the ways in"),
        (_turn(SPECIFICATION.after), "the part's code"),
    ],
    ids=["verification", "requirements", "specification"],
)
def test_a_grader_reads_the_list_of_its_evidence_in_its_first_messages(turn: Turn, listed: str):
    rubric = " ".join(turn.rubric.split())
    assert f"The evidence you are given lists {listed}" in rubric


@pytest.mark.parametrize("turn", [SYSTEM_TURN, CUT_TURN], ids=["system", "structure.before"])
def test_the_grader_of_a_pair_that_needs_a_reason_reads_what_the_evidence_says_to_read_first(
    turn: Turn,
):
    rubric = " ".join(turn.rubric.split())
    assert f'For each pair listed under "{NEEDED_TITLE}"' in rubric
    assert (
        f'before you accept it, read the files the evidence lists for it under "{READ_FIRST}"'
    ) in rubric
    assert "open with `read_file` both files" not in rubric


def test_the_cutting_grader_reads_what_the_evidence_says_to_read_before_a_stated_reason():
    rubric = " ".join(CUT_TURN.rubric.split())
    assert (
        "Before you accept a stated reason as the answer to a crossing, read the files the "
        f'evidence lists for it under "{READ_FIRST}", both files of every example listed for that '
        "crossing"
    ) in rubric
    assert "open with `read_file`" not in rubric


def test_the_requirements_grader_judges_the_claim_of_a_satisfies_entry_not_its_names():
    rubric = " ".join(_turn(REQUIREMENTS.after).rubric.split())
    assert (
        "MAGE refuses an entry of the result's `satisfies` or `verifies` that names a "
        "requirement, a part or a case the model does not have: judge each entry's claim, "
        "never its names"
    ) in rubric
    assert "which name a requirement, a part and a case by their definitions" not in rubric


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_agent_is_told_the_grader_opens_its_files_itself(turn: Turn):
    for text in (turn.instructions, turn.result_type.model_json_schema().__str__()):
        assert "opens them itself" not in text
        assert "by opening the files itself" not in text
        assert "The grader calls it too" not in text


@pytest.mark.parametrize("turn", EVERY_TURN)
def test_no_text_tells_the_agent_or_the_grader_about_rounds_or_the_last_result(turn: Turn):
    for rule in (
        "In every round, each result you give replaces the last one",
        "The grader judges your last result alone",
        "Judge the agent's last result alone",
    ):
        assert rule not in turn.instructions
        assert rule not in turn.rubric


def test_the_rounds_and_last_result_sentences_are_no_longer_constants():
    from mage_modeling.stages import common

    assert not hasattr(common, "EVERY_ROUND")
    assert not hasattr(common, "GRADER_LAST_RESULT")
