"""What a specification's files state, as a revision may not lose it (ruling R43, D4): its
properties, its scenarios, its `@code` ties and the verdicts its last check found violated
(`spec_state`). A revision that loses one, with no new tie on what takes its place, is dropped
(`lost`). What a session's review does with a revision `lost` refuses is held in
`test_reviewing.py`."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from mage_core.agents import CheckedVerdict, TurnRequest
from mage_core.testing.agents import a_request
from mage_infra.agents import spec_state as spec_state_mod
from mage_infra.agents.review import Objection, vetted
from mage_infra.agents.spec_state import SpecState, lost, spec_state
from pydantic import BaseModel


class Summary(BaseModel):
    summary: str


CODE = "def charge(order):\n    result = provider.charge(order.total)\n    return result.ok\n"


def an_objection(**changes: Any) -> Objection:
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
    return Objection(**(objection | changes))


def a_turn(tmp_path: Path, *, seed_digests: bool = True) -> TurnRequest:
    repository = tmp_path / "repository"
    (repository / "services").mkdir(parents=True)
    till = repository / "services/till.py"
    till.write_text(CODE)
    request = replace(
        a_request(tmp_path, message_id="behavior/Shop/behavior.after.0", message="Go."),
        instructions="You write the behavior of one part.",
        result_type=Summary,
        writable=("/Shop.sysml", "/Shop/*.sysml"),
        repository=repository,
        kept=frozenset({"services/till.py"}),
        code_files=("services/till.py",),
    )
    if seed_digests:
        digests = {"services/till.py": hashlib.sha256(till.read_bytes()).hexdigest()}
        request.graph_file.parent.mkdir(parents=True, exist_ok=True)
        request.graph_file.with_name("digests.json").write_text(
            json.dumps(digests, sort_keys=True), encoding="utf-8"
        )
    return request


def test_a_property_gone_with_no_new_tie_is_lost_and_a_state_kept_whole_is_not() -> None:
    accepted = SpecState(frozenset({"Paid"}), frozenset(), {}, frozenset(), frozenset())
    revised = SpecState(frozenset(), frozenset(), {}, frozenset(), frozenset())

    assert lost(accepted, revised) == (
        "it removed the property Paid without a new `@code` tie on what takes its place"
    )
    assert lost(accepted, accepted) is None


# --- a specification's revision -------------------------------------------------------------------

FILL = "/Shop/Till/TillFill.tla"
ACCEPTED_FILL = (
    "---- MODULE TillFill ----\n"
    "\\* @model Paid Till::Till\n"
    "\\* @requirement Paid paidOrder\n"
    "Paid == TRUE\n"
    "\\* @model Charged Till::Charge\n"
    "\\* @requirement Charged paidOrder\n"
    "Charged == TRUE\n"
    '\\* @assumption concurrent "two tills at once"\n'
    "====\n"
)
PAID = "\\* @model Paid Till::Till\n\\* @requirement Paid paidOrder\nPaid == TRUE\n"
WITHOUT_PAID = ACCEPTED_FILL.replace(PAID, "")
TIE = '\\* @code {} services/till.py charge "return result.ok"\n'


def a_spec_turn(tmp_path: Path) -> TurnRequest:
    return replace(
        a_turn(tmp_path),
        message_id="specification/Shop/Till/specification.after.0",
        writable=("/Shop/Till/*Fill.tla",),
    )


def found(*violated: str) -> Any:
    """What the checks found of the files: each of `violated` violated under the base cfg."""

    async def verdicts(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return tuple(CheckedVerdict(name, "TillFill.cfg", "violated") for name in violated)

    return verdicts


async def lost_by(
    request: TurnRequest, revised: str, before: Any, after: Any | None = None
) -> str | None:
    """Why a revision of `ACCEPTED_FILL` to `revised` is dropped (None: it is kept): the state
    of the accepted Fill as the checks found it (`before`), then of the revised one (`after`,
    `before` when none is given)."""
    fill = request.checkout / FILL.lstrip("/")
    fill.parent.mkdir(parents=True, exist_ok=True)
    fill.write_text(ACCEPTED_FILL)
    accepted = await spec_state(request, before)
    fill.write_text(revised)
    return lost(accepted, await spec_state(request, after or before))


async def test_a_specification_revision_that_deletes_a_violated_property_is_dropped(
    tmp_path: Path,
) -> None:
    why = await lost_by(a_spec_turn(tmp_path), WITHOUT_PAID, found("Paid"), found())

    assert why is not None
    assert why.startswith("it removed the property Paid")
    assert "the violated verdict of Paid under TillFill.cfg" in why


async def test_a_specification_revision_that_drops_a_scenario_is_dropped(tmp_path: Path) -> None:
    revised = ACCEPTED_FILL.replace('\\* @assumption concurrent "two tills at once"\n', "")

    why = await lost_by(a_spec_turn(tmp_path), revised, found())

    assert why is not None
    assert why.startswith("it removed the scenario concurrent")


async def test_a_violation_that_disappears_with_the_property_is_dropped(tmp_path: Path) -> None:
    revised = ACCEPTED_FILL.replace("Paid == TRUE", "Paid == FALSE")

    why = await lost_by(a_spec_turn(tmp_path), revised, found("Paid"), found())

    assert why == (
        "it removed the violated verdict of Paid under TillFill.cfg without a new `@code` tie on "
        "what takes its place"
    )


async def test_a_new_code_tie_on_another_element_does_not_justify_a_removal(
    tmp_path: Path,
) -> None:
    tied_elsewhere = WITHOUT_PAID.replace("====\n", TIE.format("Charged") + "====\n")

    why = await lost_by(a_spec_turn(tmp_path), tied_elsewhere, found("Paid"), found())

    assert why is not None
    assert why.startswith("it removed the property Paid")


async def test_a_property_replaced_by_one_tied_to_the_code_of_the_same_element_is_kept(
    tmp_path: Path,
) -> None:
    replaced = WITHOUT_PAID.replace(
        "====\n",
        "\\* @model PaidOnce Till::Till\n\\* @requirement PaidOnce paidOrder\n"
        + TIE.format("PaidOnce")
        + "PaidOnce == TRUE\n====\n",
    )

    assert await lost_by(a_spec_turn(tmp_path), replaced, found("Paid"), found()) is None


async def test_a_violation_cleared_by_a_new_tie_on_its_own_property_is_kept(
    tmp_path: Path,
) -> None:
    guarded = ACCEPTED_FILL.replace("Paid == TRUE", TIE.format("Paid") + "Paid == FALSE")

    assert await lost_by(a_spec_turn(tmp_path), guarded, found("Paid"), found()) is None


async def test_spec_state_reads_verdicts_only_from_spec_verdicts_data(
    tmp_path: Path,
) -> None:
    request = a_spec_turn(tmp_path)

    async def verdicts_violated(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return (CheckedVerdict("Paid", "TillFill.cfg", "violated"),)

    async def verdicts_holds(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return (CheckedVerdict("Paid", "TillFill.cfg", "holds"),)

    why = await lost_by(
        request,
        ACCEPTED_FILL.replace("Paid == TRUE", "Paid == FALSE"),
        verdicts_violated,
        verdicts_holds,
    )
    assert why == (
        "it removed the violated verdict of Paid under TillFill.cfg without a new `@code` tie on "
        "what takes its place"
    )


def test_spec_state_removes_refine_text_and_second_look() -> None:
    assert not hasattr(spec_state_mod, "REFINE_TEXT")
    assert spec_state_mod.kept is not None


def test_an_objection_on_a_fill_names_one_of_its_operators(tmp_path: Path) -> None:
    request = a_spec_turn(tmp_path)
    fill = request.checkout / FILL.lstrip("/")
    fill.parent.mkdir(parents=True, exist_ok=True)
    fill.write_text(ACCEPTED_FILL)

    kept = vetted(
        request,
        [
            an_objection(file=FILL, element="Paid"),
            an_objection(file=FILL, element="paidOrder"),  # a word of a tag, no operator
        ],
    )

    assert [objection["outcome"] for objection in kept] == [
        "open",
        f"set aside: paidOrder is not an element of {FILL}",
    ]


def test_an_objection_without_digests_sidecar_fails_closed_as_source_unavailable(
    tmp_path: Path,
) -> None:
    request = replace(
        a_turn(tmp_path, seed_digests=False),
        message_id="specification/Shop/Till/specification.after.0",
        writable=("/Shop/Till/*Fill.tla",),
    )
    fill = request.checkout / FILL.lstrip("/")
    fill.parent.mkdir(parents=True, exist_ok=True)
    fill.write_text(ACCEPTED_FILL)

    (kept,) = vetted(request, [an_objection(file=FILL, element="Paid")])

    assert "source_unavailable" in str(kept["outcome"])


async def test_spec_state_prefers_spec_verdicts_and_detects_lost_violation(tmp_path: Path) -> None:
    request = a_spec_turn(tmp_path)

    async def verdicts_violated(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return (CheckedVerdict("Paid", "TillFill.cfg", "violated"),)

    async def verdicts_holds(_checkout: Path) -> tuple[CheckedVerdict, ...]:
        return (CheckedVerdict("Paid", "TillFill.cfg", "holds"),)

    why = await lost_by(
        request,
        ACCEPTED_FILL.replace("Paid == TRUE", "Paid == FALSE"),
        verdicts_violated,
        verdicts_holds,
    )
    assert why == (
        "it removed the violated verdict of Paid under TillFill.cfg without a new `@code` tie on "
        "what takes its place"
    )
