"""The TLC adapter against the real `tla2tools.jar` that ships with `mage_infra` (ADR 0057)."""

import asyncio
import os
import subprocess
from pathlib import Path

import pytest
from mage_core.specs import SpecChecker, SpecConfig, SpecInvalid, SpecRun, TraceStep
from mage_core.sysml import SysmlDocument
from mage_core.testing.specs import BROKEN, COUNTER, FIXTURES, SpecCheckerContract
from mage_infra.specs import TlcSpecChecker, default_jar

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]

SLOW = """---- MODULE Slow ----
EXTENDS Naturals
VARIABLES x, y

Init == x = 0 /\\ y = 0

Step == x < 100000000 /\\ x' = x + 1 /\\ y' = y

Turn == y < 100000000 /\\ y' = y + 1 /\\ x' = x

Next == Step \\/ Turn

Spec == Init /\\ [][Next]_<<x, y>>
====
"""
"""A counter of two variables with 10^16 states: no deadline here lets TLC finish it."""


def _java() -> Path:
    """The Java that mise gives this repository. Not the `java` on the path: outside the
    repository a mise shim finds no version."""
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


def _processes_naming(text: str) -> list[str]:
    listing = subprocess.run(
        ["ps", "-axo", "pid=,command="], capture_output=True, text=True, check=True
    ).stdout
    return [row for row in listing.splitlines() if text in row and str(os.getpid()) not in row]


def _left_in(work: Path) -> list[Path]:
    return list(work.iterdir())


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return tmp_path / "work"


@pytest.fixture
def tlc(work: Path) -> TlcSpecChecker:
    return TlcSpecChecker(java=_java(), jar=JAR, work=work)


async def test_a_module_with_an_error_is_refused_at_the_path_it_was_given(
    tlc: TlcSpecChecker,
) -> None:
    files = (SysmlDocument("Bookshop/Billing/Broken.tla", BROKEN),)

    with pytest.raises(SpecInvalid) as refused:
        await tlc.read(files, "Broken")

    assert [(p.path, p.line) for p in refused.value.problems] == [
        ("Bookshop/Billing/Broken.tla", 7)
    ]


async def test_a_read_leaves_nothing_in_the_work_folder(tlc: TlcSpecChecker, work: Path) -> None:
    reading = await tlc.read((SysmlDocument("specs/Counter.tla", COUNTER),), "Counter")

    assert reading.variables == ("count",)
    assert _left_in(work) == []


async def test_a_read_past_its_deadline_is_refused_and_leaves_no_process(work: Path) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=work, read_deadline_s=0.01)

    with pytest.raises(SpecInvalid) as refused:
        await tlc.read((SysmlDocument("Counter.tla", COUNTER),), "Counter")

    assert "did not finish" in refused.value.problems[0].message
    assert _processes_naming(str(work)) == []
    assert _left_in(work) == []


class TestTlcSpecCheckerContract(SpecCheckerContract):
    @pytest.fixture
    def checker(self, tlc: TlcSpecChecker) -> SpecChecker:
        return tlc


async def test_a_check_past_its_deadline_is_incomplete_and_leaves_no_process(
    tlc: TlcSpecChecker, work: Path
) -> None:
    files = (SysmlDocument("Slow.tla", SLOW),)

    run = await tlc.check(files, "Slow", SpecConfig("Slow", "SPECIFICATION Spec\n"), deadline_s=10)

    assert run.outcome == "incomplete"
    assert run.seconds >= 10
    assert _processes_naming(str(work)) == []
    assert _left_in(work) == []


async def test_two_checks_at_once_each_run_in_a_folder_of_their_own(
    tlc: TlcSpecChecker, work: Path
) -> None:
    counter, violated = FIXTURES["Counter"], FIXTURES["Violated"]

    runs = await asyncio.gather(
        tlc.check(counter.files, "Counter", counter.config, deadline_s=120),
        tlc.check(counter.files, "Counter", counter.config, deadline_s=120),
        tlc.check(violated.files, "Violated", violated.config, deadline_s=120),
    )

    assert [run.outcome for run in runs] == ["holds", "holds", "violated"]
    assert _left_in(work) == []


def _module(name: str, body: str) -> tuple[SysmlDocument, ...]:
    return (SysmlDocument(f"specs/{name}.tla", f"---- MODULE {name} ----\n{body}====\n"),)


async def _violated(tlc: TlcSpecChecker, name: str, body: str, config: str) -> SpecRun:
    run = await tlc.check(_module(name, body), name, SpecConfig(name, config), deadline_s=120)
    assert run.outcome == "violated", run.message
    return run


async def test_a_behaviour_that_ends_by_stuttering_ends_with_a_stuttering_step_on_real_tlc(
    tlc: TlcSpecChecker, work: Path
) -> None:
    run = await _violated(
        tlc,
        "Live",
        "EXTENDS Naturals\nVARIABLE x\nInit == x = 0\nNext == x < 2 /\\ x' = x + 1\n"
        "Spec == Init /\\ [][Next]_x /\\ WF_x(Next)\nReaches == <>(x = 3)\n"
        "Other == <>(x >= 0)\n",
        "SPECIFICATION Spec\nPROPERTIES Other Reaches\n",
    )

    assert (run.violated, run.kind) == ("Reaches", "temporal property")
    assert [(step.action, dict(step.state)) for step in run.trace] == [
        ("Initial predicate", {"x": "0"}),
        ("Next", {"x": "1"}),
        ("Next", {"x": "2"}),
        ("Stuttering", {"x": "2"}),
    ]
    assert _left_in(work) == []


async def test_a_behaviour_that_ends_in_a_loop_ends_with_the_step_back_on_real_tlc(
    tlc: TlcSpecChecker,
) -> None:
    run = await _violated(
        tlc,
        "Loop",
        "EXTENDS Naturals\nVARIABLE x\nInit == x = 0\nFlip == x' = 1 - x\n"
        "Spec == Init /\\ [][Flip]_x /\\ WF_x(Flip)\nReaches == <>(x = 2)\n",
        "SPECIFICATION Spec\nPROPERTY Reaches\n",
    )

    assert [(step.action, dict(step.state)) for step in run.trace] == [
        ("Initial predicate", {"x": "0"}),
        ("Flip", {"x": "1"}),
        ("Flip", {"x": "0"}),
    ]


async def test_a_broken_action_property_has_its_trace_on_real_tlc(tlc: TlcSpecChecker) -> None:
    run = await _violated(
        tlc,
        "Action",
        "EXTENDS Naturals\nVARIABLE x\nInit == x = 0\nUp == x < 2 /\\ x' = x + 1\n"
        "Wrap == x = 2 /\\ x' = 0\nNext == Up \\/ Wrap\nSpec == Init /\\ [][Next]_x\n"
        "Grows == [][x' > x]_x\n",
        "SPECIFICATION Spec\nPROPERTY Grows\n",
    )

    assert (run.violated, run.kind) == ("Grows", "action property")
    assert [step.action for step in run.trace] == ["Initial predicate", "Up", "Up", "Wrap"]


async def test_an_initial_state_that_breaks_an_invariant_is_one_state_on_real_tlc(
    tlc: TlcSpecChecker,
) -> None:
    run = await _violated(
        tlc,
        "Initial",
        'EXTENDS Naturals\nVARIABLES x, y\nInit == x = 0 /\\ y = "a"\n'
        "Next == UNCHANGED <<x, y>>\nPos == x > 0\n",
        "INIT Init\nNEXT Next\nINVARIANT Pos\n",
    )

    assert (run.violated, run.kind) == ("Pos", "invariant")
    assert run.trace == (TraceStep("Initial predicate", {"x": "0", "y": '"a"'}),)


async def test_two_broken_temporal_properties_are_both_named_on_real_tlc(
    tlc: TlcSpecChecker,
) -> None:
    run = await _violated(
        tlc,
        "Two",
        "EXTENDS Naturals\nVARIABLE x\nInit == x = 0\nNext == x < 2 /\\ x' = x + 1\n"
        "Spec == Init /\\ [][Next]_x /\\ WF_x(Next)\nReaches == <>(x = 3)\n"
        "Also == <>(x = 4)\n",
        "SPECIFICATION Spec\nPROPERTIES Reaches Also\n",
    )

    assert run.violated == "Reaches, Also"
