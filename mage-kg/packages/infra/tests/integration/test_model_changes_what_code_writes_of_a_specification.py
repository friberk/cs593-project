"""Changing the model changes what code writes of a specification, and what the hold refuses of
the agent's Fill (the TLA+ design, spec section 7).

The toy's finished model, with the Fill files of its specification turns, is specified as the
runner does it: for the turn of each part, code writes the files of its modules from the model
and from the Fills (called again over what the real checker read, until a call changes nothing),
then the exact checks of the specification pass hold every part's specification, each module read
and run by the real checker (the real OpenSysML tool reads the model's facts). Each test alters a
copy of the model in the test: the toy's script, its Fills and its repository are untouched.

In the toy, Payments' `ChargeOrder` asks billing for the invoice only after a charge that was
taken (`first charged if takeOutcome.ok then askInvoice`), and code writes that guard into the
generated `ChargeOrder_askInvoice`. Gateway's Fill answers `HandleCharge`'s two steps, and
Checkout's Fill reads what `Refund` takes in.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from mage_core.specs import SpecFile
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    held_in,
    the_toys_fills,
    the_toys_finished_model,
)
from mage_infra.testing.toy_spec_runs import Graph, Specs, generator_of, turn_part

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PARTS = ("Billing::Billing", "Gateway::Gateway", "Payments::Payments", "Bookshop::Bookshop")
"""The definitions whose turns specify, pieces before the part above them, as the script plays."""

PAYMENTS_FILE = "Bookshop/Payments.sysml"
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"
CHECKOUT = "Bookshop/Payments/Checkout.tla"
CHECKOUT_FILL = "Bookshop/Payments/CheckoutFill.tla"
GATEWAY = "Bookshop/Payments/Gateway/Gateway.tla"
GATEWAY_FILL = "Bookshop/Payments/Gateway/GatewayFill.tla"
BOOKSHOP_FILL = "Bookshop/BookshopFill.tla"
BOOKSHOP_CFG = "Bookshop/Bookshop.cfg"

ASK_INVOICE = "ChargeOrder_askInvoice(p) ==\n"
TAKEN = 'step_ChargeOrder[p] = "takeOutcome" /\\ got_ChargeOrder_takeOutcome[p]'
"""What code writes for askInvoice's guard `if takeOutcome.ok`: the step before it, and the
outcome that step took."""
UNGUARDED = 'step_ChargeOrder[p] = "takeOutcome"))'


@dataclass
class Written:
    """The specification files as the turns leave them, by path."""

    files: dict[str, str] = field(default_factory=dict[str, str])

    def spec_files(self) -> list[SpecFile]:
        return [SysmlDocument(path, self.files[path]) for path in sorted(self.files)]


@dataclass(frozen=True)
class Specified:
    """What code wrote of a model's specifications, and what the exact checks of the
    specification pass find in them, as `(code, file)` once each (a problem of a line is named by
    its file)."""

    files: dict[str, str]
    problems: set[tuple[str, str]]

    def action(self, path: str, header: str) -> str:
        """The generated action whose definition starts with `header`, up to the next blank line."""
        text = self.files[path]
        return text[text.index(header) :].split("\n\n")[0]


async def specified(
    toy: Toy, folder: Path, model: Mapping[str, str], fills: Mapping[str, str]
) -> Specified:
    documents = [SysmlDocument(path, model[path]) for path in sorted(model)]
    assert await toy.tool.check(documents) == (), "the model is valid"
    facts = await toy.tool.facts(documents)
    specs = Specs.of(Graph.of(toy.index, folder))
    generator = generator_of("specification")
    assert generator is not None
    written = Written(dict(fills))
    for definition in PARTS:
        await specs.complete(written, turn_part(definition, facts), facts, generator)
    inputs = await specs.inputs(written, facts, only=None, generator=generator)
    found = await toy.problems(
        dict(model), toy.graph, held=held_in("specification"), specifications=inputs
    )
    return Specified(written.files, {(code, where.split(":")[0]) for code, where in found})


def without_the_guard(model: Mapping[str, str]) -> Model:
    """`ChargeOrder` without the decision on whether the charge was taken: the invoice is asked
    for straight after the outcome."""
    changed = edited(model, PAYMENTS_FILE, "        decide charged;\n", "")
    changed = edited(
        changed,
        PAYMENTS_FILE,
        "        first takeOutcome then charged;\n",
        "        first takeOutcome then askInvoice;\n",
    )
    changed = edited(
        changed, PAYMENTS_FILE, "        first charged if takeOutcome.ok then askInvoice;\n", ""
    )
    return edited(
        changed, PAYMENTS_FILE, "        first charged if not takeOutcome.ok then answer;\n", ""
    )


def with_a_step(model: Mapping[str, str]) -> Model:
    """`HandleCharge` with a step, `confirm`, between taking the charge and answering."""
    changed = edited(
        model,
        GATEWAY_FILE,
        "        action answer send ok via charges;\n",
        "        action confirm send ok via charges;\n        action answer send ok via charges;\n",
    )
    return edited(
        changed,
        GATEWAY_FILE,
        "        first takeCharge then answer;\n",
        "        first takeCharge then confirm;\n        first confirm then answer;\n",
    )


def without_the_answer(model: Mapping[str, str]) -> Model:
    """`Refund` without its `answer`: it takes the refund, asks for it and takes the outcome."""
    changed = edited(
        model,
        PAYMENTS_FILE,
        "        action answer send takeOutcome.ok via paymentRequests;\n"
        "        first start then takeRequest;",
        "        first start then takeRequest;",
    )
    return edited(
        changed,
        PAYMENTS_FILE,
        "        first takeOutcome then answer;\n        first answer then takeRequest;\n",
        "        first takeOutcome then takeRequest;\n",
    )


CONFIRM_HOOKS = (
    "HandleCharge_confirm_Guard(p) == {guard}\n"
    "HandleCharge_confirm_Effect(p) == UNCHANGED agentVars\n"
)
CONFIRM_TIE = (
    "\\* @code HandleCharge_confirm services/payments/gateway/client.py charge "
    '"return ChargeResult(ok=True, charge_id=body[\\"id\\"])"\n'
)
AFTER_ANSWER = "    /\\ UNCHANGED <<attempt, ledger, errors, lost>>\n"
"""The last line of `HandleCharge_answer_Effect` in Gateway's Fill, once there."""


def with_the_hooks_of_confirm(fills: Mapping[str, str], guard: str, tie: str = "") -> Model:
    """Gateway's Fill with the guard and the effect of `confirm` after those of `answer`, as the
    agent writes them, the tie first when given."""
    return edited(
        fills,
        GATEWAY_FILL,
        AFTER_ANSWER,
        f"{AFTER_ANSWER}\n{tie}{CONFIRM_HOOKS.format(guard=guard)}",
    )


async def test_the_toys_askinvoice_is_guarded_by_the_charge_that_was_taken(
    toy: Toy, tmp_path: Path
) -> None:
    found = await specified(toy, tmp_path, the_toys_finished_model(), the_toys_fills())

    assert TAKEN in found.action(CHECKOUT, ASK_INVOICE)
    assert found.problems == set()


async def test_without_the_guard_code_writes_askinvoice_unguarded_and_the_property_is_still_checked(
    toy: Toy, tmp_path: Path
) -> None:
    model = without_the_guard(the_toys_finished_model())

    found = await specified(toy, tmp_path, model, the_toys_fills())

    asked = found.action(CHECKOUT, ASK_INVOICE)
    assert UNGUARDED in asked
    assert TAKEN not in asked
    assert "INVARIANT PaidOrderIsInvoiced" in found.files[BOOKSHOP_CFG]
    assert found.problems == set()


async def test_a_step_the_fill_does_not_know_makes_the_fill_invalid(
    toy: Toy, tmp_path: Path
) -> None:
    """Code writes the new action calling the guard and the effect an agent writes, which the old
    Fill does not have: the checker refuses the module, and the problems are the agent's Fill's,
    each module that holds it named once."""
    found = await specified(toy, tmp_path, with_a_step(the_toys_finished_model()), the_toys_fills())

    assert "HandleCharge_confirm_Guard(p)" in found.files[GATEWAY]
    assert found.problems == {
        ("spec-invalid", GATEWAY_FILL),
        ("spec-invalid", BOOKSHOP_FILL),
    }


async def test_a_step_whose_hooks_are_not_written_yet_is_untied_and_unreached(
    toy: Toy, tmp_path: Path
) -> None:
    """With the guard and the effect there but the guard never true and no tie to the code, the
    new action is `spec-tie-missing`, and every step of the specifications that cannot be taken
    without it is `spec-step-unreached`."""
    fills = with_the_hooks_of_confirm(the_toys_fills(), "FALSE")

    found = await specified(toy, tmp_path, with_a_step(the_toys_finished_model()), fills)

    assert ("spec-tie-missing", GATEWAY_FILL) in found.problems
    assert {file for code, file in found.problems if code == "spec-step-unreached"} == {
        GATEWAY_FILL,
        "Bookshop/Payments/PaymentsFill.tla",
        BOOKSHOP_FILL,
    }
    assert {code for code, _ in found.problems} == {"spec-tie-missing", "spec-step-unreached"}


async def test_a_step_whose_effect_is_written_and_tied_to_the_code_is_accepted(
    toy: Toy, tmp_path: Path
) -> None:
    fills = with_the_hooks_of_confirm(the_toys_fills(), 'phase[p] = "replied"', CONFIRM_TIE)

    found = await specified(toy, tmp_path, with_a_step(the_toys_finished_model()), fills)

    assert found.problems == set()


async def test_a_fill_that_reads_what_a_removed_step_took_in_is_invalid(
    toy: Toy, tmp_path: Path
) -> None:
    """Without `Refund`'s `answer`, the outcome it took in is read by nothing, so code no longer
    writes `got_Refund_takeOutcome`, which Checkout's Fill reads (`Outcome_refunded`): SANY refuses
    it, in the Fill of Checkout and in the one of Bookshop that states it again. (The Fill's
    `Refund_answer_Guard` and tie are left dead and refused by no rule.)"""
    found = await specified(
        toy, tmp_path, without_the_answer(the_toys_finished_model()), the_toys_fills()
    )

    assert "Refund_answer(p) ==" not in found.files[CHECKOUT]
    assert found.problems == {
        ("spec-invalid", CHECKOUT_FILL),
        ("spec-invalid", BOOKSHOP_FILL),
    }
