"""What fails a turn of a specification, and what is only reported (hand-built runs)."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Literal

import pytest
from mage_core.specs import SpecOperator, SpecProblem, SpecReading, SpecRun, TraceStep
from mage_core.sysml import SysmlDocument
from mage_modeling.owed import SPECIFICATION_OWED
from mage_modeling.specs import PartSpec
from mage_modeling.specs.verdicts import (
    Verdict,
    run_problems,
    stops_the_others,
    verdicts,
)

MODULE = "Billing"
PATH = "Billing/Billing.tla"
MODELS = {"IssueInvoice_issue": "Billing::IssueInvoice::issue", "Idle": "Billing::Idle"}


def _run(
    config: str = MODULE,
    outcome: Literal["holds", "violated", "incomplete", "error"] = "holds",
    *,
    violated: str | None = None,
    kind: Literal["invariant", "action property", "temporal property"] | None = None,
    trace: tuple[TraceStep, ...] = (),
    coverage: Mapping[str, int] | None = None,
    message: str = "",
) -> SpecRun:
    return SpecRun(
        config,
        outcome,
        violated,
        kind,
        trace,
        {"IssueInvoice_issue": 3} if coverage is None else coverage,
        10,
        8,
        4,
        1.0,
        message,
    )


def _op(name: str, line: int, calls: tuple[str, ...] = ()) -> SpecOperator:
    return SpecOperator(name, 1, line, frozenset(), frozenset(), frozenset(calls))


def _spec(
    *runs: SpecRun,
    problems: tuple[SpecProblem, ...] = (),
    operators: tuple[SpecOperator, ...] = (_op("IssueInvoice_issue", 42),),
) -> PartSpec:
    reading = SpecReading(MODULE, (), (), (), operators)
    return PartSpec(
        "Billing::Billing", MODULE, (SysmlDocument(PATH, ""),), reading, problems, tuple(runs)
    )


def _codes(spec: PartSpec) -> list[str]:
    return [p.code for p in run_problems(spec, MODELS, deadline_s=60.0)]


def test_a_clean_base_run_has_no_problems() -> None:
    assert _codes(_spec(_run())) == []


def test_spec_invalid_from_the_checkers_problems() -> None:
    spec = _spec(problems=(SpecProblem("Billing/BillingFill.tla", 7, "Unknown operator foo"),))
    [p] = run_problems(spec, MODELS, deadline_s=60.0)
    assert (p.code, p.where) == ("spec-invalid", "Billing/BillingFill.tla:7")
    assert "Unknown operator foo" in p.message


def test_incomplete_base_run_tells_the_agent_to_lower_its_bounds_and_names_the_deadline() -> None:
    [p] = run_problems(_spec(_run(outcome="incomplete")), MODELS, deadline_s=60.0)
    assert p.code == "spec-check-incomplete"
    assert "lower" in p.message.lower()
    assert "60" in p.message
    # `mtk-dq6.55`: "incomplete" is a deadline, with the states reached
    assert "having reached 10 states (8 distinct, depth 4)" in p.message


def test_errored_base_run_is_an_error_of_the_check_and_shows_the_checkers_message() -> None:
    """`mtk-dq6.55`: a TLC error is never reported as "incomplete"."""
    [p] = run_problems(_spec(_run(outcome="error", message="TLC crashed")), MODELS, deadline_s=60.0)
    assert p.code == "spec-check-error"
    assert p.message.startswith("TLC crashed")
    assert MODULE in p.message
    assert "lower" not in p.message.lower()
    assert "within" not in p.message.lower()
    assert "60" not in p.message


def test_an_evaluation_error_puts_tlcs_diagnostic_first_and_names_the_hook() -> None:
    diagnostic = (
        "Successor state is not completely specified by action IssueInvoice_takeRequest "
        "of the next-state relation. The following variable is not assigned: loaded.\n"
        "The behavior up to this point is:"
    )
    spec = _spec(
        _run(outcome="error", message=diagnostic),
        operators=(
            _op("IssueInvoice_takeRequest", 21, ("IssueInvoice_takeRequest_Effect",)),
            _op("IssueInvoice_takeRequest_Effect", 31),
        ),
    )
    [p] = run_problems(spec, MODELS, deadline_s=60.0)
    assert p.code == "spec-check-error"
    assert p.message.startswith(
        "Successor state is not completely specified by action IssueInvoice_takeRequest"
    )
    assert "loaded" in p.message
    assert "IssueInvoice_takeRequest_Effect" in p.message
    assert "lower" not in p.message.lower()
    assert "within" not in p.message.lower()


def test_an_evaluation_error_in_an_agents_own_action_names_that_action() -> None:
    diagnostic = (
        "Successor state is not completely specified by action IssueInvoice_Load "
        "of the next-state relation. The following variable is not assigned: counter.\n"
        "The behavior up to this point is:"
    )
    spec = _spec(
        _run(outcome="error", message=diagnostic),
        operators=(_op("IssueInvoice_Load", 45),),
    )
    [p] = run_problems(spec, MODELS, deadline_s=60.0)
    assert p.code == "spec-check-error"
    assert p.message.startswith(
        "Successor state is not completely specified by action IssueInvoice_Load"
    )
    assert "check IssueInvoice_Load" in p.message
    assert "lower" not in p.message.lower()


def test_an_evaluation_error_at_a_fill_line_names_the_enclosing_fill_hook() -> None:
    fill = (
        "---- MODULE BillingFill ----\n"
        "EXTENDS BillingState\n"
        "IssueInvoice_takeRequest_Guard(p, m) == m.missing = 1\n"
        "====\n"
    )
    diagnostic = (
        "TLC threw an unexpected exception. Attempted to select nonexistent field "
        '"missing" from the record [req |-> "r1"] line 3, col 41 to line 3, col 49 '
        "of module BillingFill"
    )
    spec = PartSpec(
        "Billing::Billing",
        MODULE,
        (SysmlDocument(PATH, ""), SysmlDocument("Billing/BillingFill.tla", fill)),
        SpecReading(MODULE, (), (), (), (_op("IssueInvoice_takeRequest_Guard", 3),)),
        (),
        (_run(outcome="error", message=diagnostic),),
    )
    [p] = run_problems(spec, MODELS, deadline_s=60.0)
    assert p.code == "spec-check-error"
    assert p.message.startswith("TLC threw an unexpected exception.")
    assert "IssueInvoice_takeRequest_Guard" in p.message
    assert "lower" not in p.message.lower()


def test_a_compositions_base_run_past_its_deadline_is_no_problem() -> None:
    # its agent cannot fix a state space the leaves' agents wrote: the run is only unchecked
    spec = _spec(_run(outcome="incomplete"), _run(f"{MODULE}_lostReply", "incomplete"))

    assert run_problems(spec, MODELS, deadline_s=300.0, composition=True) == []
    assert {v.result for v in verdicts(spec, ["Safe"], {"lostReply": "a lost reply"})} == {
        "unchecked"
    }


def test_a_compositions_base_run_that_errs_is_still_a_problem() -> None:
    spec = _spec(_run(outcome="error", message="Unknown operator Checkout_answered"))

    [p] = run_problems(spec, MODELS, deadline_s=300.0, composition=True)

    assert p.code == "spec-check-error"
    assert "Checkout_answered" in p.message


def test_a_leafs_base_run_past_its_deadline_stays_a_problem_by_default() -> None:
    assert _codes(_spec(_run(outcome="incomplete"))) == ["spec-check-incomplete"]


def test_a_broken_hold_names_the_last_action_of_the_trace() -> None:
    run = _run(
        outcome="violated",
        violated="AgentKeepsGenerated",
        kind="action property",
        trace=(TraceStep("Init", {}), TraceStep("AgentNext", {})),
    )
    [p] = run_problems(_spec(run), MODELS, deadline_s=60.0)
    assert p.code == "spec-hold-broken"
    assert "AgentNext" in p.message


def test_a_scenario_that_breaks_the_hold_fails_the_turn() -> None:
    run = _run(
        f"{MODULE}_retry",
        outcome="violated",
        violated="AgentKeepsGenerated",
        kind="action property",
        trace=(TraceStep("Init", {}), TraceStep("AgentNext", {})),
    )
    [p] = run_problems(_spec(_run(), run), MODELS, deadline_s=60.0)
    assert p.code == "spec-hold-broken"
    assert f"{MODULE}_retry" in p.message


def test_every_kind_of_run_that_did_not_finish_is_a_problem_of_the_turn() -> None:
    for config in (f"{MODULE}_retry", f"{MODULE}_test_paid", f"{MODULE}_premise_Safe"):
        for outcome in ("incomplete", "error"):
            [p] = run_problems(
                _spec(_run(), _run(config, outcome, message="stopped")), MODELS, deadline_s=60.0
            )
            code = "spec-check-unfinished" if outcome == "incomplete" else "spec-check-error"
            assert p.code == code, (config, outcome)
            assert config in p.message


def test_a_checks_own_cfg_past_its_deadline_is_that_checks_obligation_and_names_its_bounds() -> (
    None
):
    """`mtk-dq6.55`: the base past its deadline is validity (`spec-check-incomplete`); a
    scenario's, a test outcome's or a premise's own cfg past its deadline, while the base holds,
    is that one check's obligation, which may be left open, with the states it reached and the
    bounds it raised: the rest of the specification is kept."""
    raised = (_op("IssueInvoice_issue", 42), _op("TestBound_paid_Req", 50))
    spec = _spec(_run(), _run(f"{MODULE}_test_paid", "incomplete"), operators=raised)

    [p] = run_problems(spec, MODELS, deadline_s=20.0)

    assert p.code == "spec-check-unfinished"
    assert p.message.startswith(
        f"the check of {MODULE}_test_paid did not finish within 20 seconds: deadline at 10 "
        "states (8 distinct, depth 4), with the bounds it raises: TestBound_paid_Req."
    )
    assert "spec-check-unfinished" in SPECIFICATION_OWED
    assert "spec-check-incomplete" not in SPECIFICATION_OWED


def test_an_unfinished_scenario_names_what_it_ran() -> None:
    """Q1, part C (ADR 0059): each action with its number of instances (none for an action the
    scenario does not raise), and the number of requests."""

    def written(name: str, elements: int | None) -> SpecOperator:
        return replace(_op(name, 1), elements=elements)

    operators = (
        written("Bound_IssueInvoiceInst", 1),
        written("Bound_RefundInst", 1),
        written("Bound_Req", 1),
        written("Scenario_concurrent_IssueInvoiceInst", 2),
        written("Scenario_concurrent_Req", 3),
    )
    reading = SpecReading(MODULE, (), ("IssueInvoiceInst", "RefundInst", "Req"), (), operators)
    run = _run(f"{MODULE}_concurrent", "incomplete")
    spec = replace(_spec(_run(), run), reading=reading)

    [p] = run_problems(spec, MODELS, deadline_s=20.0)

    assert "It ran IssueInvoice with 2 instances, Refund with none, and 3 requests." in p.message, (
        p.message
    )


def test_an_unfinished_check_says_where_a_bound_is_no_set_written_out() -> None:
    operators = (
        replace(_op("Bound_IssueInvoiceInst", 1), elements=None),
        replace(_op("Bound_Req", 1), elements=1),
    )
    reading = SpecReading(MODULE, (), ("IssueInvoiceInst", "Req"), (), operators)
    run = _run(f"{MODULE}_test_paid", "incomplete")
    spec = replace(_spec(_run(), run), reading=reading)

    [p] = run_problems(spec, MODELS, deadline_s=20.0)

    assert "It ran IssueInvoice with Bound_IssueInvoiceInst, and 1 request." in p.message


def test_an_unnamed_temporal_violation_is_not_the_hold() -> None:
    # TLC names a broken hold (an action property); a temporal violation it cannot name is
    # every PROPERTY of the cfg, the hold among them
    run = _run(
        outcome="violated", violated="AgentKeepsGenerated, Reaches", kind="temporal property"
    )
    assert _codes(_spec(run)) == []


def test_an_action_never_taken_is_unreached_and_names_the_sysml_step() -> None:
    run = _run(coverage={"IssueInvoice_issue": 0})
    [p] = run_problems(_spec(run), MODELS, deadline_s=60.0)
    assert (p.code, p.where) == ("spec-step-unreached", f"{PATH}:42")
    assert "Billing::IssueInvoice::issue" in p.message


AGENT = (_op("IssueInvoice_issue", 42), _op("AgentNext", 50, ("Idle",)), _op("Idle", 51))
"""A leaf whose agent wrote one action of its own, `Idle`, which its `AgentNext` takes."""


def test_an_agent_action_a_scenario_takes_is_reached() -> None:
    base = _run(coverage={"IssueInvoice_issue": 3, "Idle": 0})
    lost = _run("Billing_lost", "violated", violated="Once", coverage={"Idle": 2})
    assert _codes(_spec(base, lost, operators=AGENT)) == []


def test_an_agent_action_no_run_takes_is_unreached_in_the_base() -> None:
    base = _run(coverage={"IssueInvoice_issue": 3, "Idle": 0})
    lost = _run("Billing_lost", "violated", violated="Once", coverage={"Idle": 0})
    [p] = run_problems(_spec(base, lost, operators=AGENT), MODELS, deadline_s=60.0)
    assert (p.code, p.where) == ("spec-step-unreached", f"{PATH}:51")
    assert "base run or any scenario" in p.message


def _refund_lost(*scenarios: tuple[str, str]) -> SpecReading:
    """A leaf whose agent wrote `Refund_Lose`, an action of `Refund`'s instances; each scenario
    `(name, action)` sets the instances of that action."""
    operators = (
        _op("ChargeOrder_charge", 40),
        _op("AgentNext", 50, ("Refund_Lose",)),
        _op("Refund_Lose", 51),
        _op("Bound_ChargeOrderInst", 60),
        _op("Bound_RefundInst", 61),
        *(_op(f"Scenario_{s}_{a}Inst", 70) for s, a in scenarios),
    )
    return SpecReading(MODULE, (), ("ChargeOrderInst", "RefundInst"), (), operators)


LOSE_MODELS = {"Refund_Lose": "Payments::Refund", "ChargeOrder_charge": "Payments::ChargeOrder"}


def _lose_unreached(reading: SpecReading, *scenarios: str) -> list[str]:
    base = _run(coverage={"ChargeOrder_charge": 2, "Refund_Lose": 0})
    runs = [_run(f"{MODULE}_{s}", coverage={"ChargeOrder_charge": 4}) for s in scenarios]
    spec = replace(_spec(base, *runs), reading=reading)
    found = run_problems(spec, LOSE_MODELS, deadline_s=60.0)
    return [p.message for p in found if p.code == "spec-step-unreached"]


def test_an_agent_action_whose_action_every_scenario_leaves_at_no_instance_names_the_remedy() -> (
    None
):
    """Q1 fix round (ADR 0059): part A left it out, so the words say so and name the remedy."""
    reading = _refund_lost(("lost", "ChargeOrder"), ("two", "ChargeOrder"))

    assert _lose_unreached(reading, "lost", "two") == [
        "the action Refund_Lose is never taken in the base run or any scenario: its step "
        "Payments::Refund cannot be reached. A scenario runs only the actions whose Inst it "
        "sets, and lost and two set none of Refund (RefundInst = {}): the scenario meant to "
        "reach Refund_Lose must set Scenario_<s>_RefundInst too."
    ]


def test_an_agent_action_a_scenario_ran_with_its_instances_keeps_the_words_of_its_guard() -> None:
    reading = _refund_lost(("lost", "ChargeOrder"), ("refund", "Refund"))

    assert _lose_unreached(reading, "lost", "refund") == [
        "the action Refund_Lose is never taken in the base run or any scenario: its step "
        "Payments::Refund cannot be reached. Loosen its guard or its predecessors' effects."
    ]


def test_a_test_outcome_s_run_does_not_reach_an_agent_action() -> None:
    base = _run(coverage={"IssueInvoice_issue": 3, "Idle": 0})
    outcome = _run("Billing_test_one", "violated", violated="NotOutcome_one", coverage={"Idle": 4})
    assert _codes(_spec(base, outcome, operators=AGENT)) == ["spec-step-unreached"]


def test_a_generated_step_a_scenario_takes_is_still_unreached_in_the_base() -> None:
    base = _run(coverage={"IssueInvoice_issue": 0, "Idle": 1})
    lost = _run("Billing_lost", "violated", violated="Once", coverage={"IssueInvoice_issue": 5})
    [p] = run_problems(_spec(base, lost, operators=AGENT), MODELS, deadline_s=60.0)
    assert (p.code, p.where) == ("spec-step-unreached", f"{PATH}:42")


def test_a_composition_holds_no_wrapper_of_a_leaf_s_agent_actions() -> None:
    """The leaf's own check holds them: a wrapper around a leaf's `AgentNext == FALSE` is never
    taken, and is no step of the model."""
    wrappers = (
        _op("IssueInvoice_issue", 42),
        _op("AgentNext", 60, ("Leaf_AgentNext",)),
        _op("Leaf_AgentNext", 61),
    )
    models = {**MODELS, "Leaf_AgentNext": "Billing::Billing"}
    base = _run(coverage={"IssueInvoice_issue": 0, "Leaf_AgentNext": 0})
    found = run_problems(_spec(base, operators=wrappers), models, deadline_s=60.0, composition=True)
    assert [(p.code, p.where) for p in found] == [("spec-step-unreached", f"{PATH}:42")]


def test_unreached_steps_are_not_judged_on_an_incomplete_base_run() -> None:
    run = _run(outcome="incomplete", coverage={"IssueInvoice_issue": 0})
    assert _codes(_spec(run)) == ["spec-check-incomplete"]


def test_a_test_outcome_that_holds_is_not_admitted() -> None:
    run = _run(f"{MODULE}_test_paid", outcome="holds")
    [p] = run_problems(_spec(_run(), run), MODELS, deadline_s=60.0)
    assert p.code == "spec-test-outcome-not-admitted"
    assert "paid" in p.message


def test_a_test_outcome_that_is_violated_is_reachable_and_fine() -> None:
    run = _run(
        f"{MODULE}_test_paid", outcome="violated", violated="NotOutcome_paid", kind="invariant"
    )
    assert _codes(_spec(_run(), run)) == []


def test_a_premise_that_holds_is_unreached() -> None:
    run = _run(f"{MODULE}_premise_Safe", outcome="holds")
    [p] = run_problems(_spec(_run(), run), MODELS, deadline_s=60.0)
    assert p.code == "spec-premise-unreached"
    assert "Safe" in p.message


def test_a_violated_property_is_a_verdict_and_no_problem() -> None:
    run = _run(
        outcome="violated",
        violated="NoDoubleCharge",
        kind="invariant",
        trace=(TraceStep("Init", {}), TraceStep("IssueInvoice_issue", {"x": "1"})),
    )
    spec = _spec(run)
    assert _codes(spec) == []
    by_property = {v.property: v for v in verdicts(spec, ["NoDoubleCharge", "Paid"], {})}
    assert by_property["NoDoubleCharge"].result == "violated"
    assert by_property["NoDoubleCharge"].trace == run.trace
    assert by_property["Paid"].result == "unchecked"


def test_a_temporal_violation_with_one_property_beside_the_hold_is_that_propertys() -> None:
    run = _run(
        outcome="violated",
        violated="AgentKeepsGenerated, Reaches",
        kind="temporal property",
        trace=(TraceStep("Initial predicate", {}), TraceStep("Stuttering", {})),
    )
    by_property = {v.property: v for v in verdicts(_spec(run), ["Reaches", "Small"], {})}
    assert by_property["Reaches"].result == "violated"
    assert by_property["Reaches"].trace == run.trace
    assert by_property["Small"].result == "unchecked"


def test_a_temporal_violation_that_names_several_properties_leaves_each_unchecked() -> None:
    run = _run(
        outcome="violated",
        violated="AgentKeepsGenerated, Reaches, Ends",
        kind="temporal property",
    )
    assert {v.result for v in verdicts(_spec(run), ["Reaches", "Ends"], {})} == {"unchecked"}


def test_a_run_that_holds_gives_every_property_a_holding_verdict() -> None:
    vs = verdicts(_spec(_run()), ["A", "B"], {})
    assert [(v.property, v.result, v.states) for v in vs] == [
        ("A", "holds", 10),
        ("B", "holds", 10),
    ]
    assert vs[0].scenario == "base"
    assert vs[0].assumptions == ()


def test_a_scenarios_verdict_carries_its_assumption() -> None:
    run = _run(f"{MODULE}_retry", outcome="violated", violated="A", kind="invariant")
    [v] = [
        v
        for v in verdicts(_spec(_run(), run), ["A"], {"retry": "a card is declined once"})
        if v.scenario == "retry"
    ]
    assert (v.config, v.scenario, v.assumptions) == (
        f"{MODULE}_retry",
        "retry",
        ("a card is declined once",),
    )
    assert v.result == "violated"


def test_an_incomplete_scenario_is_unchecked() -> None:
    run = _run(f"{MODULE}_retry", outcome="incomplete")
    vs = [v for v in verdicts(_spec(run), ["A"], {}) if v.scenario == "retry"]
    assert [v.result for v in vs] == ["unchecked"]


def test_test_and_premise_runs_give_no_verdicts() -> None:
    spec = _spec(
        _run(), _run(f"{MODULE}_test_paid", outcome="violated"), _run(f"{MODULE}_premise_A")
    )
    assert {v.scenario for v in verdicts(spec, ["A"], {})} == {"base"}


def _settled(*again: SpecRun, first: SpecRun) -> PartSpec:
    return replace(_spec(first), again={first.config: again})


def test_each_property_has_the_verdict_of_the_run_that_settled_it() -> None:
    """Q1, part B (ADR 0059): a violated cfg ran again without what it broke; each violated
    property keeps the trace of its own run, and the run that held gives the rest."""
    unique = (TraceStep("Initial predicate", {}), TraceStep("IssueInvoice_issue", {"n": "1"}))
    kept = (TraceStep("Initial predicate", {}), TraceStep("Stuttering", {}))
    first = replace(
        _run(outcome="violated", violated="Unique", kind="invariant", trace=unique), states=100
    )
    second = replace(
        _run(outcome="violated", violated="Kept", kind="temporal property", trace=kept),
        states=200,
    )
    third = replace(_run(), states=300)

    found = {
        v.property: (v.result, v.trace, v.states)
        for v in verdicts(_settled(second, third, first=first), ["Kept", "Numbered", "Unique"], {})
    }

    assert found == {
        "Unique": ("violated", unique, 100),
        "Kept": ("violated", kept, 200),
        "Numbered": ("holds", (), 300),
    }


def test_what_the_sequences_deadline_leaves_is_unchecked() -> None:
    first = _run(outcome="violated", violated="Unique", kind="invariant")
    cut = replace(_run(outcome="incomplete"), states=500)

    found = {
        v.property: (v.result, v.states)
        for v in verdicts(_settled(cut, first=first), ["Numbered", "Unique"], {})
    }

    assert found == {"Unique": ("violated", 10), "Numbered": ("unchecked", 500)}


def test_compact_spec_check_error_bounds_length_and_summarizes_trace_and_diff() -> None:
    steps = tuple(
        TraceStep(
            "Initial predicate" if i == 0 else f"Step_{i}",
            {"x": str(i), "y": "steady" if i < 11 else "changed", "big": "z" * 120},
        )
        for i in range(12)
    )
    verbose_message = (
        "Invariant Small is violated.\n"
        "Invariant Small is violated.\n"
        "Property Safe is violated.\n" + ("Extra diagnostic noise. " * 200)
    )
    run = replace(
        _run(
            outcome="error",
            violated="Small, Small, Safe",
            kind="invariant",
            trace=steps,
            message=verbose_message,
        ),
        states=420,
        distinct=195,
        depth=12,
    )

    [p] = run_problems(_spec(run), MODELS, deadline_s=60.0)

    assert p.code == "spec-check-error"
    assert len(p.message) <= 2500
    assert "Verdict: error;" in p.message
    assert "Violations: Small, Safe." in p.message
    assert "420 states" in p.message
    assert "195 distinct" in p.message
    assert p.message.count("Small") >= 1
    # one violation per property: Small should not be duplicated
    assert p.message.count("Invariant Small is violated") <= 1
    assert "Initial predicate" in p.message
    assert "omitted" in p.message
    for i in range(7, 12):
        assert f"Step_{i}" in p.message
    assert "Step_2" not in p.message
    assert "y: steady -> changed" in p.message or ("steady" in p.message and "changed" in p.message)
    assert "x: 10 -> 11" in p.message


def test_compact_spec_check_error_preserves_stuttering_and_loop_in_error_trace() -> None:
    run = replace(
        _run(outcome="error", message="Temporal property Reaches was violated. No trace.json."),
        error_trace=(
            TraceStep("Initial predicate", {"x": "0"}),
            TraceStep("Next", {"x": "1"}),
            TraceStep("Stuttering", {"x": "1"}),
        ),
    )

    [p] = run_problems(_spec(run), MODELS, deadline_s=60.0)

    assert p.code == "spec-check-error"
    assert len(p.message) <= 2500
    assert "Initial predicate" in p.message
    assert "Stuttering" in p.message
    assert "no state change" in p.message.lower()


def test_compact_spec_check_error_never_leaks_run_dir_path() -> None:
    run = _run(outcome="error", message="TLC crashed in check.")

    [p] = run_problems(_spec(run), MODELS, deadline_s=60.0)

    assert "/runs/" not in p.message
    assert "/tlc/" not in p.message
    assert ".log" not in p.message


def test_a_verdict_is_a_value() -> None:
    v = verdicts(_spec(_run()), ["A"], {})[0]
    assert isinstance(v, Verdict)
    assert v.part == "Billing::Billing"
    assert v.module == MODULE


# What stops a turn's other cfgs in its own checks (never in its gate)


def _base(
    outcome: Literal["holds", "violated", "incomplete", "error"], violated: str | None = None
) -> SpecRun:
    return SpecRun(
        "Billing", outcome, violated, None if violated is None else "invariant",
        (), {}, 1, 1, 1, 0.1, "",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("base", "composition", "stops"),
    [
        (_base("error"), False, True),
        (_base("violated", "AgentKeepsGenerated"), False, True),
        (_base("incomplete"), False, True),
        (_base("incomplete"), True, False),  # a composition's run past its deadline is no problem
        (_base("violated", "InvoiceOnce"), False, False),  # a finding, not a problem
        (_base("holds"), False, False),
    ],
    ids=["error", "hold broken", "leaf late", "composition late", "own property", "holds"],
)
def test_a_base_that_fails_the_turn_stops_the_other_cfgs(
    base: SpecRun, composition: bool, stops: bool
) -> None:
    assert stops_the_others(base, composition=composition) is stops
