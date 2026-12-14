"""A part with pieces that performs an action is specified (rulings R40, executable support), on
the toy.

On the real run of 2026-11-30 (`toy-4`) the real model cut Payments into pieces and performed
`Payments::ChargeOrder`, the toy's main way in, on Payments itself. Here the toy's model is
rewritten by hand to that shape (`payments_performing`): Payments performs `ChargeOrder` and
`Refund` itself, asks Gateway, its piece, through its own port `cards`, and Billing through its own
`invoices`. The behavior pass's exact checks accept it, read by the real OpenSysML tool; the
specification's generator writes Payments' own actions as a module of its own (`PaymentsOwn`),
instantiated in Payments' composition and in Bookshop's, and leaves nothing out.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument
from mage_infra.fs.reading import FsFileReader
from mage_infra.testing.toy_derivation import BEHAVIOR_TURNS, STRUCTURE_TURNS
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    held_in,
    payments_performing,
    the_toys_fills,
    the_toys_finished_model,
    the_toys_model,
)
from mage_infra.testing.toy_spec_runs import Graph, Specs, generator_of, turn_part
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.checked import FULL, spec_verdicts
from mage_modeling.specs.generate import generated_files, left_out, not_specified, unwritten
from mage_modeling.stages.verdicts import verdicts_documents

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PAYMENTS = "Payments::Payments"
BOOKSHOP = "Bookshop::Bookshop"


def the_shape() -> Model:
    return payments_performing(the_toys_model((*STRUCTURE_TURNS, *BEHAVIOR_TURNS)))


async def test_the_behavior_pass_accepts_payments_performing_its_ways_in(toy: Toy) -> None:
    assert await toy.problems(the_shape(), toy.graph, held=held_in("behavior")) == []


async def test_payments_own_actions_are_written_as_a_module_of_their_own(toy: Toy) -> None:
    model = the_shape()
    facts = await toy.tool.facts([SysmlDocument(path, model[path]) for path in sorted(model)])

    paths = [f.path for f in generated_files(PAYMENTS, facts, (), {})]

    assert "Bookshop/Payments/PaymentsOwnState.tla" in paths
    assert "Bookshop/Payments/PaymentsOwn.tla" in paths
    assert "Bookshop/Payments/PaymentsOwnFill.tla" in paths
    assert left_out(PAYMENTS, facts) == ()
    assert left_out(BOOKSHOP, facts) == ()
    assert not_specified(PAYMENTS, facts) == ()
    assert unwritten(PAYMENTS, facts) == ()


# --- specified with the real SANY and TLC ---------------------------------------------------------

PARTS = ("Billing::Billing", "Gateway::Gateway", PAYMENTS, BOOKSHOP)
CHECKOUT_FILL = "Bookshop/Payments/CheckoutFill.tla"
OWN_FILL = "Bookshop/Payments/PaymentsOwnFill.tla"
PAYMENTS_FILL = "Bookshop/Payments/PaymentsFill.tla"
BOOKSHOP_FILL = "Bookshop/BookshopFill.tla"
ORDER = """
\\* A charge taken is answered only once Gateway, the piece the request reaches, has had the card
\\* provider take it: the request reached the piece and its answer came back first.
\\* @model AnsweredAfterTheGateway Payments::ChargeOrder::answer
\\* @unstated AnsweredAfterTheGateway "No document states it; charge_order answers after charge."
\\* @says AnsweredAfterTheGateway "An order is answered as charged once the provider took it."
AnsweredAfterTheGateway == \\A a \\in PaymentsOwn_answered : a[2] => Gateway_ledger[a[1]] >= 1
"""
WRONG_ORDER = ORDER.replace("AnsweredAfterTheGateway", "AnsweredBeforeTheGateway").replace(
    "a[2] => Gateway_ledger[a[1]] >= 1", "a[2] => Gateway_ledger[a[1]] = 0"
)


def own_fills(composition_property: str = ORDER) -> Model:
    """The toy's Fills for this shape: Checkout's becomes Payments' own module's (its two actions
    are now Payments' own, at `cards` where Checkout had `gateway`); the compositions name that
    instance for Checkout's; Payments' composition states the order of the request across its
    piece."""
    fills = dict(the_toys_fills())
    own = fills.pop(CHECKOUT_FILL)
    own = own.replace("CheckoutFill", "PaymentsOwnFill").replace(
        "CheckoutState", "PaymentsOwnState"
    )
    own = own.replace("PaymentsOwnFill Payments::Checkout", f"PaymentsOwnFill {PAYMENTS}")
    fills[OWN_FILL] = own.replace("ch_gateway_", "ch_cards_")
    fills[BOOKSHOP_FILL] = fills[BOOKSHOP_FILL].replace("Checkout_", "PaymentsOwn_")
    return edited(fills, PAYMENTS_FILL, "====\n", f"{composition_property}====\n")


@dataclass
class Written:
    files: dict[str, str] = field(default_factory=dict[str, str])

    def spec_files(self) -> list[SpecFile]:
        return [SysmlDocument(path, self.files[path]) for path in sorted(self.files)]


async def specified(
    toy: Toy, folder: Path, model: Mapping[str, str], fills: Mapping[str, str]
) -> tuple[SpecInputs, list[tuple[str, str]], str]:
    """The specifications of `model` as the runner writes and checks them, the exact checks'
    problems of the specification pass, and what the verdicts pass writes of them."""
    documents = [SysmlDocument(path, model[path]) for path in sorted(model)]
    facts = await toy.tool.facts(documents)
    specs = Specs.of(Graph.of(toy.index, folder))
    generator = generator_of("specification")
    assert generator is not None
    written = Written(dict(fills))
    for definition in PARTS:
        await specs.complete(written, turn_part(definition, facts), facts, generator)
    inputs = await specs.inputs(written, facts, only=None, generator=generator)
    assert inputs is not None
    found = await toy.problems(
        dict(model), toy.graph, held=held_in("specification"), specifications=inputs
    )
    (attached,) = [
        d.text
        for d in verdicts_documents(facts, documents, inputs)
        if d.path.endswith("Specifications.sysml")
    ]
    return inputs, found, attached


def verdict(inputs: SpecInputs, module: str, prop: str) -> str:
    (spec,) = [s for s in inputs.parts if s.module == module]
    return next(v.result for v in spec_verdicts(spec) if v.property == prop)


async def test_payments_own_actions_are_specified_and_checked_by_the_real_tlc(
    toy: Toy, tmp_path: Path
) -> None:
    model = payments_performing(the_toys_finished_model())

    inputs, found, attached = await specified(toy, tmp_path, model, own_fills())

    assert found == []
    assert {s.module for s in inputs.parts} >= {"PaymentsOwn", "Payments", "Bookshop"}
    assert verdict(inputs, "PaymentsOwn", "DeclinedIsAnsweredNotDone") == "holds"
    assert verdict(inputs, "Payments", "AnsweredAfterTheGateway") == "holds"
    assert "verification def PaymentsOwnSpecification {" in attached
    assert "@Mage::Specification about Payments::ChargeOrder, Payments::Refund {" in attached
    (bookshop,) = [
        line
        for line in attached.splitlines()
        if "@Mage::Specification about" in line and 'module = "Bookshop";' in line
    ]
    assert "Payments::ChargeOrder" in bookshop
    assert "@Mage::NotSpecified about Payments::Payments" not in attached


async def test_the_runner_checks_the_composition_under_its_own_cfg_beside_the_own_module(
    toy: Toy, tmp_path: Path
) -> None:
    """Bug `mtk-r1u.60` (the real run `toy-acp-5`): a part with pieces that performs has two
    modules, its own actions' (`PaymentsOwn`) and its composition (`Payments`), and the runner's
    checks (`SpecChecks`, not the replay's) gave both the reading of the one whose Fill sorts last,
    so the composition was checked under a cfg written from `PaymentsOwn`'s constants, and TLC
    said a constant of the composition "is not assigned a value by the configuration file"."""
    model = payments_performing(the_toys_finished_model())
    documents = [SysmlDocument(path, model[path]) for path in sorted(model)]
    facts = await toy.tool.facts(documents)
    graph = Graph.of(toy.index, tmp_path)
    specs = Specs.of(graph)
    generator = generator_of("specification")
    assert generator is not None
    written = Written(dict(own_fills()))
    for definition in PARTS:
        await specs.complete(written, turn_part(definition, facts), facts, generator)
    checks = SpecChecks(specs.checker, graph.files, FsFileReader(), FULL)
    payments = turn_part(PAYMENTS, facts)

    inputs = await checks.spec_inputs(
        written.spec_files(),
        facts,
        graph.frozen,
        str(graph.repository),
        generator=generator,
        within=payments.path,
        own_part=payments,
    )

    assert inputs is not None
    assert {s.module: s.reading.module for s in inputs.parts if s.reading is not None} == {
        "PaymentsOwn": "PaymentsOwn",
        "Payments": "Payments",
    }
    assert verdict(inputs, "Payments", "AnsweredAfterTheGateway") == "holds"
    assert verdict(inputs, "PaymentsOwn", "DeclinedIsAnsweredNotDone") == "holds"
    found = await toy.problems(
        dict(model), toy.graph, held=held_in("specification"), specifications=inputs
    )
    # the Fills of this turn's two modules; the other parts' are not checked in it
    assert [p for p in found if p[1].startswith("Bookshop/Payments/Payments")] == []


async def test_an_answer_before_the_piece_answered_is_found_violated_by_the_real_tlc(
    toy: Toy, tmp_path: Path
) -> None:
    model = payments_performing(the_toys_finished_model())

    inputs, _, _ = await specified(toy, tmp_path, model, own_fills(WRONG_ORDER))

    assert verdict(inputs, "Payments", "AnsweredBeforeTheGateway") == "violated"
