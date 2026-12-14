"""Performs written by code, on the toy (taming the turns, 3.8).

The toy's models are read by the real OpenSysML tool; each test takes the perform out of a copy
of the finished model, and the scaffold's edits, written by the real tool, give back the performs
the toy has and a model the exact checks find as clean as the toy's own.
"""

import re
from collections.abc import Mapping

import pytest
from mage_core.sysml import AddPerform, ModelEdit, SysmlDocument
from mage_infra.testing.toy_model import Model, Toy, held_in, the_toys_finished_model
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.performs import performs_scaffold

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

BOOKSHOP = PartRef("Bookshop", "Bookshop.sysml", True)
BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", False)

PERFORM = re.compile(r"^ *perform action \w+ : \w+ \{.*?^ *\}\n", re.DOTALL | re.MULTILINE)


def documents(files: Mapping[str, str]) -> list[SysmlDocument]:
    return [SysmlDocument(path, files[path]) for path in sorted(files)]


def without_performs(files: Mapping[str, str], file: str) -> Model:
    """A copy of `files` whose `file` performs nothing."""
    assert PERFORM.search(files[file]), f"{file} performs nothing to take out"
    return {**files, file: PERFORM.sub("", files[file])}


async def scaffold(toy: Toy, files: Mapping[str, str], part: PartRef) -> tuple[ModelEdit, ...]:
    docs = documents(files)
    return performs_scaffold(
        ScaffoldInput(
            part=part,
            facts=await toy.tool.facts(docs),
            documents=tuple(docs),
            tests=frozenset(),
            own_tests=None,
            pairs=None,
            result={},
        )
    )


async def restored_from(toy: Toy, whole: Model, bare: Model, part: PartRef) -> Model:
    """`bare` with the performs the scaffold writes at `part`, written by the real tool."""
    edits = await scaffold(toy, bare, part)
    assert edits
    return {d.path: d.text for d in await toy.tool.edit(documents(bare), edits)}


async def test_the_toys_finished_model_gets_no_edit_at_any_part(toy: Toy) -> None:
    model = the_toys_finished_model()

    for part in (BOOKSHOP, BILLING, PAYMENTS, GATEWAY):
        assert await scaffold(toy, model, part) == (), part.path


@pytest.mark.parametrize("part", [BILLING, PAYMENTS, GATEWAY])
async def test_a_parts_performs_are_written_back_when_taken_out(toy: Toy, part: PartRef) -> None:
    whole = the_toys_finished_model()
    bare = without_performs(whole, part.file)
    facts_whole = await toy.tool.facts(documents(whole))
    assert len(facts_whole.performs) == 4

    restored = await restored_from(toy, whole, bare, part)

    facts = await toy.tool.facts(documents(restored))
    assert facts.performs == facts_whole.performs
    held = held_in("requirements")
    assert await toy.problems(restored, toy.graph, held=held) == await toy.problems(
        whole, toy.graph, held=held
    )


async def test_an_unperformed_action_is_sent_back_by_the_checks_and_written_by_the_scaffold(
    toy: Toy,
) -> None:
    bare = without_performs(the_toys_finished_model(), BILLING.file)
    held = held_in("requirements")

    assert ("action-unperformed", "Billing::IssueInvoice") in await toy.problems(
        bare, toy.graph, held=held
    )
    (edit,) = await scaffold(toy, bare, BILLING)
    assert edit == AddPerform(
        BILLING.file,
        "Billing::Billing",
        "issueInvoice",
        "IssueInvoice",
        (("invoices", "Billing::invoices"),),
    )


async def test_payments_two_actions_go_to_checkout_and_none_to_payments(toy: Toy) -> None:
    bare = without_performs(the_toys_finished_model(), PAYMENTS.file)

    edits = await scaffold(toy, bare, PAYMENTS)

    assert [(e.owner, e.name) for e in edits if isinstance(e, AddPerform)] == [
        ("Payments::Checkout", "chargeOrder"),
        ("Payments::Checkout", "refund"),
    ]
