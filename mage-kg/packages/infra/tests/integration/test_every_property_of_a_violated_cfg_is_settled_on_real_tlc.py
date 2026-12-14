"""Every property of a violated cfg is settled (Q1, part B, ADR 0059), on the toy's Billing with
the real TLC, through the runner's checks (`SpecChecks.spec_inputs`): its `concurrent` scenario
breaks `InvoiceNumbersUnique` (the invoice counter's race), runs once more without it, and that
run holds, so `InvoicesHaveANumber` holds under the scenario where it was `unchecked` before.

Billing's files are what the specification turn's code writes for it, with the Fill an agent
wrote (`toy_specs.fill`). Needs Java from mise.
"""

import subprocess
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.specs import SpecFile, SpecReading
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import FACTS, fill
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.recipe import GenerateInput, PartRef
from mage_modeling.specs.checked import FAST, spec_verdicts
from mage_modeling.stages.specification import SPECIFICATION

REPOSITORY = Path(__file__).resolve().parents[4]
JAR = default_jar()
BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


async def _billings_files(tlc: TlcSpecChecker) -> tuple[SpecFile, ...]:
    """Billing's files as its turn leaves them: the agent's Fill, and code's files around it."""
    assert SPECIFICATION.after is not None
    generates = SPECIFICATION.after.generates
    assert generates is not None
    checkout: dict[str, SpecFile] = {}
    readings: dict[str, SpecReading] = {}
    for _ in range(3):
        written = generates(GenerateInput(BILLING, FACTS, tuple(checkout.values()), readings))
        checkout.update((f.path, f) for f in written)
        fill_path = next(p for p in checkout if p.endswith("BillingFill.tla"))
        checkout[fill_path] = SysmlDocument(fill_path, fill("Billing"))
        found = tuple(checkout.values())
        for module in sorted(PurePosixPath(p).stem for p in checkout if p.endswith(".tla")):
            readings[module] = await tlc.read(found, module)
    return tuple(sorted(checkout.values(), key=lambda f: f.path))


async def test_the_toys_billing_scenario_settles_every_property_with_one_more_run(
    tmp_path: Path,
) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    files = await _billings_files(tlc)
    assert SPECIFICATION.after is not None
    graph = CodeGraph((), ())

    async def code_graph(_: FrozenIndex) -> CodeGraph:
        return graph

    checks = SpecChecks(
        tlc, cast(RunFiles, SimpleNamespace(code_graph=code_graph)), cast(Any, None), FAST
    )
    frozen = FrozenIndex("v", frozenset(), frozenset(), tmp_path / "g", tmp_path / "r", {})

    inputs = await checks.spec_inputs(
        files,
        FACTS,
        frozen,
        "",
        generator=SPECIFICATION.after.generates,
        within=BILLING.path,
        own_part=BILLING,
    )

    assert inputs is not None
    [spec] = inputs.parts
    [first] = [r for r in spec.runs if r.config == "Billing_concurrent"]
    assert (first.outcome, first.violated) == ("violated", "InvoiceNumbersUnique")
    [again] = spec.again["Billing_concurrent"]
    assert (again.outcome, again.violated) == ("holds", None)
    found = {
        (v.scenario, v.property): (v.result, len(v.trace) > 0)
        for v in spec_verdicts(spec)
        if v.scenario == "concurrent"
    }
    assert found == {
        ("concurrent", "InvoiceNumbersUnique"): ("violated", True),
        ("concurrent", "InvoicesHaveANumber"): ("holds", False),
    }
    assert "Billing" not in spec.again  # the base holds: one run
