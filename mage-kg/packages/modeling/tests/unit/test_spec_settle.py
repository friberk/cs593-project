"""Every property of a violated cfg is settled (Q1, part B, ADR 0059): a cfg whose run is
violated runs again without the properties found violated, until a run holds, every property is
violated, or the cfg's one deadline for the whole sequence is spent (hand-built runs)."""

from typing import Literal

from mage_core.specs import SpecConfig, SpecRun, TraceStep
from mage_modeling.specs.settle import settle

CFG = SpecConfig(
    "Billing_concurrent",
    "SPECIFICATION Spec\n"
    "CONSTANTS\n"
    "    Req <- Scenario_concurrent_Req\n"
    "INVARIANT InvoiceNumbersUnique\n"
    "INVARIANT InvoicesHaveANumber\n"
    "PROPERTY AgentKeepsGenerated\n"
    "PROPERTY EveryInvoiceKept\n"
    "CHECK_DEADLOCK FALSE\n",
)


def _run(
    outcome: Literal["holds", "violated", "incomplete", "error"],
    violated: str | None = None,
    *,
    seconds: float = 1.0,
) -> SpecRun:
    trace = (TraceStep("Initial predicate", {}),) if violated else ()
    kind = "invariant" if violated else None
    return SpecRun(CFG.name, outcome, violated, kind, trace, {}, 10, 8, 4, seconds, "")


class Checker:
    """Answers each cfg's text with the next of its runs, and keeps what it was asked."""

    def __init__(self, *runs: SpecRun) -> None:
        self.runs = list(runs)
        self.asked: list[tuple[SpecConfig, float]] = []

    async def __call__(self, config: SpecConfig, deadline_s: float) -> SpecRun:
        self.asked.append((config, deadline_s))
        return self.runs.pop(0)


async def test_a_run_that_holds_is_the_whole_sequence() -> None:
    check = Checker(_run("holds"))

    assert await settle(check, CFG, 60.0) == (_run("holds"),)


async def test_a_violated_run_runs_again_without_the_property_it_broke() -> None:
    check = Checker(_run("violated", "InvoiceNumbersUnique"), _run("holds"))

    runs = await settle(check, CFG, 60.0)

    assert [r.outcome for r in runs] == ["violated", "holds"]
    [(first, _), (again, _)] = check.asked
    assert first == CFG
    assert again.name == CFG.name
    assert again.text == CFG.text.replace("INVARIANT InvoiceNumbersUnique\n", "")


async def test_two_violated_properties_are_each_found_by_a_run_of_their_own() -> None:
    check = Checker(
        _run("violated", "InvoiceNumbersUnique"),
        _run("violated", "EveryInvoiceKept"),
        _run("holds"),
    )

    runs = await settle(check, CFG, 60.0)

    assert [r.violated for r in runs] == ["InvoiceNumbersUnique", "EveryInvoiceKept", None]
    last = check.asked[-1][0].text
    assert "InvoiceNumbersUnique" not in last
    assert "EveryInvoiceKept" not in last
    assert "INVARIANT InvoicesHaveANumber\n" in last
    assert "PROPERTY AgentKeepsGenerated\n" in last


async def test_one_deadline_holds_the_whole_sequence_and_a_run_it_cuts_ends_it() -> None:
    check = Checker(
        _run("violated", "InvoiceNumbersUnique", seconds=45.0),
        _run("incomplete", seconds=15.0),
    )

    runs = await settle(check, CFG, 60.0)

    assert [r.outcome for r in runs] == ["violated", "incomplete"]
    assert [deadline for _, deadline in check.asked] == [60.0, 15.0]


async def test_a_deadline_spent_by_the_first_run_runs_nothing_more() -> None:
    check = Checker(_run("violated", "InvoiceNumbersUnique", seconds=60.0))

    runs = await settle(check, CFG, 60.0)

    assert len(runs) == 1
    assert len(check.asked) == 1


async def test_a_cfg_left_with_only_the_hold_runs_nothing_more() -> None:
    only = SpecConfig(
        "Billing_test_issues",
        "SPECIFICATION Spec\nINVARIANT NotOutcome_issues\nCHECK_DEADLOCK FALSE\n",
    )
    check = Checker(_run("violated", "NotOutcome_issues"))

    assert len(await settle(check, only, 60.0)) == 1
    held = SpecConfig(
        "Billing",
        "SPECIFICATION Spec\nINVARIANT P\nPROPERTY AgentKeepsGenerated\nCHECK_DEADLOCK FALSE\n",
    )
    check = Checker(_run("violated", "P"))

    assert len(await settle(check, held, 60.0)) == 1


async def test_a_broken_hold_an_error_or_a_cut_first_run_runs_nothing_more() -> None:
    for first in (
        _run("violated", "AgentKeepsGenerated"),
        _run("error"),
        _run("incomplete"),
    ):
        check = Checker(first)

        assert await settle(check, CFG, 60.0) == (first,)


async def test_a_violation_of_no_property_left_in_the_cfg_runs_nothing_more() -> None:
    # a run that names what the cfg no longer checks has made no progress: nothing to take out
    check = Checker(
        _run("violated", "InvoiceNumbersUnique"),
        _run("violated", "InvoiceNumbersUnique"),
        _run("holds"),
    )

    runs = await settle(check, CFG, 60.0)

    assert len(runs) == 2


async def test_temporal_properties_tlc_could_not_tell_apart_are_taken_out_together() -> None:
    check = Checker(_run("violated", "EveryInvoiceKept, InvoicesHaveANumber"), _run("holds"))

    await settle(check, CFG, 60.0)

    again = check.asked[1][0].text
    assert "EveryInvoiceKept" not in again
    assert "InvoicesHaveANumber" not in again
    assert "INVARIANT InvoiceNumbersUnique\n" in again
