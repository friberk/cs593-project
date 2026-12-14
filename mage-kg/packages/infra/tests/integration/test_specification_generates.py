"""What the `specification` turn's code writes for the toy, part by part in the pass's waves order
(Billing, Gateway, Payments, Bookshop), read by the real SANY as the runner would read it: each
turn gets the leaf files of its part and of the pieces it models in place, then, once those are
read, its composition and its cfgs. The facts are the toy's specification facts
(`mage_infra.testing.toy_specs.FACTS`), as the readers of steps, performs and guards will give
them."""

import subprocess
from pathlib import Path, PurePosixPath

import pytest
from mage_core.specs import SpecFile, SpecReading
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.testing.toy_specs import FACTS
from mage_modeling.recipe import GenerateInput, PartRef, Turn
from mage_modeling.stages.specification import SPECIFICATION

REPOSITORY = Path(__file__).resolve().parents[4]
JAR = default_jar()
WAVES = (
    PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False),
    PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", is_root=False),
    PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False),
    PartRef("Bookshop", "Bookshop.sysml", is_root=True),
)


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


def _turn() -> Turn:
    assert SPECIFICATION.after is not None
    return SPECIFICATION.after


async def _read(
    tlc: TlcSpecChecker,
    files: dict[str, SpecFile],
    readings: dict[str, SpecReading],
    changed: set[str],
) -> dict[str, SpecReading]:
    """The readings, with the modules of the files `changed` (and those that extend them) read
    again: as the runner reads a module whose files changed."""
    found = tuple(files.values())
    again = {PurePosixPath(p).stem for p in changed if p.endswith(".tla")}
    for module in sorted(PurePosixPath(p).stem for p in files if p.endswith(".tla")):
        if module in again or module not in readings or set(readings[module].extends) & again:
            readings[module] = await tlc.read(found, module)
    return readings


async def test_the_toy_s_turns_write_three_leaves_and_two_compositions_that_sany_reads(
    tmp_path: Path,
) -> None:
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    generates = _turn().generates
    assert generates is not None
    checkout: dict[str, SpecFile] = {}
    readings: dict[str, SpecReading] = {}
    by_turn: dict[str, list[str]] = {}
    for part in WAVES:
        written: tuple[SpecFile, ...] = ()
        # before the round, and after it: the second call sees what the first wrote, read
        for _ in range(2):
            written = generates(GenerateInput(part, FACTS, tuple(checkout.values()), readings))
            changed = {f.path for f in written if checkout.get(f.path) != f}
            checkout.update((f.path, f) for f in written)
            readings = await _read(tlc, checkout, readings, changed)
        by_turn[part.path] = sorted(f.path for f in written)

    assert by_turn == {
        "Bookshop/Billing": [
            "Bookshop/Billing/Billing.cfg",
            "Bookshop/Billing/Billing.tla",
            "Bookshop/Billing/BillingState.tla",
        ],
        "Bookshop/Payments/Gateway": [
            "Bookshop/Payments/Gateway/Gateway.cfg",
            "Bookshop/Payments/Gateway/Gateway.tla",
            "Bookshop/Payments/Gateway/GatewayState.tla",
        ],
        "Bookshop/Payments": [
            "Bookshop/Payments/Checkout.cfg",
            "Bookshop/Payments/Checkout.tla",
            "Bookshop/Payments/CheckoutState.tla",
            "Bookshop/Payments/Payments.cfg",
            "Bookshop/Payments/Payments.tla",
            "Bookshop/Payments/PaymentsSystem.tla",
        ],
        "Bookshop": [
            "Bookshop/Bookshop.cfg",
            "Bookshop/Bookshop.tla",
            "Bookshop/BookshopSystem.tla",
        ],
    }
    stubs = sorted(p for p in checkout if p.endswith("Fill.tla"))
    assert stubs == [
        "Bookshop/Billing/BillingFill.tla",
        "Bookshop/BookshopFill.tla",
        "Bookshop/Payments/CheckoutFill.tla",
        "Bookshop/Payments/Gateway/GatewayFill.tla",
        "Bookshop/Payments/PaymentsFill.tla",
    ]
    assert set(readings) >= {"Billing", "Checkout", "Gateway", "Payments", "Bookshop"}
    assert [_writers(stub) for stub in stubs] == [
        ["Bookshop/Billing"],
        ["Bookshop"],
        ["Bookshop/Payments"],
        ["Bookshop/Payments/Gateway"],
        ["Bookshop/Payments"],
    ]


def _writers(path: str) -> list[str]:
    """The parts whose turn may write `path`: one, for each agent file."""
    return [p.path for p in WAVES if PurePosixPath(f"/{path}").full_match(_turn().writable(p)[0])]
