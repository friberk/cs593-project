"""A scenario runs only the actions it raises (Q1, part A, ADR 0059), on the toy's Checkout with
the real TLC: an action of the agent's own that only a scenario reaches is reached in a scenario
that raises the action it belongs to, and is `spec-step-unreached` when every scenario that would
reach it leaves that action at no instance.

Checkout is `leaf_files` over the toy's facts with the Fill an agent wrote (`toy_specs.fill`),
given a fault of its own: `Refund_Lose`, an answer of the card provider to a refund that is lost,
taken only where `LoseLimit` allows it, which the base keeps at 0. Needs Java from mise.
"""

import subprocess
from pathlib import Path

import pytest
from mage_core.specs import SpecReading, SpecRun
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import CHECKOUT, FACTS, fill
from mage_modeling.specs import PartSpec
from mage_modeling.specs.configs import config_kind, configs
from mage_modeling.specs.skeleton import leaf_files
from mage_modeling.specs.tags import read_tags
from mage_modeling.specs.verdicts import run_problems

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]
DEADLINE_S = 120.0

LOSE = """
\\* @model LoseLimit Payments::Refund
\\* @bound LoseLimit "how many answers of the card provider to a refund may be lost"
CONSTANT LoseLimit
Bound_LoseLimit == 0

\\* @model Refund_Lose Payments::Refund
Refund_Lose(p) ==
    /\\ LoseLimit > 0
    /\\ step_Refund[p] = "answer"
    /\\ answered' = answered \\cup {<<"lost", FALSE>>}
    /\\ UNCHANGED genVars

AgentNext == \\E p \\in RefundInst : Refund_Lose(p)
"""

REFUND_LOST = """
\\* @assumption lostRefund "an answer to a refund may be lost"
Scenario_lostRefund_LoseLimit == 1
Scenario_lostRefund_RefundInst == {"refund1"}
"""

CHARGE_LOST = """
\\* @assumption lostCharge "an answer may be lost while an order is charged"
Scenario_lostCharge_LoseLimit == 1
Scenario_lostCharge_ChargeOrderInst == {"chargeOrder1"}
"""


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


def _fill(scenario: str) -> str:
    text = fill("Checkout").replace("AgentNext == FALSE\n", LOSE + scenario)
    assert "Refund_Lose" in text
    return text


async def _spec(tlc: TlcSpecChecker, scenario: str) -> PartSpec:
    generated = leaf_files(CHECKOUT, FACTS)
    stub = SysmlDocument(generated.stub.path, _fill(scenario))
    files = (generated.state, stub, generated.run)
    readings = [await tlc.read(files, m) for m in ("CheckoutState", "CheckoutFill", "Checkout")]
    reading = SpecReading(
        "Checkout",
        readings[-1].extends,
        tuple(c for r in readings for c in r.constants),
        tuple(v for r in readings for v in r.variables),
        tuple(o for r in readings for o in r.operators),
    )
    runs: list[SpecRun] = []
    for config in configs("Checkout", reading, read_tags(stub.text, stub.path)):
        if config_kind("Checkout", config.name)[0] in ("base", "scenario"):
            runs.append(await tlc.check(files, "Checkout", config, deadline_s=DEADLINE_S))
    return PartSpec(CHECKOUT, "Checkout", files, reading, (), tuple(runs))


def _run(spec: PartSpec, config: str) -> SpecRun:
    return next(r for r in spec.runs if r.config == config)


def _unreached(spec: PartSpec) -> list[str]:
    models = {"Refund_Lose": "Payments::Refund"}
    found = run_problems(spec, models, deadline_s=DEADLINE_S)
    return [p.message for p in found if p.code == "spec-step-unreached"]


async def test_an_agents_action_is_reached_in_a_scenario_that_raises_its_action(
    tlc: TlcSpecChecker,
) -> None:
    spec = await _spec(tlc, REFUND_LOST)

    base, scenario = _run(spec, "Checkout"), _run(spec, "Checkout_lostRefund")
    assert (base.outcome, base.coverage["Refund_Lose"]) == ("holds", 0)
    assert scenario.coverage["Refund_Lose"] > 0
    assert _unreached(spec) == []


async def test_an_agents_action_is_unreached_where_its_action_is_left_at_no_instance(
    tlc: TlcSpecChecker,
) -> None:
    spec = await _spec(tlc, CHARGE_LOST)

    base, scenario = _run(spec, "Checkout"), _run(spec, "Checkout_lostCharge")
    assert base.outcome == "holds"
    assert scenario.coverage.get("Refund_Lose", 0) == 0
    assert _unreached(spec) == [
        "the action Refund_Lose is never taken in the base run or any scenario: its step "
        "Payments::Refund cannot be reached. A scenario runs only the actions whose Inst it "
        "sets, and lostCharge and twoOrders set none of Refund (RefundInst = {}): the scenario "
        "meant to reach Refund_Lose must set Scenario_<s>_RefundInst too."
    ]
