"""Binds and connections written by code, on the toy (taming the turns, 3.7).

The toy's models are read by the real OpenSysML tool and its pairs folded from its frozen graph,
as the runner does; each test takes a line out of a copy, and the scaffold's edits, written by the
real tool, give back a model the exact checks find as clean as the toy's own.
"""

from collections.abc import Mapping
from pathlib import Path

import pytest
from mage_core.sysml import AddBind, AddConnection, ModelEdit, SysmlDocument
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    held_in,
    the_toys_finished_model,
    the_toys_model,
)
from mage_modeling.derivation.part_graph import part_pairs
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.joins import joins_scaffold

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

BOOKSHOP = PartRef("Bookshop", "Bookshop.sysml", True)
BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
GATEWAY = PartRef("Bookshop/Payments/Gateway", "Bookshop/Payments/Gateway.sysml", False)

PAYMENTS_FILE = "Bookshop/Payments.sysml"
INVOICING = "        connection invoicing connect payments.invoices to billing.invoices;\n"
INVOICES_BIND = "        bind checkout.invoices = invoices;\n"
REQUESTS_BIND = "        bind checkout.paymentRequests = paymentRequests;\n"


def documents(files: Mapping[str, str]) -> list[SysmlDocument]:
    return [SysmlDocument(path, files[path]) for path in sorted(files)]


async def scaffold(
    toy: Toy, files: Mapping[str, str], part: PartRef, graph_file: Path | None = None
) -> tuple[ModelEdit, ...]:
    """The scaffold's edits at `part`, given the part's pairs as the runner gives a turn that
    ties its pieces."""
    docs = documents(files)
    facts = await toy.tool.facts(docs)
    name = part.path.rsplit("/", 1)[-1]
    pairs = await part_pairs(
        toy.run_files,
        facts,
        frozenset(files),
        toy.frozen(graph_file or toy.graph),
        only=f"{name}::{name}",
    )
    return joins_scaffold(
        ScaffoldInput(
            part=part,
            facts=facts,
            documents=tuple(docs),
            tests=frozenset(),
            own_tests=None,
            pairs=pairs,
            result={},
        )
    )


async def written(toy: Toy, files: Mapping[str, str], edits: tuple[ModelEdit, ...]) -> Model:
    return {d.path: d.text for d in await toy.tool.edit(documents(files), edits)}


async def test_the_toys_finished_model_gets_no_edit_at_any_part(toy: Toy) -> None:
    model = the_toys_finished_model()

    for part in (BOOKSHOP, BILLING, PAYMENTS, GATEWAY):
        assert await scaffold(toy, model, part) == (), part.path


async def test_payments_binds_are_written_back_when_taken_out(toy: Toy) -> None:
    whole = the_toys_finished_model()
    model = edited(
        edited(whole, PAYMENTS_FILE, INVOICES_BIND, ""), PAYMENTS_FILE, REQUESTS_BIND, ""
    )

    edits = await scaffold(toy, model, PAYMENTS)

    assert edits == (
        AddBind(PAYMENTS_FILE, "Payments::Payments", "checkout.invoices", "invoices"),
        AddBind(PAYMENTS_FILE, "Payments::Payments", "checkout.paymentRequests", "paymentRequests"),
    )
    restored = await written(toy, model, edits)
    assert set((await toy.tool.facts(documents(restored))).binds) == set(
        (await toy.tool.facts(documents(whole))).binds
    )
    held = held_in("requirements")
    assert await toy.problems(restored, toy.graph, held=held) == await toy.problems(
        whole, toy.graph, held=held
    )


async def test_the_roots_connection_is_written_back_when_taken_out(toy: Toy) -> None:
    model = edited(the_toys_model(), "Bookshop.sysml", INVOICING, "")

    edits = await scaffold(toy, model, BOOKSHOP)

    assert edits == (
        AddConnection(
            "Bookshop.sysml",
            "Bookshop::Bookshop",
            "paymentsInvoices",
            "payments.invoices",
            "billing.invoices",
        ),
    )
    restored = await written(toy, model, edits)
    assert (
        "connection paymentsInvoices connect payments.invoices to billing.invoices;"
        in (restored["Bookshop.sysml"])
    )
    assert await toy.problems(restored, toy.graph) == []


async def test_no_connection_is_written_for_a_pair_the_graph_does_not_relate(toy: Toy) -> None:
    model = edited(the_toys_model(), "Bookshop.sysml", INVOICING, "")

    assert await scaffold(toy, model, BOOKSHOP, toy.without_relations()) == ()
