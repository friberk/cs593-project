"""What the specification's generator cannot follow is refused where the agent can still change it
(rulings R39, point 1), on the toy.

The toy's finished model is held to the exact checks with the real OpenSysML tool reading its
facts: under every pass's duties it has none of the codes that stand for a reason of the
generator's. Each copy altered by hand in the test is one the behavior pass could write: its code
is among the problems, and, where the generator cannot follow it, `not_specified` names Billing
(where it can, it would follow the wrong elements, or a type the port does not carry).
"""

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    held_in,
    the_toys_finished_model,
    the_toys_model,
)
from mage_modeling.specs.generate import not_specified
from mage_modeling.stages import RECIPE

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

CODES = frozenset({"items-share-a-type", "send-not-an-item", "perform-untyped", "perform-misbound"})
BILLING_FILE = "Bookshop/Billing.sysml"
BILLING = "Billing::Billing"
LAST = RECIPE.passes[-1].name


def billing_edited(old: str, new: str, model: Model | None = None) -> Model:
    return edited(model or the_toys_finished_model(), BILLING_FILE, old, new)


UNTYPED = ("perform action issueInvoice : IssueInvoice {", "perform action issueInvoice {")
CONJUGATED = ("    port invoices : InvoicePort;", "    port invoices : ~InvoicePort;")


def with_a_receipt_sent() -> Model:
    model = billing_edited(
        "    port def InvoicePort {",
        "    item def Receipt {\n"
        "        doc /* A receipt of a paid order. */\n"
        "    }\n\n"
        "    port def InvoicePort {",
    )
    return edited(
        model, BILLING_FILE, "send new Invoice(total = takeRequest.amount)", "send new Receipt()"
    )


async def codes_of_a_later_turn(toy: Toy, model: Model, published: Model) -> list[tuple[str, str]]:
    """The problems of the four codes in a turn of the last pass over `published`."""
    found = await toy.problems(model, toy.graph, held=held_in(LAST), published=published)
    return [(code, where) for code, where in found if code in CODES]


async def billing_is_not_specified(toy: Toy, model: Model) -> bool:
    documents = [SysmlDocument(path, model[path]) for path in sorted(model)]
    return bool(not_specified(BILLING, await toy.tool.facts(documents)))


@pytest.mark.parametrize("pass_name", [one.name for one in RECIPE.passes])
async def test_the_toys_finished_model_has_none_of_the_codes(toy: Toy, pass_name: str) -> None:
    found = await toy.problems(the_toys_finished_model(), toy.graph, held=held_in(pass_name))

    assert [(code, where) for code, where in found if code in CODES] == []


async def test_the_toys_finished_model_specifies_billing(toy: Toy) -> None:
    assert not await billing_is_not_specified(toy, the_toys_finished_model())


async def test_a_perform_of_no_action_definition_is_refused(toy: Toy) -> None:
    model = billing_edited(
        "perform action issueInvoice : IssueInvoice {", "perform action issueInvoice {"
    )

    found = await toy.problems(model, toy.graph, held=held_in(LAST))

    assert ("perform-untyped", "Billing::Billing::issueInvoice") in found
    assert await billing_is_not_specified(toy, model)


async def test_a_port_bound_as_the_conjugate_of_the_actions_is_refused(toy: Toy) -> None:
    model = billing_edited("    port invoices : InvoicePort;", "    port invoices : ~InvoicePort;")

    found = await toy.problems(model, toy.graph, held=held_in(LAST))

    # The generator reads the port's elements from the part's port: with one element each way it
    # takes the one there is, whatever its type, so it would specify Billing on the wrong items.
    assert ("perform-misbound", "Billing::Billing::issueInvoice") in found


async def test_a_send_of_a_new_item_the_port_does_not_send_is_refused(toy: Toy) -> None:
    model = with_a_receipt_sent()

    found = await toy.problems(model, toy.graph, held=held_in(LAST))

    assert ("send-not-an-item", "Billing::IssueInvoice::issue") in found


# --- what an earlier pass published is not a later turn's to fix (rulings R30, R34): published
# as it is, it is not judged; written or changed by the turn at hand, it is


async def test_an_untyped_perform_as_published_is_not_a_later_turns(toy: Toy) -> None:
    model = billing_edited(*UNTYPED)

    assert await codes_of_a_later_turn(toy, model, published=model) == []


async def test_an_untyped_perform_the_turn_wrote_is_refused(toy: Toy) -> None:
    found = await codes_of_a_later_turn(
        toy, billing_edited(*UNTYPED), published=the_toys_finished_model()
    )

    assert ("perform-untyped", "Billing::Billing::issueInvoice") in found


async def test_a_conjugate_binding_as_published_is_not_a_later_turns(toy: Toy) -> None:
    model = billing_edited(*CONJUGATED)

    assert await codes_of_a_later_turn(toy, model, published=model) == []


async def test_a_perform_the_turn_wrote_on_a_published_conjugate_port_is_refused(
    toy: Toy,
) -> None:
    # the structure pass published the port; the behavior turn binds the action to it
    published = billing_edited(*CONJUGATED, model=the_toys_model())

    found = await codes_of_a_later_turn(toy, billing_edited(*CONJUGATED), published=published)

    assert ("perform-misbound", "Billing::Billing::issueInvoice") in found


async def test_a_send_as_published_is_not_a_later_turns(toy: Toy) -> None:
    model = with_a_receipt_sent()

    assert await codes_of_a_later_turn(toy, model, published=model) == []


async def test_a_send_the_turn_wrote_is_refused(toy: Toy) -> None:
    found = await codes_of_a_later_turn(
        toy, with_a_receipt_sent(), published=the_toys_finished_model()
    )

    assert ("send-not-an-item", "Billing::IssueInvoice::issue") in found
