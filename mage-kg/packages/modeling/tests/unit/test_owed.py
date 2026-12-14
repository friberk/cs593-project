"""What a valid turn may still owe, by stage, and how code states it open where a turn has no Fill
(`mtk-dq6.55`): one named set in `mage_modeling.owed`, which every pass can join with one line."""

import pytest
from mage_modeling.owed import (
    OWED_BY_STAGE,
    SPECIFICATION_OWED,
    owed_codes,
    record_obligations,
    record_path,
    record_text,
    stated_places,
)
from mage_modeling.problems import Problem

DOC = Problem("doc-missing", "Shop::Gateway", "Shop::Gateway has no doc.")
INVALID = Problem("invalid", "Shop/Gateway.sysml:3", "no viable alternative")


def test_the_specifications_codes_are_the_specification_stages() -> None:
    assert OWED_BY_STAGE["specification"] == SPECIFICATION_OWED
    assert "spec-tie-missing" in SPECIFICATION_OWED
    assert "spec-invalid" not in SPECIFICATION_OWED


def test_a_turn_that_generates_a_specification_may_leave_its_codes_open_whatever_its_stage() -> (
    None
):
    assert owed_codes("specify", generates=True) == SPECIFICATION_OWED
    assert owed_codes("structure") == frozenset()


def test_a_pass_joins_with_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"doc-missing"}))

    assert owed_codes("structure") == frozenset({"doc-missing"})


def test_a_record_states_a_turns_obligations_and_the_checks_read_their_places(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"doc-missing"}))
    path = record_path("Shop/Payments", "structure.before.0")
    text = record_text("structure", (DOC,))

    assert path == "Shop/Payments.structure.before.0.open.json"
    assert stated_places(((path, text),)) == (("doc-missing", "Shop::Gateway"),)
    assert record_obligations(((path, text),)) == (
        "doc-missing Shop::Gateway: Shop::Gateway has no doc.",
    )


def test_a_record_opens_nothing_its_stage_may_not_leave_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A record written by hand, or kept from before a code left the set, opens no validity."""
    monkeypatch.setitem(OWED_BY_STAGE, "structure", frozenset({"doc-missing"}))
    path = record_path("Shop", "structure.after.0")
    forged = record_text("structure", (INVALID, DOC))

    assert stated_places(((path, forged),)) == (("doc-missing", "Shop::Gateway"),)
    assert stated_places((("Shop.json", forged), ("Shop.structure.open.json", "not json"))) == ()


# --- the codes of the SysML passes (`mtk-dq6.55`, V2's of `mtk-dq6.54`) ------------------------


@pytest.mark.parametrize(
    ("stage", "code"),
    [
        ("verification", "case-unobserved"),
        ("verification", "quote-unobserved"),
        ("requirements", "quote-unobserved"),
        ("requirements", "observation-uncited"),
        ("behavior", "way-in-unmodelled"),
        ("behavior", "exit-unanswered"),
    ],
)
def test_a_valid_model_may_leave_what_its_cases_and_requirements_cite_open(
    stage: str, code: str
) -> None:
    """What a verification case or a requirement does not cite of what its tests observe is
    owed, never validity: the turn is published with it stated open."""
    assert code in owed_codes(stage)


def test_the_sysml_passes_leave_open_nothing_of_their_validity() -> None:
    for stage in ("behavior", "verification", "requirements"):
        assert "invalid" not in owed_codes(stage)
        assert "verification-unbacked" not in owed_codes(stage)
    # the agent's own wrong statements are never owed (`mtk-dq6.53`)
    assert "statement-unneeded" not in owed_codes("behavior")
    assert "statement-unread" not in owed_codes("behavior")
