"""The exact checks of a specification over what the real SANY reads and the real TLC runs, as the
runner gathers them: each module of the chain read on its own and merged, the cfgs code writes,
and every rule of group 4."""

import subprocess
from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecReading
from mage_core.sysml import ModelElement, ModelFacts, SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import merged_reading, part_tags, spec_problems
from mage_modeling.specs.configs import configs

REPOSITORY = Path(__file__).resolve().parents[4]

STATE = SysmlDocument(
    "Bookshop/BillingState.tla",
    """\
---- MODULE BillingState ----
EXTENDS Naturals
\\* @model step_IssueInvoice Billing::IssueInvoice
VARIABLES step_IssueInvoice
====
""",
)
FILL = SysmlDocument(
    "Bookshop/BillingFill.tla",
    """\
---- MODULE BillingFill ----
EXTENDS BillingState
\\* @model InvoiceOnce Billing::Billing
\\* @unstated InvoiceOnce "No document says an order is invoiced once."
\\* @says InvoiceOnce "An order is invoiced once."
agentVars == <<>>
AgentInit == TRUE
AgentNext == FALSE
InvoiceOnce == step_IssueInvoice <= 1
====
""",
)
RUN = """\
---- MODULE Billing ----
EXTENDS BillingFill
\\* @model Billing Billing::Billing
\\* @model IssueInvoice_issue Billing::IssueInvoice
vars == <<step_IssueInvoice>>
Init == step_IssueInvoice = 0 /\\ AgentInit
IssueInvoice_issue == step_IssueInvoice = {start} /\\ step_IssueInvoice' = 1
ModelNext == IssueInvoice_issue
Next == ModelNext \\/ AgentNext
Spec == Init /\\ [][Next]_vars
AgentKeepsGenerated == [][AgentNext => UNCHANGED vars]_vars
====
"""
FACTS = ModelFacts(
    (
        ModelElement(
            "Billing::Billing", "part def", "Bookshop/Billing.sysml", "Bills.", None, (), ()
        ),
        ModelElement(
            "Billing::IssueInvoice", "action def", "Bookshop/Billing.sysml", None, None, (), ()
        ),
    ),
    frozenset(),
)


def _checker(tmp_path: Path) -> TlcSpecChecker:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not default_jar().is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    work = tmp_path / "work"
    work.mkdir()
    return TlcSpecChecker(Path(found.stdout.strip()), default_jar(), work)


async def _checked(tmp_path: Path, *, start: int) -> SpecInputs:
    """Billing's specification read and run as the runner does, its step's guard waiting for the
    step variable to be `start` (0 is its first value)."""
    checker = _checker(tmp_path)
    run = SysmlDocument("Bookshop/Billing.tla", RUN.format(start=start))
    files = (run, FILL, STATE)
    readings: dict[str, SpecReading] = {}
    for module in ("Billing", "BillingFill", "BillingState"):
        readings[module] = await checker.read(files, module)
    reading = merged_reading("Billing", readings)
    spec = PartSpec("Billing::Billing", "Billing", files, reading, (), ())
    runs = tuple(
        [
            await checker.check(files, "Billing", config, deadline_s=120.0)
            for config in configs("Billing", reading, part_tags(spec))
        ]
    )
    spec = PartSpec("Billing::Billing", "Billing", files, reading, (), runs)
    generated = {run.path: run.text, STATE.path: STATE.text}
    return SpecInputs((spec,), CodeGraph((), ()), {}, generated)


async def test_a_tied_specification_the_real_checker_reads_and_runs_has_no_problem(
    tmp_path: Path,
) -> None:
    checked = await _checked(tmp_path, start=0)

    (spec,) = checked.parts
    assert spec.reading is not None
    assert {op.name for op in spec.reading.operators} >= {"IssueInvoice_issue", "InvoiceOnce"}
    assert [(r.config, r.outcome) for r in spec.runs] == [("Billing", "holds")]
    assert spec_problems(checked, FACTS, frozenset()) == []


async def test_a_step_the_real_checker_never_takes_is_the_agents_problem_in_its_fill(
    tmp_path: Path,
) -> None:
    checked = await _checked(tmp_path, start=5)

    problems = spec_problems(checked, FACTS, frozenset())
    assert [(p.code, p.where) for p in problems] == [
        ("spec-step-unreached", "Bookshop/BillingFill.tla")
    ]
    assert problems[0].message.startswith("Bookshop/Billing.tla:7: the action IssueInvoice_issue")
