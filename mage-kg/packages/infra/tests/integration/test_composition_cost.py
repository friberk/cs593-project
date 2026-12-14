"""The parts' specifications checked together: the toy's compositions, written by code from its
generated leaves, read by the real SANY and checked by the real TLC under every cfg code writes,
each within `COMPOSITION_DEADLINE_S` (plan "Taming the turns", group 4, g4.26).

The leaves are `leaf_files` over the toy's facts (`mage_infra.testing.toy_specs.FACTS`), with the
stub code writes or with the `Fill` an agent wrote (`toy_specs.fill`); the compositions are
`composed_files` over what the real SANY read of the leaves. The cfgs are `configs` over the
composition's module and the modules it extends, with the tags of its `Fill` and of its run
module (where the leaves' properties are stated again). Needs Java from mise.
"""

import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import pytest
from mage_core.specs import SpecConfig, SpecFile, SpecReading
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import BOOKSHOP, COMPOSITIONS, FACTS, LEAVES, PAYMENTS, fill
from mage_modeling.specs.checked import FAST
from mage_modeling.specs.compose import LeafProperty, composed_files
from mage_modeling.specs.configs import configs
from mage_modeling.specs.skeleton import leaf_files
from mage_modeling.specs.tags import SpecTags, read_tags
from mage_modeling.specs.verdicts import COMPOSITION_DEADLINE_S

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]
FILLED_COMPOSITIONS = ("Bookshop",)  # Payments' Fill is the stub: it states nothing of its own


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


@pytest.fixture
def tlc(tmp_path: Path) -> TlcSpecChecker:
    return TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")


def _short(qualified: str) -> str:
    return qualified.rsplit("::", 1)[-1]


@dataclass(frozen=True)
class Composition:
    module: str
    files: tuple[SpecFile, ...]
    configs: tuple[SpecConfig, ...]


def _properties(text: str) -> tuple[LeafProperty, ...]:
    tags = read_tags(text, "")
    return tuple(
        LeafProperty(
            name,
            tuple(t.text for t in tags.model.get(name, ())),
            requirement=tags.requirement[name][0].text if name in tags.requirement else None,
            unstated=tags.unstated[name][0].text if name in tags.unstated else None,
            says=tags.says[name][0].text if name in tags.says else None,
        )
        for name in sorted({*tags.requirement, *tags.unstated})
    )


def _chain(module: str, readings: Mapping[str, SpecReading]) -> SpecReading:
    """The module's reading with the constants and operators of every module it extends that was
    read: what its cfgs name."""
    chain: list[SpecReading] = []
    todo = [module]
    while todo:
        name = todo.pop()
        if name in readings and readings[name] not in chain:
            chain.append(readings[name])
            todo.extend(readings[name].extends)
    return SpecReading(
        module,
        readings[module].extends,
        tuple(c for r in chain for c in r.constants),
        tuple(v for r in chain for v in r.variables),
        tuple(o for r in chain for o in r.operators),
    )


def _tags(*texts: str) -> SpecTags:
    read = [read_tags(text, "") for text in texts]
    return SpecTags(
        requirement={k: v for t in read for k, v in t.requirement.items()},
        unstated={k: v for t in read for k, v in t.unstated.items()},
        assumptions={k: v for t in read for k, v in t.assumptions.items()},
        premise={k: v for t in read for k, v in t.premise.items()},
    )


async def _compose(
    tlc: TlcSpecChecker, part: str, *, filled: bool, fills: Mapping[str, str] | None = None
) -> Composition:
    leaves: list[SpecFile] = []
    readings: dict[str, SpecReading] = {}
    properties: dict[str, tuple[LeafProperty, ...]] = {}
    for leaf in LEAVES:
        name = _short(leaf)
        generated = leaf_files(leaf, FACTS)
        stub = generated.stub
        if filled:
            stub = SysmlDocument(stub.path, fill(name))
            properties[name] = _properties(stub.text)
        these = (generated.state, stub, generated.run)
        leaves += these
        for module in (f"{name}State", f"{name}Fill", name):
            readings[module] = await tlc.read(these, module)
    name = _short(part)
    composed = composed_files(part, FACTS, readings, properties)
    stub = composed.stub
    if filled and name in FILLED_COMPOSITIONS:
        stub = SysmlDocument(stub.path, (fills or {}).get(name, fill(name)))
    files = (*leaves, composed.system, stub, composed.run)
    for module in (f"{name}System", f"{name}Fill", name):
        readings[module] = await tlc.read(files, module)
    made = configs(name, _chain(name, readings), _tags(stub.text, composed.run.text))
    return Composition(name, files, made)


def _modules(files: tuple[SpecFile, ...]) -> set[str]:
    return {PurePosixPath(f.path).stem for f in files}


GOLDENS = REPOSITORY / "packages" / "modeling" / "tests" / "data" / "toy_skeleton"


@pytest.mark.parametrize("leaf", LEAVES)
def test_the_toys_facts_give_the_leaf_files_the_skeletons_goldens_hold(leaf: str) -> None:
    # the facts with the structure added write each leaf exactly as `test_spec_skeleton.py`'s do
    name = _short(leaf)
    generated = leaf_files(leaf, FACTS)

    assert [generated.state.text, generated.run.text, generated.stub.text] == [
        (GOLDENS / f"{name}{suffix}.tla").read_text(encoding="utf-8")
        for suffix in ("State", "", "Fill")
    ]


@pytest.mark.parametrize("part", COMPOSITIONS)
async def test_the_real_sany_reads_the_composition_of_the_toys_generated_leaves(
    tlc: TlcSpecChecker, part: str
) -> None:
    composition = await _compose(tlc, part, filled=False)

    reading = await tlc.read(composition.files, composition.module)
    assert {"Checkout", "Gateway"} <= _modules(composition.files)
    assert "Gateway_HandleCharge_takeCharge" in {op.name for op in reading.operators}


@pytest.mark.parametrize("part", COMPOSITIONS)
async def test_the_composition_of_the_stubs_is_checked_within_the_deadline(
    tlc: TlcSpecChecker, part: str
) -> None:
    composition = await _compose(tlc, part, filled=False)

    (base,) = composition.configs
    run = await tlc.check(
        composition.files, composition.module, base, deadline_s=COMPOSITION_DEADLINE_S
    )
    assert (run.outcome, run.message) == ("holds", "")
    assert run.seconds < COMPOSITION_DEADLINE_S


async def test_a_leafs_temporal_property_stated_again_in_a_composition_is_a_property(
    tlc: TlcSpecChecker,
) -> None:
    composition = await _compose(tlc, PAYMENTS, filled=True)

    (base,) = composition.configs
    assert "PROPERTY Gateway_LedgerNeverShrinks\n" in base.text
    assert "INVARIANT Gateway_LedgerNeverShrinks\n" not in base.text
    assert "INVARIANT Gateway_AtMostOneTakePerRequest\n" in base.text
    run = await tlc.check(
        composition.files, composition.module, base, deadline_s=COMPOSITION_DEADLINE_S
    )
    assert (run.outcome, run.message) == ("holds", "")


EXPECTED = {
    "Payments": ("holds", None),
    "Bookshop": ("holds", None),
    "Bookshop_lostReply": ("violated", "Gateway_AtMostOneTakePerRequest"),
    "Bookshop_twoOrders": ("violated", "Billing_InvoiceNumbersUnique"),
}
"""What each check of the filled compositions finds: a violated property is a finding of the
model (a lost reply retried charges a card twice; two orders at once race for the invoice
counter), never a run that cannot finish."""


@pytest.mark.parametrize("part", COMPOSITIONS)
async def test_every_check_of_the_toys_filled_compositions_ends_within_the_deadline(
    tlc: TlcSpecChecker, part: str
) -> None:
    composition = await _compose(tlc, part, filled=True)

    found: dict[str, tuple[str, str | None]] = {}
    for config in composition.configs:
        run = await tlc.check(
            composition.files, composition.module, config, deadline_s=COMPOSITION_DEADLINE_S
        )
        assert run.seconds < COMPOSITION_DEADLINE_S, config.name
        found[config.name] = (run.outcome, run.violated)
    assert found == {k: v for k, v in EXPECTED.items() if k.split("_")[0] == _short(part)}


HAND_ZERO = "Scenario_twoOrders_Checkout_RefundInst == {}\n"


async def test_a_scenario_of_two_overlapping_charges_runs_only_the_actions_it_raises(
    tlc: TlcSpecChecker,
) -> None:
    """Q1, part A (ADR 0059): Bookshop's `twoOrders` without the agent's own `RefundInst == {}`.
    Code writes the refunds' instances as none and the environment sends no refund, so the check
    finishes inside the `fast` profile's deadline of a composition and finds the invoice counter's
    race with the same actions, in the same order, as the check with a refund at its bound."""
    fills = {"Bookshop": fill("Bookshop").replace(HAND_ZERO, "")}
    assert fills["Bookshop"] != fill("Bookshop")
    composition = await _compose(tlc, BOOKSHOP, filled=True, fills=fills)
    [config] = [c for c in composition.configs if c.name == "Bookshop_twoOrders"]
    assert "    Checkout_RefundInst = {}\n" in config.text

    run = await tlc.check(
        composition.files, composition.module, config, deadline_s=FAST.composition
    )
    today = SpecConfig(
        config.name,
        config.text.replace(
            "Checkout_RefundInst = {}", "Checkout_RefundInst <- Bound_Checkout_RefundInst"
        ),
    )
    before = await tlc.check(
        composition.files, composition.module, today, deadline_s=COMPOSITION_DEADLINE_S
    )

    assert (run.outcome, run.violated) == ("violated", "Billing_InvoiceNumbersUnique")
    assert run.seconds < FAST.composition
    assert (before.outcome, before.violated) == (run.outcome, run.violated)
    assert [s.action for s in run.trace] == [s.action for s in before.trace]
    assert run.distinct < before.distinct
    # the environment sends no refund once no instance of Refund can take it
    refund = "Checkout_Env_paymentRequests_refundRequest"
    assert (run.coverage.get(refund, 0), before.coverage[refund] > 0) == (0, True)
