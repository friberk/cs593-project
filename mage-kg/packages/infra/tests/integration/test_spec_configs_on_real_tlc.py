"""The cfgs code writes, checked by the real TLC."""

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from mage_core.specs import SpecConfig
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_modeling.specs.configs import configs, negations

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]

MODULE = """---- MODULE Shop ----
EXTENDS Naturals
VARIABLES x
vars == <<x>>
Init == x = 0
Next == x < 2 /\\ x' = x + 1
Spec == Init /\\ [][Next]_x
"""
"""A module as MAGE's run modules are: with `vars`, which the negations read (`mtk-dq6.49`)."""


@dataclass(frozen=True)
class _Tagged:
    text: str


@dataclass(frozen=True)
class _Outcome:
    outcome: str


@dataclass(frozen=True)
class _Tags:
    premise: Mapping[str, Sequence[_Tagged]] = field(default_factory=dict[str, Sequence[_Tagged]])
    requirement: Mapping[str, object] = field(default_factory=dict[str, object])
    unstated: Mapping[str, object] = field(default_factory=dict[str, object])
    assumptions: Mapping[str, str] = field(default_factory=dict[str, str])
    tests: Sequence[_Outcome] = ()
    not_expressible: Mapping[str, str] = field(default_factory=dict[str, str])


def _tlc(tmp_path: Path) -> TlcSpecChecker:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return TlcSpecChecker(java=Path(found.stdout.strip()), jar=JAR, work=tmp_path / "work")


async def test_a_compound_premise_that_is_never_true_is_never_reached(tmp_path: Path) -> None:
    # x is 1 and then 2, never 1 and 2 at once: `~(a /\ b)` always holds, `(~a) /\ b` never
    tlc = _tlc(tmp_path)
    tags = _Tags(premise={"Paid": (_Tagged("x = 1 /\\ x = 2"),)})
    reading = await tlc.read((SysmlDocument("Shop.tla", f"{MODULE}====\n"),), "Shop")
    [premise] = [c for c in configs("Shop", reading, tags) if c.name == "Shop_premise_Paid"]
    files = (SysmlDocument("Shop.tla", f"{MODULE}{negations(tags)}====\n"),)

    run = await tlc.check(files, "Shop", premise, deadline_s=120.0)

    assert (run.outcome, run.violated) == ("holds", None)


async def test_a_state_only_temporal_property_is_written_and_checked_as_a_property(
    tmp_path: Path,
) -> None:
    tlc = _tlc(tmp_path)
    text = (
        f"{MODULE}Fair == Spec /\\ WF_x(Next)\n"
        "AgentKeepsGenerated == [][TRUE]_x\n"
        "OftenTwo == []<>(x = 2)\n"
        "LeadsToTwo == (x = 0) ~> (x = 2)\n"
        "====\n"
    )
    files = (SysmlDocument("Shop.tla", text),)
    tags = _Tags(requirement={"OftenTwo": object()}, unstated={"LeadsToTwo": object()})
    reading = await tlc.read(files, "Shop")
    [base] = [c for c in configs("Shop", reading, tags) if c.name == "Shop"]

    assert "PROPERTY OftenTwo\n" in base.text
    assert "PROPERTY LeadsToTwo\n" in base.text
    assert "INVARIANT" not in base.text
    fair = SpecConfig("Shop", base.text.replace("SPECIFICATION Spec", "SPECIFICATION Fair"))
    run = await tlc.check(files, "Shop", fair, deadline_s=120.0)
    assert (run.outcome, run.violated) == ("holds", None)
