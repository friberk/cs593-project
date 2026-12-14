"""What a specification turn still owes when it ends, stated open by code (`mtk-dq6.49`): a
finding, never a blocker; what makes the specification unreadable or unchecked is never opened."""

from collections.abc import Sequence
from dataclasses import replace

from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_modeling.findings import Unchecked, findings, render_findings
from mage_modeling.problems import Problem, ProblemCode, render
from mage_modeling.specs.opened import (
    OPENABLE,
    not_kept_specifications,
    open_obligations,
    open_statements,
    render_staged,
    stated_open,
    without_statements,
)

FILL = "Lamp/Poller/PollerFill.tla"
OWN = "Lamp/Poller/PollerOwnFill.tla"
TEXT = "---- MODULE PollerFill ----\nEXTENDS PollerState\nagentVars == <<>>\n====\n"

UNANSWERED = Problem("spec-boundary-unanswered", f"{FILL}:3", 'a call "tick" is not answered')
UNSTATED = Problem("spec-requirement-unstated", FILL, "no property states Lamp::lit")
NO_FACTS = ModelFacts((), frozenset())


def stated(
    problems: Sequence[Problem], fills: Sequence[SpecFile], not_kept: Sequence[str] = ()
) -> tuple[SpecFile, ...]:
    found = open_statements(problems, fills, not_kept=not_kept)
    assert found is not None
    return found


INVALID = Problem("spec-invalid", f"{FILL}:2", "Unknown operator foo")


def test_the_validity_of_a_specification_is_never_openable() -> None:
    for code in (
        "spec-invalid",
        "spec-generated-changed",
        "spec-check-incomplete",
        "spec-check-error",
        "spec-not-yet-checked",
        "spec-hold-broken",
        "spec-bound-missing",
        "spec-fill-missing",
        "spec-code-quote",
        "spec-model-unknown",
    ):
        assert code not in OPENABLE, code
    for code in (
        "spec-tie-missing",
        "spec-boundary-unanswered",
        "spec-step-unreached",
        "spec-requirement-unstated",
        "spec-test-outcome-unasserted",
    ):
        assert code in OPENABLE, code


def test_code_states_each_owed_problem_open_in_the_fill_it_lies_in() -> None:
    [written] = stated((UNANSWERED, UNSTATED), (SysmlDocument(FILL, TEXT),))

    assert written.path == FILL
    assert written.text == (
        "---- MODULE PollerFill ----\nEXTENDS PollerState\nagentVars == <<>>\n"
        "\n"
        "\\* What the work still owed when it ended, stated open by MAGE: findings of the\n"
        "\\* specification, until a later piece of work meets them.\n"
        f"\\* @open spec-boundary-unanswered {FILL}:3 \"a call 'tick' is not answered\"\n"
        f'\\* @open spec-requirement-unstated {FILL} "no property states Lamp::lit"\n'
        "====\n"
    )


def test_code_states_nothing_open_while_a_problem_is_not_openable() -> None:
    assert open_statements((UNANSWERED, INVALID), (SysmlDocument(FILL, TEXT),)) is None


def test_stating_again_replaces_what_was_stated_before() -> None:
    [once] = stated((UNANSWERED, UNSTATED), (SysmlDocument(FILL, TEXT),))
    [again] = stated((UNSTATED,), (once,))

    assert again.text.count("@open") == 1
    assert again.text.count("stated open by MAGE") == 1
    assert "spec-requirement-unstated" in again.text


def test_nothing_owed_takes_every_statement_out() -> None:
    [once] = stated((UNANSWERED,), (SysmlDocument(FILL, TEXT),))

    [again] = stated((), (once,))

    assert again.text == TEXT


def test_a_problem_at_no_fill_of_the_turn_is_stated_in_its_first_fill() -> None:
    elsewhere = Problem("spec-tie-missing", "Poller", "the step tick has no @code tie")

    [own, fill] = stated((elsewhere,), (SysmlDocument(OWN, TEXT), SysmlDocument(FILL, TEXT)))

    assert "@open spec-tie-missing Poller " in own.text
    assert fill.text == TEXT


def test_a_problem_stated_open_is_no_problem_and_one_not_openable_stays() -> None:
    [written] = stated((UNANSWERED,), (SysmlDocument(FILL, TEXT),))
    forged = written.text.replace("====\n", f'\\* @open spec-invalid {FILL}:2 "x"\n====\n')

    left = stated_open((UNANSWERED, UNSTATED, INVALID), (SysmlDocument(FILL, forged),))

    assert left == [UNSTATED, INVALID]


def test_a_statement_stays_matched_when_its_problems_message_changes() -> None:
    """`mtk-dq6.55`: matched by code and place, so a message that reads another part's files
    and changes before the final checks keeps its statement."""
    [written] = stated((UNANSWERED,), (SysmlDocument(FILL, TEXT),))
    reworded = Problem(
        UNANSWERED.code, UNANSWERED.where, "a call 'tick' (from Lamp) is not answered"
    )

    assert stated_open((reworded,), (written,)) == []


def test_one_statement_opens_one_problem_and_one_that_appears_later_is_a_problem_again() -> None:
    """`mtk-dq6.55`: k statements of a code at a place open at most k problems there."""
    other = Problem(UNANSWERED.code, UNANSWERED.where, "a call 'tock' is not answered")
    later = Problem(UNANSWERED.code, UNANSWERED.where, "a call 'tack' is not answered")
    [written] = stated((UNANSWERED, other), (SysmlDocument(FILL, TEXT),))

    assert written.text.count("@open spec-boundary-unanswered") == 2
    assert stated_open((UNANSWERED, other), (written,)) == []
    assert len(stated_open((UNANSWERED, other, later), (written,))) == 1


def test_the_findings_list_each_obligation_stated_open() -> None:
    [written] = stated((UNANSWERED, UNSTATED), (SysmlDocument(FILL, TEXT),))

    assert open_obligations((written,)) == (
        f"spec-boundary-unanswered {FILL}:3: a call 'tick' is not answered",
        f"spec-requirement-unstated {FILL}: no property states Lamp::lit",
    )


def test_the_findings_list_what_the_specifications_left_open() -> None:
    [written] = stated((UNANSWERED,), (SysmlDocument(FILL, TEXT),))
    listed = open_obligations((written,))

    text = render_findings(findings(NO_FACTS, frozenset(), {}, open_obligations=listed))

    assert "Obligations left open, as stated when each piece of work ended (1):" in text
    assert f"spec-boundary-unanswered {FILL}:3: a call 'tick' is not answered" in text


def test_while_the_specification_is_not_valid_its_obligations_wait() -> None:
    """Obligations in stages (`mtk-dq6.49`): a turn is shown what makes its specification
    invalid or unchecked first, and what it owes once it is valid, counted, after."""
    text = render_staged((UNANSWERED, INVALID, UNSTATED))

    assert text.startswith(f"spec-invalid {FILL}:2: Unknown operator foo\n")
    assert f"spec-boundary-unanswered {FILL}:3" not in text
    assert text.endswith(
        "MAGE holds back 2 obligations of the specification until it is valid "
        "(spec-boundary-unanswered, spec-requirement-unstated): it shows them then."
    )


def test_a_valid_specification_is_shown_every_obligation() -> None:
    assert render_staged((UNANSWERED, UNSTATED)) == render((UNANSWERED, UNSTATED))
    assert render_staged(()) == "0 problems"


def test_a_problem_of_another_kind_does_not_hold_the_obligations_back() -> None:
    other = Problem("doc-missing", "Shop::Shop", "Shop::Shop has no doc.")

    assert render_staged((other, UNSTATED)) == render((other, UNSTATED))


# --- a specification that was not kept (`mtk-dq6.55`) ------------------------------------------

STUB = (
    "---- MODULE PollerFill ----\nEXTENDS PollerState\n"
    "\\* @model PollerFill Poller::Poller\nagentVars == <<>>\n====\n"
)
REFUSED = "spec-invalid Lamp/Poller/PollerFill.tla:8: Was expecting an expression"


def test_code_states_that_the_agents_specification_was_not_kept_before_what_it_owes() -> None:
    [written] = stated((UNSTATED,), (SysmlDocument(FILL, STUB),), not_kept=(REFUSED,))

    head = written.text.index("@not-kept")
    assert head < written.text.index("@open")
    assert f'\\* @not-kept "{REFUSED}"\n' in written.text
    assert without_statements(written.text) == STUB


def test_the_findings_name_each_part_whose_specification_was_not_kept() -> None:
    [written] = stated((), (SysmlDocument(FILL, STUB),), not_kept=(REFUSED,))

    assert not_kept_specifications((written,)) == (("Poller::Poller", REFUSED),)
    assert not_kept_specifications((SysmlDocument(FILL, STUB),)) == ()


def test_a_specification_not_kept_is_listed_first_and_its_verdicts_say_whose_they_are() -> None:
    found = findings(
        NO_FACTS,
        frozenset(),
        {},
        not_kept=(("Poller::Poller", REFUSED),),
        open_obligations=("spec-tie-missing x: y",),
    )
    found = replace(
        found,
        unchecked=(Unchecked("Poller::Poller", "Lit", "base"), Unchecked("B::B", "P", "base")),
    )

    text = render_findings(found)

    assert text.startswith("Specifications MAGE did not keep (1):")
    assert (
        "- Poller::Poller, Lit, base run (a verdict of the specification MAGE kept, "
        "not the agent's)"
    ) in text
    assert "- B::B, P, base run\n" in text
    assert (
        "- Poller::Poller: its specification is MAGE's stub or its earlier Fill; the agent's "
        f"was not kept, for {REFUSED}"
    ) in text


def test_render_staged_omits_pointers_for_held_back_codes_until_blocking_errors_clear() -> None:
    pointers: tuple[tuple[ProblemCode, str], ...] = (
        ("spec-check-incomplete", "mage-spec-generation/references/faults-and-bounds.md"),
        ("spec-premise-unreached", "mage-spec-generation/references/properties.md"),
    )
    blocked = [
        Problem("spec-invalid", FILL, "SANY syntax error"),
        Problem("spec-premise-unreached", f"{FILL}:7", "premise P was never reached"),
    ]
    held_back_text = render_staged(blocked, pointers=pointers)
    assert "MAGE holds back 1 obligations" in held_back_text
    assert "Reference: mage-spec-generation/references/properties.md" not in held_back_text

    incomplete = [
        Problem("spec-check-incomplete", f"{FILL}:9", "bound not finished"),
        Problem("spec-premise-unreached", f"{FILL}:7", "premise P was never reached"),
    ]
    incomplete_text = render_staged(incomplete, pointers=pointers)
    assert "  Reference: mage-spec-generation/references/faults-and-bounds.md" in incomplete_text
    assert "Reference: mage-spec-generation/references/properties.md" not in incomplete_text

    visible_text = render_staged(
        [Problem("spec-premise-unreached", f"{FILL}:7", "premise P was never reached")],
        pointers=pointers,
    )
    assert "  Reference: mage-spec-generation/references/properties.md" in visible_text
