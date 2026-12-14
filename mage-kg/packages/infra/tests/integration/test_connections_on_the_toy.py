"""Connections on the toy: a connection has a name and joins the port that uses to the port that
offers (taming the turns, g1.15).

The toy's structure model is held to the exact checks of the whole model by the real OpenSysML
tool. Each test alters a copy in the test.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

BOOKSHOP_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
INVOICING = "connection invoicing connect payments.invoices to billing.invoices;"
CHARGING = "connection charging connect checkout.gateway to gateway.charges;"
CHECKOUTS_PORT = "port gateway : ~Gateway::ChargePort;"


def model_with(file: str, old: str, new: str) -> Model:
    return edited(the_toys_model(), file, old, new)


async def test_the_toys_connections_are_named_and_conjugated(toy: Toy) -> None:
    model = the_toys_model()

    assert INVOICING in model[BOOKSHOP_FILE]
    assert CHARGING in model[PAYMENTS_FILE]
    assert await toy.problems(model, toy.graph) == []


async def test_invoicing_from_the_offering_port_to_the_using_one_is_refused(toy: Toy) -> None:
    model = model_with(
        BOOKSHOP_FILE,
        INVOICING,
        "connection invoicing connect billing.invoices to payments.invoices;",
    )

    assert await toy.problems(model, toy.graph) == [
        ("connection-unconjugated", "Bookshop::Bookshop::invoicing")
    ]


async def test_an_unnamed_charging_connection_is_refused_at_its_positional_name(toy: Toy) -> None:
    model = model_with(PAYMENTS_FILE, CHARGING, "connect checkout.gateway to gateway.charges;")

    found = await toy.problems(model, toy.graph)

    assert [code for code, _ in found] == ["connection-unnamed"]
    assert found[0][1].startswith("Payments::Payments::@")


async def test_checkouts_port_retyped_without_the_conjugate_is_refused(toy: Toy) -> None:
    model = model_with(PAYMENTS_FILE, CHECKOUTS_PORT, "port gateway : Gateway::ChargePort;")

    assert await toy.problems(model, toy.graph) == [
        ("connection-unconjugated", "Payments::Payments::charging")
    ]


async def test_the_alteration_undone_the_code_is_gone(toy: Toy) -> None:
    altered = model_with(PAYMENTS_FILE, CHECKOUTS_PORT, "port gateway : Gateway::ChargePort;")
    restored = edited(altered, PAYMENTS_FILE, "port gateway : Gateway::ChargePort;", CHECKOUTS_PORT)

    assert await toy.problems(restored, toy.graph) == []
