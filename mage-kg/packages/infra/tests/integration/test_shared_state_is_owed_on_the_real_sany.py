"""Shared state owes an invariant and two writers (rulings R43, point 1), on the real SANY's
reading of two Fills that real runs kept.

The run `toy-5` (2026-11-30) split `_counter += 1` into a load and a store, declared a shared
`counter`, and wrote a scenario with two concurrent issuers; its only property was that an issued
invoice's number lies in `1..MaxCounter`, which two invoices numbered 2 satisfy, so the race went
unasked. `toy-4`'s Fill states that invoice numbers are unique, and TLC returned the race. Both
are copied here by hand from the runs' direct generations
(`.superpowers/sdd/2026-11-29-real-runs/runs/toy-{4,5}/data/direct/
specification%2F…%2FBilling%2Fspecification.after.0.json`), their `@model` and `@code` lines
left out (this rule reads neither), over a `BillingState` that declares what they name of the
generated state.
"""

import subprocess
from pathlib import Path

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import merged_reading
from mage_modeling.specs.obligations import shared_problems, shared_variables
from mage_modeling.specs.tags import read_tags

REPOSITORY = Path(__file__).resolve().parents[4]
BILLING = "Billing::Billing"
FILL = "OrderPayments/Billing/BillingFill.tla"

STATE = """\
---- MODULE BillingState ----
EXTENDS Naturals
CONSTANTS Req, IssueInvoiceInst
VARIABLES step_IssueInvoice, cur_IssueInvoice
genVars == <<step_IssueInvoice, cur_IssueInvoice>>
====
"""

TOY_5_SCENARIO = (
    '\\* @assumption concurrent "issue_invoice has no lock around the shared counter, so '
    'concurrent calls can interleave its increment and number read."'
)
TOY_5_REQUIREMENT = (
    "\\* @requirement EveryIssuedInvoiceHasNumber "
    "OrderPaymentsRequirements::everyPaidOrderGetsNumberedInvoice"
)
TOY_4_SCENARIO = (
    '\\* @assumption concurrentInvoiceCalls "issue_invoice has no synchronization around the '
    'shared module-level counter, so concurrent calls may interleave."'
)

TOY_5 = """\
---- MODULE BillingFill ----
EXTENDS BillingState

CONSTANTS MaxCounter
\\* @bound MaxCounter "Finite abstraction of the module-level invoice counter for TLC."

VARIABLES counter, loaded, phase, invoiceNumber, issued
agentVars == <<counter, loaded, phase, invoiceNumber, issued>>
AgentInit ==
    /\\ counter = 0
    /\\ loaded = [p \\in IssueInvoiceInst |-> 0]
    /\\ phase = [p \\in IssueInvoiceInst |-> "idle"]
    /\\ invoiceNumber = [p \\in IssueInvoiceInst |-> 0]
    /\\ issued = {}

Bound_Req == {"r1", "r2"}
Bound_IssueInvoiceInst == {"issueInvoice1"}
Bound_MaxCounter == 2

{scenario}
Scenario_concurrent_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}

IssueInvoice_returnInvoice_Guard(p) ==
    /\\ phase[p] = "ready"
    /\\ invoiceNumber[p] > 0
IssueInvoice_returnInvoice_Effect(p) ==
    /\\ issued' = issued \\cup {<<cur_IssueInvoice[p], invoiceNumber[p]>>}
    /\\ phase' = [phase EXCEPT ![p] = "idle"]
    /\\ UNCHANGED <<counter, loaded, invoiceNumber>>

IssueInvoice_takeRequest_Guard(p, m) ==
    /\\ phase[p] = "idle"
    /\\ counter < MaxCounter
IssueInvoice_takeRequest_Effect(p, m) ==
    /\\ phase' = [phase EXCEPT ![p] = "load"]
    /\\ UNCHANGED <<counter, loaded, invoiceNumber, issued>>

IssueInvoice_Load(p) ==
    /\\ phase[p] = "load"
    /\\ loaded' = [loaded EXCEPT ![p] = counter]
    /\\ phase' = [phase EXCEPT ![p] = "store"]
    /\\ UNCHANGED <<counter, invoiceNumber, issued>>
    /\\ UNCHANGED genVars

IssueInvoice_Store(p) ==
    /\\ phase[p] = "store"
    /\\ loaded[p] < MaxCounter
    /\\ counter' = loaded[p] + 1
    /\\ phase' = [phase EXCEPT ![p] = "readNumber"]
    /\\ UNCHANGED <<loaded, invoiceNumber, issued>>
    /\\ UNCHANGED genVars

IssueInvoice_ReadNumber(p) ==
    /\\ phase[p] = "readNumber"
    /\\ invoiceNumber' = [invoiceNumber EXCEPT ![p] = counter]
    /\\ phase' = [phase EXCEPT ![p] = "ready"]
    /\\ UNCHANGED <<counter, loaded, issued>>
    /\\ UNCHANGED genVars

AgentNext ==
    \\/ \\E p \\in IssueInvoiceInst :
        IssueInvoice_Load(p)
        \\/ IssueInvoice_Store(p)
        \\/ IssueInvoice_ReadNumber(p)

{requirement}
EveryIssuedInvoiceHasNumber ==
    \\A i \\in issued : i[2] \\in 1..MaxCounter

Outcome_numbered ==
    \\E i \\in issued : i[2] \\in 1..MaxCounter
====
""".replace("{scenario}", TOY_5_SCENARIO).replace("{requirement}", TOY_5_REQUIREMENT)

TOY_4 = """\
---- MODULE BillingFill ----
EXTENDS BillingState, Naturals

VARIABLES counter, issued
agentVars == <<counter, issued>>
AgentInit ==
    /\\ counter = 0
    /\\ issued = {}

Bound_Req == {"r1", "r2"}
Bound_IssueInvoiceInst == {"issueInvoice1"}

{scenario}
Scenario_concurrentInvoiceCalls_IssueInvoiceInst == {"issueInvoice1", "issueInvoice2"}

IssueInvoice_advanceCounter_Guard(p) == TRUE
IssueInvoice_advanceCounter_Effect(p) ==
    /\\ counter' = counter + 1
    /\\ UNCHANGED issued

IssueInvoice_answer_Guard(p) == TRUE
IssueInvoice_answer_Effect(p) ==
    /\\ issued' = issued \\cup {<<cur_IssueInvoice[p], counter>>}
    /\\ UNCHANGED counter

IssueInvoice_takeRequest_Guard(p, m) == TRUE
IssueInvoice_takeRequest_Effect(p, m) == UNCHANGED agentVars

AgentNext == FALSE

\\* @requirement InvoiceHasNumber BookshopRequirements::paidOrderIsInvoiced
InvoiceHasNumber == \\A i \\in issued : i[2] >= 1

\\* @unstated InvoiceNumbersUnique "The requirements do not state that invoice numbers are unique."
\\* @says InvoiceNumbersUnique "No two returned invoices have the same number."
InvoiceNumbersUnique == \\A a, b \\in issued : a[2] = b[2] => a = b

Outcome_numbered == \\E i \\in issued : i[2] >= 1
====
""".replace("{scenario}", TOY_4_SCENARIO)


def _checker(tmp_path: Path) -> TlcSpecChecker:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not default_jar().is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    work = tmp_path / "work"
    work.mkdir()
    return TlcSpecChecker(Path(found.stdout.strip()), default_jar(), work)


async def _spec(tmp_path: Path, fill: str) -> PartSpec:
    files = (
        SysmlDocument("OrderPayments/Billing/BillingState.tla", STATE),
        SysmlDocument(FILL, fill),
    )
    checker = _checker(tmp_path)
    readings = {m: await checker.read(files, m) for m in ("BillingFill", "BillingState")}
    reading = merged_reading("BillingFill", readings)
    return PartSpec(BILLING, "BillingFill", files, reading, (), ())


async def _problems(tmp_path: Path, fill: str) -> list[tuple[str, str]]:
    spec = await _spec(tmp_path, fill)
    found = shared_problems((spec,), {BILLING: read_tags(fill, FILL)})
    return [(p.code, p.message.split(" ", 1)[0]) for p in found]


async def test_the_real_reading_tells_the_shared_counter_from_the_per_call_state(
    tmp_path: Path,
) -> None:
    spec = await _spec(tmp_path, TOY_5)
    assert spec.reading is not None

    shared = {v.name: v for v in shared_variables(spec.reading)}

    assert set(shared) == {"counter", "issued"}  # loaded, phase, invoiceNumber: one per call
    assert shared["counter"].writers == ("IssueInvoice_Store",)
    assert shared["counter"].actions == ("IssueInvoice",)
    assert set(shared["counter"].derived) >= {"invoiceNumber", "issued"}


async def test_toy_5s_fill_that_never_asks_about_its_shared_counter_is_refused(
    tmp_path: Path,
) -> None:
    assert await _problems(tmp_path, TOY_5) == [
        ("spec-shared-invariant-missing", "counter"),
        ("spec-shared-invariant-missing", "issued"),
    ]


async def test_toy_4s_fill_that_states_the_numbers_unique_is_not(tmp_path: Path) -> None:
    assert await _problems(tmp_path, TOY_4) == []


async def test_toy_5s_fill_with_no_scenario_of_two_issuers_is_owed_two_writers(
    tmp_path: Path,
) -> None:
    alone = TOY_5.replace("\\* @assumption concurrent", "\\* the scenario, untagged:")

    codes = await _problems(tmp_path, alone)

    assert ("spec-shared-writers-missing", "counter") in codes
