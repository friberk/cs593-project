"""What the exact checks make of the parts' specifications: the files of each part, its tags and
its reading as one, and every rule of group 4 over them, with the problems routed to the agent's
own file (hand-built readings and runs)."""

from collections.abc import Mapping
from dataclasses import replace
from typing import Literal

import pytest
from mage_core.index.graph import CodeGraph, GraphNode
from mage_core.specs import SpecOperator, SpecProblem, SpecReading, SpecRun
from mage_core.sysml import ModelElement, ModelFacts, SysmlDocument
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import (
    FAST,
    FULL,
    SPEC_DEADLINE_S,
    deadline_s,
    merged_reading,
    part_tags,
    spec_parts,
    spec_problems,
    spec_verdicts,
    tags_by_part,
)
from mage_modeling.specs.layout import own_files
from mage_modeling.specs.verdicts import COMPOSITION_DEADLINE_S

FILL = "Bookshop/BillingFill.tla"
RUN_MODULE = "Bookshop/Billing.tla"
STATE = "Bookshop/BillingState.tla"
STATE_TEXT = """\
---- MODULE BillingState ----
VARIABLES step_IssueInvoice
====
"""
RUN_TEXT = """\
---- MODULE Billing ----
EXTENDS BillingFill
\\* @model Billing Billing::Billing
\\* @model step_IssueInvoice Billing::IssueInvoice
\\* @model IssueInvoice_issue Billing::IssueInvoice
IssueInvoice_issue == step_IssueInvoice' = 1
ModelNext == IssueInvoice_issue
====
"""
FILL_TEXT = """\
---- MODULE BillingFill ----
EXTENDS BillingState
\\* @model InvoiceOnce Billing::Billing
\\* @unstated InvoiceOnce "No document says an order is invoiced once."
\\* @says InvoiceOnce "An order is invoiced once."
\\* @assumption one "One request only."
agentVars == <<>>
AgentInit == TRUE
AgentNext == FALSE
InvoiceOnce == step_IssueInvoice <= 1
====
"""
FILES = (
    SysmlDocument(RUN_MODULE, RUN_TEXT),
    SysmlDocument(FILL, FILL_TEXT),
    SysmlDocument(STATE, STATE_TEXT),
)
GENERATED = {RUN_MODULE: RUN_TEXT, STATE: STATE_TEXT}
NO_GRAPH = CodeGraph((), ())


def _op(
    name: str, line: int, *, reads: str = "", writes: str = "", calls: str = ""
) -> SpecOperator:
    return SpecOperator(
        name,
        0,
        line,
        frozenset(reads.split()),
        frozenset(writes.split()),
        frozenset(calls.split()),
    )


READINGS = {
    "Billing": SpecReading(
        "Billing",
        ("BillingFill",),
        (),
        (),
        (
            _op("IssueInvoice_issue", 6, writes="step_IssueInvoice"),
            _op("ModelNext", 7, calls="IssueInvoice_issue"),
        ),
    ),
    "BillingFill": SpecReading(
        "BillingFill",
        ("BillingState",),
        (),
        (),
        (
            _op("agentVars", 7),
            _op("AgentInit", 8),
            _op("AgentNext", 9),
            _op("InvoiceOnce", 10, reads="step_IssueInvoice"),
        ),
    ),
    "BillingState": SpecReading("BillingState", ("Naturals",), (), ("step_IssueInvoice",), ()),
}
READING = merged_reading("Billing", READINGS)
FACTS = ModelFacts(
    (
        ModelElement(
            "Billing::Billing",
            "part def",
            "Bookshop/Billing.sysml",
            "Issues invoices.",
            None,
            ("services/billing.py",),
            (),
        ),
        ModelElement(
            "Billing::IssueInvoice", "action def", "Bookshop/Billing.sysml", None, None, (), ()
        ),
    ),
    frozenset(),
)


def _run(
    config: str = "Billing",
    outcome: Literal["holds", "violated", "incomplete", "error"] = "holds",
    *,
    violated: str | None = None,
    coverage: Mapping[str, int] | None = None,
) -> SpecRun:
    return SpecRun(
        config,
        outcome,
        violated,
        None if violated is None else "invariant",
        (),
        {"IssueInvoice_issue": 2} if coverage is None else coverage,
        4,
        3,
        2,
        0.5,
        "",
    )


def _spec(
    *runs: SpecRun,
    files: tuple[SysmlDocument, ...] = FILES,
    reading: SpecReading | None = READING,
    problems: tuple[SpecProblem, ...] = (),
) -> PartSpec:
    return PartSpec("Billing::Billing", "Billing", files, reading, problems, runs or (_run(),))


def _inputs(
    spec: PartSpec,
    *,
    graph: CodeGraph = NO_GRAPH,
    test_reach: Mapping[str, Mapping[str, int]] | None = None,
) -> SpecInputs:
    return SpecInputs((spec,), graph, {}, GENERATED, test_reach or {})


def _found(inputs: SpecInputs, tests: frozenset[str] = frozenset()) -> list[tuple[str, str]]:
    return [(p.code, p.where) for p in spec_problems(inputs, FACTS, tests)]


# the parts and their files


def test_a_part_has_a_specification_where_its_fill_file_lies() -> None:
    files = (*FILES, SysmlDocument("Bookshop/Payments/GatewayFill.tla", ""))
    assert spec_parts(files) == (
        ("Billing::Billing", "Billing", FILL),
        ("Gateway::Gateway", "Gateway", "Bookshop/Payments/GatewayFill.tla"),
    )


def test_a_piece_modelled_in_place_is_the_part_definition_the_facts_name_not_module_twice() -> None:
    facts = ModelFacts(
        elements=(
            ModelElement(
                "Payments::Checkout", "part def", "Bookshop/Payments.sysml", None, None, (), ()
            ),
            ModelElement(
                "Payments::Payments", "part def", "Bookshop/Payments.sysml", None, None, (), ()
            ),
        ),
        libraries=frozenset(),
    )
    files = (
        SysmlDocument("Bookshop/Payments/CheckoutFill.tla", ""),
        SysmlDocument("Bookshop/Payments/PaymentsFill.tla", ""),
        SysmlDocument("Bookshop/Payments/OtherFill.tla", ""),
    )

    assert spec_parts(files, facts) == (
        ("Payments::Checkout", "Checkout", "Bookshop/Payments/CheckoutFill.tla"),
        ("Other::Other", "Other", "Bookshop/Payments/OtherFill.tla"),  # no definition: as named
        ("Payments::Payments", "Payments", "Bookshop/Payments/PaymentsFill.tla"),
    )


def test_a_parts_own_files_are_its_modules_and_its_configurations_by_name() -> None:
    files = (
        *FILES,
        SysmlDocument("Bookshop/Billing.cfg", ""),
        SysmlDocument("Bookshop/Billing_one.cfg", ""),
        SysmlDocument("Bookshop/BillingAudit.tla", ""),  # another part's module
        SysmlDocument("Bookshop/BillingAuditFill.tla", ""),
        SysmlDocument("Bookshop/Payments/Billing.tla", ""),  # in another folder
    )
    assert [f.path for f in own_files("Billing", FILL, files)] == [
        "Bookshop/Billing.cfg",
        RUN_MODULE,
        FILL,
        STATE,
        "Bookshop/Billing_one.cfg",
    ]


def test_the_reading_of_a_module_is_its_whole_chain_of_modules_it_extends() -> None:
    assert READING.module == "Billing"
    assert READING.extends == ("BillingFill",)
    assert READING.variables == ("step_IssueInvoice",)
    assert [op.name for op in READING.operators] == [
        "IssueInvoice_issue",
        "ModelNext",
        "agentVars",
        "AgentInit",
        "AgentNext",
        "InvoiceOnce",
    ]


def test_the_tags_of_a_part_are_those_of_all_its_files_each_at_its_own_line() -> None:
    tags = part_tags(_spec())
    assert [(t.text, t.line) for t in tags.model["IssueInvoice_issue"]] == [
        ("Billing::IssueInvoice", 5)
    ]
    assert [(t.text, t.line) for t in tags.model["InvoiceOnce"]] == [("Billing::Billing", 3)]
    assert tags.assumptions == {"one": "One request only."}


def test_a_leaf_is_checked_within_the_leafs_deadline_and_a_composition_within_its_own() -> None:
    assert deadline_s(_spec()) == SPEC_DEADLINE_S
    system = SysmlDocument("Bookshop/BillingSystem.tla", "")
    assert deadline_s(_spec(files=(*FILES, system))) == COMPOSITION_DEADLINE_S


COMPOSED = (*FILES, SysmlDocument("Bookshop/BillingSystem.tla", ""))


@pytest.mark.parametrize(
    ("files", "config", "full", "fast"),
    [
        (FILES, "Billing", SPEC_DEADLINE_S, 20.0),
        (FILES, "Billing_concurrent", SPEC_DEADLINE_S, 20.0),
        (FILES, "Billing_test_numbered", SPEC_DEADLINE_S, 10.0),
        (FILES, "Billing_premise_Paid", SPEC_DEADLINE_S, 10.0),
        (COMPOSED, "Billing", COMPOSITION_DEADLINE_S, 60.0),
        (COMPOSED, "Billing_twoOrders", COMPOSITION_DEADLINE_S, 60.0),
        (COMPOSED, "Billing_test_numbered", COMPOSITION_DEADLINE_S, 10.0),
    ],
    ids=[
        "leaf base",
        "leaf scenario",
        "leaf test outcome",
        "leaf premise",
        "composition base",
        "composition scenario",
        "composition test outcome",
    ],
)
def test_each_profile_gives_each_kind_of_cfg_its_deadline(
    files: tuple[SysmlDocument, ...], config: str, full: float, fast: float
) -> None:
    spec = _spec(files=files)
    assert deadline_s(spec, config, FULL) == full
    assert deadline_s(spec, config, FAST) == fast


def test_a_run_past_its_deadline_is_told_with_the_deadline_its_own_cfg_had() -> None:
    late = _run("Billing_test_numbered", outcome="incomplete")
    spec = replace(_spec(_run(), late), deadlines={"Billing": 20.0, "Billing_test_numbered": 10.0})
    [problem] = [
        p for p in spec_problems(_inputs(spec), FACTS, frozenset()) if "within" in p.message
    ]
    assert "did not finish within 10 seconds" in problem.message


def test_a_verdict_states_the_deadline_its_run_had() -> None:
    system = SysmlDocument("Bookshop/BillingSystem.tla", "")
    spec = replace(
        _spec(_run(outcome="incomplete"), files=(*FILES, system)), deadlines={"Billing": 60.0}
    )
    [verdict] = spec_verdicts(spec)
    assert (verdict.result, verdict.deadline) == ("unchecked", 60.0)


# the rules, together


def test_a_tied_specification_whose_base_run_holds_has_no_problem() -> None:
    assert _found(_inputs(_spec())) == []


def test_a_step_the_base_run_never_takes_is_the_agents_problem_in_its_own_file() -> None:
    spec = _spec(_run(coverage={"IssueInvoice_issue": 0}))
    [problem] = spec_problems(_inputs(spec), FACTS, frozenset())
    assert (problem.code, problem.where) == ("spec-step-unreached", FILL)
    assert problem.message.startswith(f"{RUN_MODULE}:6: the action IssueInvoice_issue")
    assert "Billing::IssueInvoice" in problem.message


def test_a_leafs_base_run_past_its_deadline_is_its_agents_problem() -> None:
    assert _found(_inputs(_spec(_run(outcome="incomplete")))) == [("spec-check-incomplete", FILL)]


def test_a_compositions_base_run_past_its_deadline_is_no_problem() -> None:
    system = SysmlDocument("Bookshop/BillingSystem.tla", "")
    spec = _spec(_run(outcome="incomplete"), files=(*FILES, system))
    assert _found(_inputs(spec)) == []


def test_a_violated_property_is_no_problem() -> None:
    assert _found(_inputs(_spec(_run(outcome="violated", violated="InvoiceOnce")))) == []


def test_a_checker_error_in_a_generated_module_is_routed_to_the_fill_and_one_in_it_stays() -> None:
    spec = _spec(
        reading=None,
        problems=(
            SpecProblem(RUN_MODULE, 6, "Unknown operator IssueInvoice_issue_Guard"),
            SpecProblem(FILL, 9, "Was expecting an expression"),
        ),
        files=FILES,
    )
    problems = spec_problems(_inputs(spec), FACTS, frozenset())
    assert [(p.code, p.where) for p in problems] == [
        ("spec-invalid", FILL),
        ("spec-invalid", f"{FILL}:9"),
    ]
    assert problems[0].message == f"{RUN_MODULE}:6: Unknown operator IssueInvoice_issue_Guard"


def test_a_checker_error_in_another_parts_module_stays_in_that_file() -> None:
    leaf = "Bookshop/Billing/LedgerFill.tla"
    spec = _spec(reading=None, problems=(SpecProblem(leaf, 4, "Unknown operator x"),))
    assert _found(_inputs(spec)) == [("spec-invalid", f"{leaf}:4")]


def test_the_ties_of_every_element_are_held() -> None:
    fill = FILL_TEXT.replace("@model InvoiceOnce Billing::Billing", "@model InvoiceOnce Nowhere")
    spec = _spec(files=(FILES[0], SysmlDocument(FILL, fill), FILES[2]))
    assert ("spec-model-unknown", f"{FILL}:3") in _found(_inputs(spec))


def test_a_generated_file_that_differs_from_what_code_writes_is_refused() -> None:
    changed = SysmlDocument(RUN_MODULE, RUN_TEXT.replace("' = 1", "' = 2"))
    spec = _spec(files=(changed, FILES[1], FILES[2]))
    assert ("spec-generated-changed", FILL) in _found(_inputs(spec))


def test_a_test_file_the_part_owns_by_its_reach_needs_an_outcome() -> None:
    graph = CodeGraph(
        (GraphNode("billing", "billing.py", "file", "python", "services/billing.py", None),), ()
    )
    tests = frozenset({"tests/test_billing.py"})
    reach = {"tests/test_billing.py": {"Billing::Billing": 1}}
    inputs = _inputs(_spec(), graph=graph, test_reach=reach)
    assert _found(inputs, tests) == [("spec-test-outcome-missing", FILL)]


def test_a_constant_without_its_bound_is_the_agents_problem_in_its_own_file() -> None:
    reading = replace(READING, constants=("Req",))
    problems = spec_problems(_inputs(_spec(reading=reading)), FACTS, frozenset())
    [problem] = [p for p in problems if p.code == "spec-bound-missing"]
    assert problem.where == FILL
    assert "Bound_Req" in problem.message


# what is only reported


def test_the_verdicts_of_a_part_name_each_property_with_its_scenarios_assumption() -> None:
    spec = _spec(_run(), _run("Billing_one", "violated", violated="InvoiceOnce"))
    found = [(v.scenario, v.assumptions, v.property, v.result) for v in spec_verdicts(spec)]
    assert found == [
        ("base", (), "InvoiceOnce", "holds"),
        ("one", ("One request only.",), "InvoiceOnce", "violated"),
    ]


def test_a_part_the_checker_could_not_read_has_no_verdict() -> None:
    assert spec_verdicts(_spec(reading=None)) == ()


# a part with nothing to specify (`@nothing`, rulings R31)

NOTHING = '\\* @nothing "Billing only hands an invoice back: nothing to check step by step."\n'


def _saying(line: str) -> PartSpec:
    """Billing's untouched stub-like Fill (no tie of its own) with `line` in it, and a base run
    that takes no step."""
    stub = "---- MODULE BillingFill ----\nEXTENDS BillingState\n" + line + "====\n"
    files = (FILES[0], SysmlDocument(FILL, stub), FILES[2])
    return _spec(_run(coverage={"IssueInvoice_issue": 0}), files=files)


def test_a_part_whose_fill_says_nothing_with_a_reason_is_checked_for_nothing() -> None:
    assert _found(_inputs(_saying(""))) != []  # without it: untied, unreached
    assert _found(_inputs(_saying(NOTHING))) == []


def test_the_tags_of_a_fill_that_says_nothing_with_a_reason_are_not_checked_either() -> None:
    unknown = "\\* @model BillingFill Nowhere::Nothing\n"
    assert ("spec-model-unknown", f"{FILL}:3") in _found(_inputs(_saying(unknown)))
    assert _found(_inputs(_saying(unknown + NOTHING))) == []


def test_a_fill_that_says_nothing_with_an_empty_reason_is_refused_and_checked() -> None:
    empty = _saying('\\* @nothing ""\n')
    problems = spec_problems(_inputs(empty), FACTS, frozenset())
    refused = [p for p in problems if p.code == "spec-nothing-unreasoned"]
    assert [(p.where, p.message) for p in refused] == [
        (
            f"{FILL}:3",
            "@nothing gives no reason: say why the part has nothing worth a specification "
            '(\\* @nothing "<reason>"), or write its specification.',
        )
    ]
    assert ("spec-step-unreached", FILL) in [(p.code, p.where) for p in problems]


def test_the_tags_of_a_part_with_pieces_that_performs_are_its_two_modules_together() -> None:
    """Its own module's Fill holds its actions' ties, its composition's the properties and test
    outcomes across its pieces (rulings R40): the rules over a part read both."""
    own = PartSpec(
        "Payments::Payments",
        "PaymentsOwn",
        (
            SysmlDocument(
                "Bookshop/Payments/PaymentsOwnFill.tla",
                '\\* @code ChargeOrder_answer services/payments/api.py charge_order "return"\n',
            ),
        ),
        None,
        (),
        (),
    )
    composition = PartSpec(
        "Payments::Payments",
        "Payments",
        (
            SysmlDocument(
                "Bookshop/Payments/PaymentsFill.tla",
                '\\* @not-a-test-outcome tests/test_payments.py "None."\n',
            ),
        ),
        None,
        (),
        (),
    )

    tags = tags_by_part((own, composition))

    assert list(tags) == ["Payments::Payments"]
    assert "ChargeOrder_answer" in tags["Payments::Payments"].code
    assert "tests/test_payments.py" in tags["Payments::Payments"].not_a_test_outcome


def test_spec_problems_routes_compact_spec_check_error_within_budget() -> None:
    from mage_core.specs import TraceStep

    long_trace = tuple(
        TraceStep(
            "Initial predicate" if i == 0 else f"Action_{i}",
            {"counter": str(i), "buf": "v" * 200},
        )
        for i in range(10)
    )
    errored = replace(
        _run(outcome="error"),
        violated="InvoiceOnce",
        kind="invariant",
        error_trace=long_trace,
        message="TLC failed with error " + ("detail " * 400),
    )
    [problem] = [
        p
        for p in spec_problems(_inputs(_spec(errored)), FACTS, frozenset())
        if p.code == "spec-check-error"
    ]

    assert problem.where == FILL
    assert len(problem.message) <= 2500
    assert len(f"[{problem.code}] {problem.where}: {problem.message}") <= 2500
    assert "4 states" in problem.message
    assert "3 distinct" in problem.message
    assert "Initial predicate" in problem.message
    assert "Action_9" in problem.message
    assert "counter: 8 -> 9" in problem.message
