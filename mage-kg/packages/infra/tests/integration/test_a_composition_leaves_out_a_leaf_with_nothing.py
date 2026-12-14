"""A composition leaves out a leaf whose agent said it has nothing to specify (rulings R36): the
toy's Payments, composed of Checkout and Gateway, with Checkout's Fill saying `@nothing` with a
reason and Gateway's the toy's own. The generator writes Payments' composition of Gateway alone,
with Checkout's side of their connection left open as an outside part's port is, and the real
TLC checks its base run: it holds and takes no step of Checkout. Needs Java from
once."""

import subprocess
from pathlib import Path, PurePosixPath

import pytest
from mage_core.specs import SpecConfig, SpecFile, SpecInvalid, SpecReading
from mage_core.sysml import SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import FACTS, fill
from mage_modeling.recipe import GenerateInput, PartRef
from mage_modeling.stages.specification import SPECIFICATION

REPOSITORY = Path(__file__).resolve().parents[4]
JAR = default_jar()
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", is_root=False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
CHECKOUT_FILL = "Bookshop/Payments/CheckoutFill.tla"
NOTHING = '\\* @nothing "Checkout only passes the order on: nothing to check step by step."\n'


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


async def _turn(
    tlc: TlcSpecChecker,
    part: PartRef,
    checkout: dict[str, SpecFile],
    readings: dict[str, SpecReading],
) -> None:
    """Code's files for the part's turn, written and read until a call changes nothing, as the
    runner writes them before and after a round: a module the checker refuses is not read, as
    the runner keeps none for it."""
    generates = SPECIFICATION.after.generates if SPECIFICATION.after else None
    assert generates is not None
    for _ in range(4):
        made = generates(GenerateInput(part, FACTS, tuple(checkout.values()), readings))
        changed = [f for f in made if checkout.get(f.path) != f]
        if not changed:
            return
        checkout.update((f.path, f) for f in changed)
        files = tuple(checkout.values())
        for module in sorted(PurePosixPath(p).stem for p in checkout if p.endswith(".tla")):
            try:
                readings[module] = await tlc.read(files, module)
            except SpecInvalid:  # written over readings older than its leaves: the next call
                readings.pop(module, None)


def _write(checkout: dict[str, SpecFile], path: str, text: str) -> None:
    checkout[path] = SysmlDocument(path, text)


async def test_the_composition_holds_without_the_leaf_that_says_nothing(tmp_path: Path) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    checkout: dict[str, SpecFile] = {}
    readings: dict[str, SpecReading] = {}
    await _turn(tlc, GATEWAY, checkout, readings)
    _write(checkout, "Bookshop/Payments/Gateway/GatewayFill.tla", fill("Gateway"))
    await _turn(tlc, PAYMENTS, checkout, readings)  # Checkout's stub, then the composition
    stub = checkout[CHECKOUT_FILL].text
    head, extends, rest = stub.partition("\nEXTENDS CheckoutState\n")
    _write(checkout, CHECKOUT_FILL, f"{head}{extends}{NOTHING}{rest}")
    _write(checkout, "Bookshop/Payments/PaymentsFill.tla", fill("Payments"))
    await _turn(tlc, PAYMENTS, checkout, readings)

    system = checkout["Bookshop/Payments/PaymentsSystem.tla"].text
    assert "INSTANCE Gateway" in system
    assert "INSTANCE Checkout" not in system
    assert "Checkout_" not in system
    base = SpecConfig("Payments", checkout["Bookshop/Payments/Payments.cfg"].text)
    modules = tuple(f for f in checkout.values() if f.path.endswith(".tla"))
    run = await tlc.check(modules, "Payments", base, deadline_s=300)
    assert (run.outcome, run.message) == ("holds", "")
    assert run.coverage  # Gateway's steps are taken
    assert not [action for action in run.coverage if action.startswith("Checkout")]
    assert all(count > 0 for action, count in run.coverage.items() if "AgentNext" not in action)
