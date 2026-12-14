"""The form of a port definition on the toy: no two items of one direction have one type (rulings
R39, point 2).

On the toy's first real run (2026-11-29) the structure pass wrote Billing's port as one scalar
item for each argument of the call, two of them `String`; the behavior pass accepted them by type,
and the specification's generator could follow none of the three accepts, so it specified
nothing. The toy's model, as the script leaves each pass, is held to the exact checks with the
real OpenSysML tool reading its facts: it has no `items-share-a-type` under any pass's duties;
with Billing's port written as the run wrote it, the structure pass refuses it, at the port
definition, in Billing's file.
"""

import pytest
from mage_infra.testing.toy_derivation import BILLING_AMOUNT_IN
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    held_in,
    the_toys_finished_model,
    the_toys_model,
)
from mage_modeling.stages import RECIPE

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

CODE = "items-share-a-type"
BILLING_FILE = "Bookshop/Billing.sysml"
INVOICE_OUT = "        out item invoice : Invoice;\n"
THE_RUNS_ITEMS = (
    "        in item orderId : ScalarValues::String;\n"
    "        in item total : ScalarValues::Real;\n"
    "        in item currency : ScalarValues::String;\n" + INVOICE_OUT
)


def the_runs_port(model: Model) -> Model:
    """The toy's model with Billing's port as the run wrote it: the toy's one item coming in (the
    amount) replaced by one scalar item for each argument of the call."""
    return edited(model, BILLING_FILE, BILLING_AMOUNT_IN, THE_RUNS_ITEMS)


@pytest.mark.parametrize("pass_name", [one.name for one in RECIPE.passes])
async def test_the_toys_finished_model_has_no_items_of_one_type(toy: Toy, pass_name: str) -> None:
    found = await toy.problems(the_toys_finished_model(), toy.graph, held=held_in(pass_name))

    assert [where for code, where in found if code == CODE] == []


async def test_the_runs_port_is_refused_by_the_structure_pass(toy: Toy) -> None:
    model = the_runs_port(the_toys_model())

    found = await toy.problems(model, toy.graph, held=held_in("structure"))

    assert found == [(CODE, "Billing::InvoicePort")]


async def test_the_runs_port_with_one_request_item_passes(toy: Toy) -> None:
    model = edited(
        the_toys_model(),
        BILLING_FILE,
        "    port def InvoicePort {\n",
        "    item def InvoiceRequest {\n"
        "        doc /* The paid order's details billing is asked to invoice, in one call. */\n"
        "        attribute orderId : ScalarValues::String;\n"
        "        attribute total : ScalarValues::Real;\n"
        "        attribute currency : ScalarValues::String;\n"
        "    }\n\n"
        "    port def InvoicePort {\n",
    )
    model = edited(
        model,
        BILLING_FILE,
        BILLING_AMOUNT_IN,
        "        in item request : InvoiceRequest;\n" + INVOICE_OUT,
    )

    assert await toy.problems(model, toy.graph, held=held_in("structure")) == []


async def test_the_runs_port_as_the_structure_pass_published_it_is_not_a_later_turns(
    toy: Toy,
) -> None:
    # A model published before the rule (rulings R30, R34): a later turn cannot change the port
    # definition, so it is not sent back for it.
    published = the_runs_port(the_toys_model())
    model = the_runs_port(the_toys_finished_model())

    found = await toy.problems(model, toy.graph, held=held_in("behavior"), published=published)

    assert [where for code, where in found if code == CODE] == []


async def test_the_runs_port_written_by_a_later_turn_is_refused(toy: Toy) -> None:
    model = the_runs_port(the_toys_finished_model())

    found = await toy.problems(
        model, toy.graph, held=held_in("behavior"), published=the_toys_model()
    )

    assert (CODE, "Billing::InvoicePort") in found
