"""The rules every agent text keeps, held on the two turns of step 5 (`verification` and
`requirements`), which are not in `STAGES` yet and so not in the lists of `test_stages.py`."""

import pytest
from mage_modeling.checks import ALLOWED_LIBRARIES
from mage_modeling.recipe import PartRef, Turn, TurnFacts
from mage_modeling.stages.requirements import REQUIREMENTS
from mage_modeling.stages.verification import VERIFICATION

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
FACTS = TurnFacts(("services/payments/api.py",), ("Bookshop.sysml", "Mage.sysml"), ())


def _after(turn: Turn | None) -> Turn:
    assert turn is not None
    return turn


TURNS = [
    pytest.param(_after(VERIFICATION.after), PAYMENTS, id="verification"),
    pytest.param(_after(REQUIREMENTS.after), ROOT, id="requirements"),
]


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_the_word_component_appears_only_in_the_rule_against_it(turn: Turn, part: PartRef):
    for text in (turn.instructions, turn.rubric, turn.message(part, FACTS, "")):
        assert text.count("component") == text.count('never "component"')


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_each_paragraph_reaches_the_agent_as_one_line(turn: Turn, part: PartRef):
    for text in (turn.instructions, turn.rubric):
        assert " \\\n" not in text
        assert not any(line.endswith(" ") for line in text.splitlines())


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_no_text_points_at_lines_within_a_file(turn: Turn, part: PartRef):
    for text in (turn.instructions, turn.rubric, turn.message(part, FACTS, "")):
        for word in ("startLine", "endLine", "line number", "line range", "lines)"):
            assert word not in text


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_the_instructions_carry_every_shared_rule(turn: Turn, part: PartRef):
    for rule in (
        "SysML v2 as OpenSysML accepts it",
        "Nothing outside SysML",
        'never "component"',
        '`@Mage::Realization { path = "<glob pattern>"; }`',
        "Never import another part's package with a wildcard",
        "Keep every id annotation already in a file exactly as it is",
        "that every model file lies where the model keeps it",
        "Edit only your own files",
        "The code graph's evidence shows how the code hangs together",
        "only facts you verified",
        "Do not paste your files",
        "until it accepts your work, or until each problem left lies in a file that is not yours "
        "and your result asks for its change",
    ):
        assert rule in turn.instructions


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_the_instructions_list_only_libraries_the_checks_allow(turn: Turn, part: PartRef):
    listed = turn.instructions.split("Use only the standard libraries (")[1].split(")")[0]
    assert {name.strip("` ") for name in listed.split(",")} <= ALLOWED_LIBRARIES


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_every_turn_given_evidence_is_told_of_graph_evidence(turn: Turn, part: PartRef):
    assert turn.evidence
    assert "`evidence` gives the code graph's evidence for your piece of work" in turn.instructions


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_no_rubric_asks_for_the_exact_checks_to_be_run_and_quoted(turn: Turn, part: PartRef):
    assert "MAGE's exact checks report 0 problems" not in turn.rubric
    assert "`run_exact_checks`" not in turn.rubric


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_every_grader_opens_files_and_holds_the_agent_only_to_its_own(turn: Turn, part: PartRef):
    for rule in (
        "never as its summary describes them",
        "Hold the agent only to the files it may write in this piece of work",
        "`doc` states a responsibility",
    ):
        assert turn.rubric.count(rule) == 1
    assert "Where the evidence says a section cannot be listed" not in turn.rubric


@pytest.mark.parametrize(("turn", "part"), TURNS)
def test_every_message_starts_with_its_task(turn: Turn, part: PartRef):
    assert turn.message(part, FACTS, "").startswith("Write ")
