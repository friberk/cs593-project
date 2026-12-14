"""What the runner gives the real SANY and how it names each part, on the toy's specification
files as the four specification turns (Billing, Gateway, Payments, Bookshop) leave them: every
module a part's check needs is among the files it is given, and a part is named by its definition
in the model (the piece `Checkout` modelled in place is `Payments::Checkout`). Bug `mtk-p6m.129`."""

import subprocess
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.specs import SpecFile, SpecReading
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import FACTS
from mage_modeling.derivation.spec_readings import SpecChecks, given_to_checker
from mage_modeling.recipe import GenerateInput, PartRef
from mage_modeling.specs.checked import FULL, spec_parts, spec_problems
from mage_modeling.stages.specification import SPECIFICATION

REPOSITORY = Path(__file__).resolve().parents[4]
JAR = default_jar()
BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", is_root=False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
BOOKSHOP = PartRef("Bookshop", "Bookshop.sysml", is_root=True)


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


async def _the_toys_files(tlc: TlcSpecChecker) -> tuple[SpecFile, ...]:
    """The files of the four turns in the waves order, each turn's code writing before and after
    reading what it wrote, as the runner does."""
    assert SPECIFICATION.after is not None
    generates = SPECIFICATION.after.generates
    assert generates is not None
    checkout: dict[str, SpecFile] = {}
    readings: dict[str, SpecReading] = {}
    for part in (BILLING, GATEWAY, PAYMENTS, BOOKSHOP):
        for _ in range(3):
            written = generates(GenerateInput(part, FACTS, tuple(checkout.values()), readings))
            checkout.update((f.path, f) for f in written)
            found = tuple(checkout.values())
            for module in sorted(PurePosixPath(p).stem for p in checkout if p.endswith(".tla")):
                readings[module] = await tlc.read(found, module)
    return tuple(sorted(checkout.values(), key=lambda f: f.path))


async def test_each_turn_s_checks_are_given_every_module_sany_needs_and_name_the_model_s_parts(
    tmp_path: Path,
) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    files = await _the_toys_files(tlc)
    checks = SpecChecks(tlc, cast(Any, None), cast(Any, None), FULL)
    found = spec_parts(files, FACTS)

    expected = {
        BILLING: ["Billing::Billing"],
        GATEWAY: ["Gateway::Gateway"],
        PAYMENTS: ["Payments::Checkout", "Payments::Payments"],  # a piece modelled in place too
        BOOKSHOP: [
            "Billing::Billing",
            "Bookshop::Bookshop",
            "Gateway::Gateway",
            "Payments::Checkout",
            "Payments::Payments",
        ],
    }
    for turn, parts in expected.items():
        within = None if turn.is_root else turn.path
        checked, _, read = await checks.read_chains(files, found, within, run=True)
        assert sorted(part for part, _, _ in checked) == parts, turn.path
        for part, module, fill in checked:
            reading, problems = read[fill]
            assert problems == (), (turn.path, part)  # SANY found every module it needed
            assert reading is not None
            assert reading.module == module


async def test_a_composition_is_given_every_module_of_its_folder_and_of_the_folders_below_it(
    tmp_path: Path,
) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    files = await _the_toys_files(tlc)
    modules = [f for f in files if f.path.endswith(".tla")]
    found = {part: (module, fill) for part, module, fill in spec_parts(files, FACTS)}

    for part, definition in (
        ("Payments", "Payments::Payments"),
        ("Bookshop", "Bookshop::Bookshop"),
    ):
        module, fill = found[definition]
        given = {PurePosixPath(f.path).stem for f in given_to_checker(module, fill, modules)}
        needed = {
            "Payments": {"Checkout", "Gateway"},
            "Bookshop": {"Billing", "Checkout", "Gateway", "Payments"},
        }[part]
        assert needed <= given, part


async def test_the_roots_checks_are_given_the_generated_texts_of_every_part_they_check(
    tmp_path: Path,
) -> None:
    """Bug `mtk-p6m.141`: at the root the checks hold every part, so each part's generated files
    are among what code writes, or its generated operators read as the agent's own."""
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    files = await _the_toys_files(tlc)
    assert SPECIFICATION.after is not None
    generates = SPECIFICATION.after.generates
    graph = CodeGraph((), ())

    async def code_graph(_: FrozenIndex) -> CodeGraph:
        return graph

    checks = SpecChecks(
        tlc, cast(RunFiles, SimpleNamespace(code_graph=code_graph)), cast(Any, None), FULL
    )
    frozen = FrozenIndex("v", frozenset(), frozenset(), tmp_path / "g", tmp_path / "r", {})

    inputs = await checks.spec_inputs(
        files, FACTS, frozen, "", generator=generates, within=None, own_part=BOOKSHOP
    )

    assert inputs is not None
    assert {
        "Bookshop/Billing/Billing.tla",
        "Bookshop/Billing/BillingState.tla",
        "Bookshop/Payments/Gateway/Gateway.tla",
        "Bookshop/Payments/Checkout.tla",
        "Bookshop/Payments/Payments.tla",
        "Bookshop/Bookshop.tla",
    } <= set(inputs.generated)
    untied = [
        p for p in spec_problems(inputs, FACTS, frozenset()) if p.code == "spec-property-untied"
    ]
    assert not [p for p in untied if "genVars" in p.message or "AgentKeepsGenerated" in p.message]
