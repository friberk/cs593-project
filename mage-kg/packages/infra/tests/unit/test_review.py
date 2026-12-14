"""A review answers with typed objections (ruling R43, point 2): each has a kind, the file and
element of the piece of work it is about, the code it cites with a verbatim quote, what it
observed and what it proposes. Code checks each record before anyone acts on it (`vetted`), and
keeps what fails with the reason it was set aside. What a session's review does with them is held
in `test_reviewing.py`."""

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mage_core.agents import TurnRequest
from mage_core.testing.agents import a_request
from mage_infra.agents.review import (
    REVIEW_RULES,
    REVISE_TEXT,
    Objection,
    owned_elsewhere,
    to_repair,
    vetted,
)
from mage_infra.testing import kept_review
from pydantic import BaseModel


class Summary(BaseModel):
    summary: str


INTERNAL_WORDS = re.compile(r"\b(turns?|graders?|direct)\b", re.IGNORECASE)
SHOP = "package Shop {\n    part def Till {\n        action def Charge;\n    }\n}\n"
CODE = "def charge(order):\n    result = provider.charge(order.total)\n    return result.ok\n"


def an_objection(**changes: Any) -> dict[str, Any]:
    objection: dict[str, Any] = {
        "kind": "fidelity",
        "file": "/Shop.sysml",
        "element": "Shop::Till::Charge",
        "path": "services/till.py",
        "quote": "return result.ok",
        "observed": "Charge answers a constant.",
        "proposed": "Answer the provider's result.",
        "requires": "",
    }
    return objection | changes


STAGE_TEXT = (
    "You write the behavior of one part.\nEach way in has one action definition,\n"
    "performed by the part whose code receives the request.\n"
)
REQUIRING = "Each way in has one action definition, performed by the part whose code receives"


def _write_digests(graph_file: Path, repository: Path, paths: set[str] | frozenset[str]) -> None:
    digests = {
        path: hashlib.sha256((repository / path).read_bytes()).hexdigest() for path in sorted(paths)
    }
    graph_file.parent.mkdir(parents=True, exist_ok=True)
    graph_file.with_name("digests.json").write_text(
        json.dumps(digests, sort_keys=True), encoding="utf-8"
    )


def a_piece(tmp_path: Path, shop: str = SHOP, *, seed_digests: bool = True) -> TurnRequest:
    """A piece of work that wrote `shop` as its one file, with the code it may cite."""
    repository = tmp_path / "repository"
    (repository / "services").mkdir(parents=True)
    (repository / "services/till.py").write_text(CODE)
    (repository / "services/secret.py").write_text(CODE)  # not kept: never citable
    request = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0", message="Go."),
        instructions=STAGE_TEXT,
        result_type=Summary,
        writable=("/Shop.sysml", "/Shop/*.sysml"),
        repository=repository,
        kept=frozenset({"services/till.py"}),
        code_files=("services/till.py",),
    )
    (request.checkout / "Shop.sysml").write_text(shop)
    if seed_digests:
        _write_digests(request.graph_file, repository, request.kept)
    return request


def outcomes(request: TurnRequest, *objections: dict[str, Any], handed: str = "") -> list[str]:
    kept = vetted(request, [Objection(**objection) for objection in objections], handed)
    return [str(objection["outcome"]) for objection in kept]


def test_vetting_keeps_each_objection_with_its_outcome(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    (passed,) = vetted(request, [Objection(**an_objection())])
    (aside,) = vetted(request, [Objection(**an_objection(quote="return nothing"))])

    assert passed["outcome"] == "open"
    assert aside["outcome"] == "set aside: the quote is not in services/till.py"


def test_a_path_spelled_absolutely_or_with_a_dot_is_the_same_file(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    spelled = (
        an_objection(file=str(request.checkout / "Shop.sysml")),
        an_objection(file="./Shop.sysml"),
        an_objection(path=str(request.repository / "services/till.py")),
        an_objection(path="./services/till.py"),
    )

    assert [outcomes(request, objection) for objection in spelled] == [["open"]] * 4


def test_a_path_with_a_line_suffix_or_in_backticks_is_that_file(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    spelled = (
        an_objection(path="services/till.py:10-20"),
        an_objection(path="services/till.py:12"),
        an_objection(path="`services/till.py`"),
        an_objection(path="`services/till.py:3`"),
        an_objection(path=f"{request.repository / 'services/till.py'}:2"),
        an_objection(file="/Shop.sysml:4"),
        an_objection(file="`/Shop.sysml`"),
    )

    assert [outcomes(request, objection) for objection in spelled] == [["open"]] * 7


def test_the_same_objection_spelled_two_ways_is_a_repeat(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    found = outcomes(
        request,
        an_objection(),
        an_objection(
            file=str(request.checkout / "Shop.sysml"),
            path=str(request.repository / "services/till.py"),
        ),
    )

    assert found == ["open", "set aside: it repeats objection 1"]


def test_a_path_outside_the_checkout_and_the_repository_is_set_aside_as_it_was_given(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    elsewhere = tmp_path / "elsewhere"

    found = outcomes(
        request,
        an_objection(file=f"{elsewhere}/Shop.sysml"),
        an_objection(path=f"{elsewhere}/services/till.py"),
    )

    assert found == [
        f"set aside: {elsewhere}/Shop.sysml is not a file this piece of work may write",
        f"set aside: {elsewhere}/services/till.py is not a file the walk kept",
    ]


def test_the_review_is_told_to_quote_code_it_can_see_and_that_no_quote_is_not_acted_on() -> None:
    assert "verbatim" in REVIEW_RULES
    assert "an objection without one is recorded and not acted on" in REVIEW_RULES
    for kind in ("fidelity", "omission", "contradiction", "remark"):
        assert f"`{kind}`" in REVIEW_RULES


def test_a_quote_is_found_with_its_white_space_collapsed(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    found = outcomes(
        request, an_objection(quote="result = provider.charge(order.total)\n return  result.ok")
    )

    assert found == ["open"]


SET_ASIDE = (
    an_objection(kind="remark", observed="The summary is terse."),
    an_objection(file="/Other.sysml"),
    an_objection(file="/Shop/Missing.sysml"),
    an_objection(element="Shop::Till::Refund"),
    an_objection(element=""),
    an_objection(path="services/secret.py"),
    an_objection(path="", quote=""),
    an_objection(),
    an_objection(),
)
"""One objection for each check of a record, then one that passes and its repeat."""


def test_each_check_of_a_record_sets_it_aside_with_its_reason(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    (request.checkout / "Other.sysml").write_text("package Other { part def Till; }\n")

    assert outcomes(request, *SET_ASIDE) == [
        "set aside: a remark is never acted on",
        "set aside: /Other.sysml is not a file this piece of work may write",
        "set aside: /Shop/Missing.sysml is not in this piece of work's files",
        "set aside: Shop::Till::Refund is not an element of /Shop.sysml",
        "set aside: it names no element of /Shop.sysml",
        "set aside: services/secret.py is not a file the walk kept",
        "set aside: it quotes no code",
        "open",
        "set aside: it repeats objection 8",
    ]


def test_a_reason_an_objection_is_set_aside_with_says_no_turn_grader_or_direct(
    tmp_path: Path,
) -> None:
    """The reasons reach the agent in the revision's text."""
    request = a_piece(tmp_path)
    (request.checkout / "Other.sysml").write_text("package Other { part def Till; }\n")

    for outcome in outcomes(request, *SET_ASIDE):
        assert not INTERNAL_WORDS.search(outcome), outcome


def test_an_element_is_matched_as_the_checks_name_elements_never_as_a_word(tmp_path: Path) -> None:
    """A word of the file (a doc, a type it names) is no element of it: the element must be a
    qualified name the file declares, or its last segments."""
    shop = (
        "package Shop {\n    part def Till {\n        doc /* Refund comes later. */\n"
        "        action def Charge;\n    }\n}\n"
    )
    request = a_piece(tmp_path, shop)

    found = outcomes(
        request,
        an_objection(element="Refund"),
        an_objection(element="Till::Charge"),
        an_objection(element="Shop.Till.Charge"),
        an_objection(element="Charg"),
    )

    assert found == [
        "set aside: Refund is not an element of /Shop.sysml",
        "open",
        "open",
        "set aside: Charg is not an element of /Shop.sysml",
    ]


def test_an_omission_names_the_sentence_of_the_stage_text_that_requires_what_is_missing(
    tmp_path: Path,
) -> None:
    """petclinic-4: of its 15 objections, 14 came as omissions, and none named what in the stage's
    text required the missing thing; one called itself not applicable."""
    request = a_piece(tmp_path)

    found = outcomes(
        request,
        an_objection(kind="omission", element="", requires=REQUIRING),
        an_objection(kind="omission", element="", requires=""),
        an_objection(kind="omission", element="", requires="Every part has a cache."),
    )

    assert found == [
        "open",
        "set aside: an omission names no sentence of the stage's text that requires what is "
        "missing",
        "set aside: the sentence it names is not in the stage's text",
    ]


def test_an_omission_may_cite_the_rubric_or_the_review_facts_it_was_given(
    tmp_path: Path,
) -> None:
    """lavalamp-1: five omissions were set aside, each quoting verbatim a sentence of the rubric
    (missing ways in) or of the text MAGE hands the review; code had looked only in the
    instructions and the piece's message."""
    criterion = "Every way in has one action definition, performed by the part that receives it."
    request = replace(a_piece(tmp_path), review_rules=f"- {criterion}\n- Each doc fits the code.")
    handed = "This is the system's own turn: its ports and binds are this turn's to answer."

    found = outcomes(
        request,
        an_objection(kind="omission", element="", requires=criterion),
        an_objection(kind="omission", element="", requires=handed, observed="No bind."),
        an_objection(kind="omission", element="", requires="Every part has a cache."),
        handed=f"MAGE's exact checks: 0 problems.\n\n{handed}",
    )

    assert found == [
        "open",
        "open",
        "set aside: the sentence it names is not in the stage's text",
    ]


def test_the_review_is_told_what_each_kind_is_and_never_to_write_what_does_not_apply() -> None:
    assert "`requires`" in REVIEW_RULES
    assert "the summary, the notes, wording, or what would be better is a `remark`" in REVIEW_RULES
    assert "An objection you yourself find does not apply, do not write" in REVIEW_RULES


def test_the_rules_say_of_an_omissions_element_what_its_type_says() -> None:
    element = Objection.model_fields["element"]

    assert element.default == ""
    assert "(empty, or left out, for an omission)" in REVIEW_RULES
    assert "none for an omission" not in REVIEW_RULES


def test_the_rules_say_of_a_revision_what_the_reviews_type_says() -> None:
    rules = " ".join(REVIEW_RULES.split())
    assert "`needs_revision` with at least one objection in `objections` that is not a remark" in (
        rules
    )
    assert "`satisfied` (its `objections` empty, left out, or remarks only)" in rules


def test_an_omission_needs_no_element_and_a_contradiction_no_quote(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    found = outcomes(
        request,
        an_objection(kind="omission", element="", requires=REQUIRING),
        an_objection(kind="contradiction", path="", quote=""),
    )

    assert found == ["open", "open"]


def test_the_record_keeps_each_typed_objection_whole(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    (kept,) = vetted(request, [Objection(**an_objection())])

    assert kept == an_objection() | {"outcome": "open"}


def test_the_revision_is_told_it_may_decline_an_objection_and_name_the_files_owner() -> None:
    assert "`declined`" in REVISE_TEXT
    assert "`owner`" in REVISE_TEXT


def test_an_objection_set_aside_for_another_pieces_file_is_kept_for_that_file(
    tmp_path: Path,
) -> None:
    request = a_piece(tmp_path)
    (request.checkout / "Root.sysml").write_text("package Root { port def Hardware; }\n")

    first, second = vetted(
        request,
        [
            Objection(**an_objection(file="/Root.sysml")),
            Objection(**an_objection(file="/Nowhere.sysml")),
        ],
    )

    assert first["outcome"] == "set aside: /Root.sysml is not a file this piece of work may write"
    assert first["for"] == "/Root.sysml"
    assert "for" not in second


def test_a_file_the_piece_may_write_or_no_file_is_owned_by_no_one_else(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    (request.checkout / "Root.sysml").write_text("package Root { port def Hardware; }\n")

    assert owned_elsewhere(request, "/Root.sysml") == "/Root.sysml"
    assert owned_elsewhere(request, "Root.sysml") == "/Root.sysml"
    assert owned_elsewhere(request, "/Shop.sysml") is None  # its own
    assert owned_elsewhere(request, "/Missing.sysml") is None
    assert owned_elsewhere(request, "") is None


# --- what MAGE cannot find of an objection, answered at the call (toy-acp-smoke-1) ---------------


def the_kept_runs_piece(tmp_path: Path) -> TurnRequest:
    """Payments' behavior as `kept_review` rebuilds it: its one model file and the code quoted."""
    repository = tmp_path / "repository"
    for path, text in kept_review.CODE.items():
        (repository / path).parent.mkdir(parents=True, exist_ok=True)
        (repository / path).write_text(text)
    request = replace(
        a_request(tmp_path, message_id="behavior/OrderPayments/Payments/behavior.after.0"),
        instructions=STAGE_TEXT,
        result_type=Summary,
        writable=(kept_review.MODEL_FILE,),
        repository=repository,
        kept=frozenset(kept_review.CODE),
    )
    (request.checkout / "OrderPayments").mkdir()
    (request.checkout / "OrderPayments/Payments.sysml").write_text(kept_review.MODEL)
    _write_digests(request.graph_file, repository, request.kept)
    return request


def objections_of(*given: dict[str, Any]) -> list[Objection]:
    return [Objection(**objection) for objection in given]


def test_the_kept_runs_actions_named_with_their_keyword_are_acted_on(tmp_path: Path) -> None:
    request = the_kept_runs_piece(tmp_path)

    found = outcomes(request, *kept_review.OBJECTIONS)

    assert found == [
        "open",
        "open",
        f"set aside: {kept_review.STATEMENT} is not an element of {kept_review.MODEL_FILE}",
    ]


def test_the_kept_runs_statement_is_answered_at_the_call_with_the_files_declared_names(
    tmp_path: Path,
) -> None:
    request = the_kept_runs_piece(tmp_path)

    answer = to_repair(request, objections_of(*kept_review.OBJECTIONS))

    assert answer is not None
    assert (
        f"Objection 3: {kept_review.STATEMENT} is not an element of {kept_review.MODEL_FILE}."
        in answer
    )
    assert "Objection 1" not in answer
    assert "Objection 2" not in answer
    listed = answer[answer.index("Objection 3") :]
    # the names the statement's own words name come first, as the checks name them
    for name in (
        "Payments::RetryProviderCall::attemptLimitReached",
        "Payments::RetryProviderCall::raiseUnreachable",
        "Payments::RetryProviderCall::retryOrRaise",
    ):
        assert name in listed
        assert listed.index(name) < listed.index("Payments::ChargeOrder")
    assert "without its keyword" in answer
    assert "Call `objections` again with every objection" in answer
    assert "`remark`" in answer


def test_the_corrected_statement_leaves_nothing_to_answer_and_is_acted_on(tmp_path: Path) -> None:
    request = the_kept_runs_piece(tmp_path)
    corrected = (kept_review.CHARGE, kept_review.INVOICE, kept_review.CORRECTED_RETRY)

    assert to_repair(request, objections_of(*corrected)) is None
    assert outcomes(request, *corrected) == ["open", "open", "open"]


def test_a_long_list_of_declared_names_is_cut(tmp_path: Path) -> None:
    many = "".join(f"    action def Step{n:03};\n" for n in range(200))
    request = a_piece(tmp_path, f"package Shop {{\n{many}}}\n")

    answer = to_repair(request, objections_of(an_objection(element="Missing")))

    assert answer is not None
    assert "Shop::Step000" in answer
    assert "Shop::Step199" not in answer
    assert "more" in answer


REPAIRABLE = {
    "an element the file does not declare": (
        an_objection(element="Shop::Till::Refund"),
        "Shop::Till::Charge",
    ),
    "no element": (an_objection(element=""), "Shop::Till::Charge"),
    "a code file the walk did not keep": (an_objection(path="services/secret.py"), "kept"),
    "no code": (an_objection(path="", quote=""), "verbatim"),
    "a quote not in the file": (an_objection(quote="return nothing"), "verbatim"),
    "an omission with no sentence": (
        an_objection(kind="omission", element="", requires=""),
        "a sentence of the stage's text",
    ),
    "an omission whose sentence is not in the texts": (
        an_objection(kind="omission", element="", requires="Every part has a cache."),
        "a sentence of the stage's text",
    ),
}
"""For each reason the reviewer can repair, an objection set aside for it and a word of what
would fit."""


@pytest.mark.parametrize("given", list(REPAIRABLE.values()), ids=list(REPAIRABLE))
def test_the_call_is_answered_with_the_reason_the_record_would_keep(
    tmp_path: Path, given: tuple[dict[str, Any], str]
) -> None:
    objection, fits = given
    request = a_piece(tmp_path)

    (outcome,) = outcomes(request, objection)
    answer = to_repair(request, objections_of(objection))

    assert outcome.startswith("set aside: ")
    assert answer is not None
    assert f"Objection 1: {outcome.removeprefix('set aside: ')}." in answer
    assert fits in answer[answer.index("Objection 1") :]


NOT_SENT_BACK = {
    "another piece's file": an_objection(file="/Other.sysml"),
    "a file of the piece it does not hold": an_objection(file="/Shop/Missing.sysml"),
    "a remark": an_objection(kind="remark", element="Nowhere"),
}


@pytest.mark.parametrize("objection", list(NOT_SENT_BACK.values()), ids=list(NOT_SENT_BACK))
def test_what_the_reviewer_cannot_repair_is_not_answered_at_the_call(
    tmp_path: Path, objection: dict[str, Any]
) -> None:
    request = a_piece(tmp_path)
    (request.checkout / "Other.sysml").write_text("package Other { part def Till; }\n")

    assert to_repair(request, objections_of(objection)) is None
    assert outcomes(request, objection)[0].startswith("set aside: ")


def test_a_repeat_is_not_answered_at_the_call(tmp_path: Path) -> None:
    request = a_piece(tmp_path)

    assert to_repair(request, objections_of(an_objection(), an_objection())) is None


def test_an_omission_quoting_what_the_review_was_handed_is_not_answered(tmp_path: Path) -> None:
    request = a_piece(tmp_path)
    handed = "The system's ports are this work's to answer."
    omission = an_objection(kind="omission", element="", requires=handed)

    assert to_repair(request, objections_of(omission), handed) is None
    assert to_repair(request, objections_of(omission)) is not None


def test_the_rules_say_how_to_name_an_element_and_that_mage_answers_once() -> None:
    rules = " ".join(REVIEW_RULES.split())
    assert "without its keyword" in rules
    assert "answers your call once, taking nothing from it," in rules


def test_quote_verification_distinguishes_missing_sidecar_changed_source_and_missing_quote(
    tmp_path: Path,
) -> None:
    # 1. Missing digests.json sidecar fails closed as source_unavailable (not quote-not-found)
    no_sidecar = a_piece(tmp_path / "no_sidecar", seed_digests=False)
    (no_sidecar_kept,) = vetted(no_sidecar, [Objection(**an_objection())])
    no_sidecar_outcome = str(no_sidecar_kept["outcome"])
    assert no_sidecar_outcome.startswith("set aside: ")
    assert "source_unavailable" in no_sidecar_outcome
    assert "the quote is not in" not in no_sidecar_outcome
    assert to_repair(no_sidecar, [Objection(**an_objection())]) is None

    # Policy refusal on unkept file remains "is not a file the walk kept" even without sidecar
    (unkept_kept,) = vetted(no_sidecar, [Objection(**an_objection(path="services/secret.py"))])
    assert unkept_kept["outcome"] == "set aside: services/secret.py is not a file the walk kept"

    # 2. Corrupted digests.json sidecar fails closed as source_unavailable
    bad_sidecar = a_piece(tmp_path / "bad_sidecar", seed_digests=False)
    bad_sidecar.graph_file.parent.mkdir(parents=True, exist_ok=True)
    bad_sidecar.graph_file.with_name("digests.json").write_text("{corrupt", encoding="utf-8")
    (bad_kept,) = vetted(bad_sidecar, [Objection(**an_objection())])
    assert "source_unavailable" in str(bad_kept["outcome"])

    # 3. Live code modified after freeze -> source_changed (not quote-not-found or open)
    drifted = a_piece(tmp_path / "drifted")
    (drifted.repository / "services" / "till.py").write_text(
        "def charge(order):\n    return True\n", encoding="utf-8"
    )
    (drifted_kept,) = vetted(drifted, [Objection(**an_objection())])
    drifted_outcome = str(drifted_kept["outcome"])
    assert drifted_outcome.startswith("set aside: ")
    assert "source_changed" in drifted_outcome
    assert "the quote is not in" not in drifted_outcome
    assert to_repair(drifted, [Objection(**an_objection())]) is None

    # 4. Verified frozen bytes with missing quote -> "the quote is not in services/till.py"
    verified = a_piece(tmp_path / "verified")
    (miss_kept,) = vetted(verified, [Objection(**an_objection(quote="return nothing"))])
    assert miss_kept["outcome"] == "set aside: the quote is not in services/till.py"
    assert to_repair(verified, [Objection(**an_objection(quote="return nothing"))]) is not None
