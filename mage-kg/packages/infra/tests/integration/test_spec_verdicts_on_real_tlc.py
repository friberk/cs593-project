"""The verdict rules read what the real TLC says of the hold and of a temporal property checked
beside it."""

import subprocess
from pathlib import Path

import pytest
from mage_core.specs import SpecConfig, SpecReading, SpecRun
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_modeling.specs import PartSpec
from mage_modeling.specs.configs import configs, negations
from mage_modeling.specs.generate import chained
from mage_modeling.specs.tags import read_tags
from mage_modeling.specs.verdicts import run_problems, verdicts
from mage_modeling.stages.specification import FORM

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]
GOLDENS = REPOSITORY / "packages" / "modeling" / "tests" / "data" / "toy_skeleton"


def _module(agent_next: str) -> str:
    return f"""---- MODULE Probe ----
EXTENDS Naturals
VARIABLES x, g
vars == <<x, g>>
Init == x = 0 /\\ g = 0
Tick == x < 2 /\\ x' = x + 1 /\\ g' = g
Bad == x = 2 /\\ g = 0 /\\ g' = 1 /\\ x' = x
AgentNext == {agent_next}
Spec == Init /\\ [][AgentNext]_vars
AgentKeepsGenerated == [][AgentNext => UNCHANGED g]_vars
ReachesThree == <>(x = 3)
====
"""


CFG = SpecConfig(
    "Probe",
    "SPECIFICATION Spec\nPROPERTY AgentKeepsGenerated\nPROPERTY ReachesThree\n"
    "CHECK_DEADLOCK FALSE\n",
)


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


async def _check(tmp_path: Path, agent_next: str) -> SpecRun:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    files = (SysmlDocument("Probe.tla", _module(agent_next)),)
    return await tlc.check(files, "Probe", CFG, deadline_s=120.0)


def _spec(run: SpecRun) -> PartSpec:
    return PartSpec(
        "Probe::Probe",
        "Probe",
        (SysmlDocument("Probe.tla", ""),),
        SpecReading("Probe", (), (), (), ()),
        (),
        (run,),
    )


async def test_a_broken_temporal_property_beside_the_hold_is_its_verdict(tmp_path: Path) -> None:
    run = await _check(tmp_path, "Tick")

    assert run.violated == "ReachesThree"  # the one TLC names, not every PROPERTY of the cfg
    assert run_problems(_spec(run), {}, deadline_s=120.0) == []
    [verdict] = verdicts(_spec(run), ["ReachesThree"], {})
    assert verdict.result == "violated"


async def test_a_broken_hold_beside_a_temporal_property_fails_the_turn(tmp_path: Path) -> None:
    run = await _check(tmp_path, "Tick \\/ Bad")

    assert [p.code for p in run_problems(_spec(run), {}, deadline_s=120.0)] == ["spec-hold-broken"]


async def test_an_unassigned_primed_variable_in_a_fill_reports_tlcs_diagnostic_not_a_timeout(
    tmp_path: Path,
) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    broken_fill = FORM.replace(
        "/\\ UNCHANGED <<counter, loaded, invoices>>",
        "/\\ UNCHANGED <<counter, invoices>>",
    )
    assert broken_fill != FORM
    tags = read_tags(broken_fill, "BillingFill.tla")
    run_head, _, _ = (GOLDENS / "Billing.tla").read_text("utf-8").rpartition("====")
    files = (
        SysmlDocument("BillingState.tla", (GOLDENS / "BillingState.tla").read_text("utf-8")),
        SysmlDocument("BillingFill.tla", broken_fill),
        SysmlDocument("Billing.tla", f"{run_head}{negations(tags)}====\n"),
    )
    readings = {
        module: await tlc.read(files, module)
        for module in ("BillingState", "BillingFill", "Billing")
    }
    reading = chained("Billing", readings)
    assert reading is not None
    base_cfg = next(c for c in configs("Billing", reading, tags) if c.name == "Billing")

    run = await tlc.check(files, "Billing", base_cfg, deadline_s=120.0)

    assert run.outcome == "error"
    part_spec = PartSpec("Billing::Billing", "Billing", files, reading, (), (run,))
    [problem] = run_problems(part_spec, {}, deadline_s=120.0)
    assert problem.code == "spec-check-error"
    assert problem.message.startswith("Successor state is not completely specified")
    assert "loaded" in problem.message
    assert "IssueInvoice_takeRequest_Effect" in problem.message
    assert "lower" not in problem.message.lower()
    assert "within" not in problem.message.lower()
