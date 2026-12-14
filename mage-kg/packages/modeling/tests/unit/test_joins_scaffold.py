"""Binds and connections written by code (taming the turns, 3.7): a `bind` where a piece's port
has exactly one port of its part to reach, and a named connection where a related pair's using
port has exactly one offering port. Anything else is left to the agent.

The facts are read from SysML text by the fake tool; the real tool's reading of the toy is held
in `packages/infra/tests/integration/test_joins_scaffold_on_the_toy.py`."""

from collections.abc import Mapping

from mage_core.runfiles import PairRelations
from mage_core.sysml import AddBind, AddConnection, ModelEdit, SysmlDocument
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.joins import joins_scaffold
from mage_modeling.ties import PartPairs

BOOKSHOP = PartRef("Bookshop", "Bookshop.sysml", True)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
NAMELESS = PartRef("", "", True)

BILLING_FILE = """\
package Billing {
    port def InvoicePort;
    part def Billing {
        port invoices : InvoicePort;
    }
}
"""

GATEWAY_FILE = """\
package Gateway {
    port def ChargePort;
    part def Gateway {
        port charges : ChargePort;
    }
}
"""

PAYMENTS_FILE = """\
package Payments {
    port def PaymentRequestsPort;
    part def Checkout {
        port gateway : ~Gateway::ChargePort;
        port invoices : ~Billing::InvoicePort;
        port paymentRequests : PaymentRequestsPort;
    }
    part def Payments {
        port invoices : ~Billing::InvoicePort;
        port paymentRequests : PaymentRequestsPort;
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
        connection charging connect checkout.gateway to gateway.charges;
        bind checkout.paymentRequests = paymentRequests;
        bind checkout.invoices = invoices;
    }
}
"""

BOOKSHOP_FILE = """\
package Bookshop {
    part def Bookshop {
        part billing : Billing::Billing;
        part payments : Payments::Payments;
        port paymentRequests : Payments::PaymentRequestsPort;
        connection invoicing connect payments.invoices to billing.invoices;
        bind payments.paymentRequests = paymentRequests;
    }
}
"""

INVOICES_BIND = "        bind checkout.invoices = invoices;\n"
INVOICING = "        connection invoicing connect payments.invoices to billing.invoices;\n"


def the_model() -> dict[str, str]:
    return {
        MAGE_FILE: MAGE_SYSML,
        "Bookshop.sysml": BOOKSHOP_FILE,
        "Bookshop/Billing.sysml": BILLING_FILE,
        "Bookshop/Payments.sysml": PAYMENTS_FILE,
        "Bookshop/Payments/Gateway.sysml": GATEWAY_FILE,
    }


def changed(files: Mapping[str, str], file: str, old: str, new: str = "") -> dict[str, str]:
    assert files[file].count(old) == 1, f"{old!r} is not once in {file}"
    return {**files, file: files[file].replace(old, new)}


def related(one: str, other: str) -> PairRelations:
    return PairRelations(min(one, other), max(one, other), (("calls", 3),), ())


PAYMENTS_PAIRS = PartPairs(
    "Payments::Payments",
    ("Gateway::Gateway", "Payments::Checkout"),
    (related("Gateway::Gateway", "Payments::Checkout"),),
)
BOOKSHOP_PAIRS = PartPairs(
    "Bookshop::Bookshop",
    ("Billing::Billing", "Payments::Payments"),
    (related("Billing::Billing", "Payments::Payments"),),
)


def documents(files: Mapping[str, str]) -> tuple[SysmlDocument, ...]:
    return tuple(SysmlDocument(path, files[path]) for path in sorted(files))


async def given(
    files: Mapping[str, str], part: PartRef, pairs: tuple[PartPairs, ...] | None
) -> ScaffoldInput:
    tool = FakeSysmlTool()
    docs = documents(files)
    assert await tool.check(docs) == (), "the model is valid"
    return ScaffoldInput(
        part=part,
        facts=await tool.facts(docs),
        documents=docs,
        tests=frozenset(),
        own_tests=None,
        pairs=pairs,
        result={},
    )


async def scaffold_of_payments(files: Mapping[str, str]) -> tuple[ModelEdit, ...]:
    return joins_scaffold(await given(files, PAYMENTS, (PAYMENTS_PAIRS,)))


async def scaffold_of_bookshop(
    files: Mapping[str, str], pairs: PartPairs = BOOKSHOP_PAIRS
) -> tuple[ModelEdit, ...]:
    return joins_scaffold(await given(files, BOOKSHOP, (pairs,)))


# --- binds ----------------------------------------------------------------------------------


async def test_a_model_with_every_bind_and_connection_gets_no_edit() -> None:
    files = the_model()

    assert await scaffold_of_payments(files) == ()
    assert await scaffold_of_bookshop(files) == ()


async def test_the_missing_bind_of_checkouts_invoices_is_written() -> None:
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)

    assert await scaffold_of_payments(files) == (
        AddBind("Bookshop/Payments.sysml", "Payments::Payments", "checkout.invoices", "invoices"),
    )


async def test_the_written_bind_is_read_back_as_the_one_taken_out() -> None:
    whole = the_model()
    files = changed(whole, "Bookshop/Payments.sysml", INVOICES_BIND)
    tool = FakeSysmlTool()

    edited = await tool.edit(documents(files), await scaffold_of_payments(files))

    assert set((await tool.facts(edited)).binds) == set((await tool.facts(documents(whole))).binds)


async def test_both_missing_binds_of_payments_are_written_in_the_order_of_their_ports() -> None:
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)
    files = changed(
        files,
        "Bookshop/Payments.sysml",
        "        bind checkout.paymentRequests = paymentRequests;\n",
    )

    assert await scaffold_of_payments(files) == (
        AddBind("Bookshop/Payments.sysml", "Payments::Payments", "checkout.invoices", "invoices"),
        AddBind(
            "Bookshop/Payments.sysml",
            "Payments::Payments",
            "checkout.paymentRequests",
            "paymentRequests",
        ),
    )


async def test_the_systems_missing_bind_to_its_own_port_is_written() -> None:
    files = changed(
        the_model(), "Bookshop.sysml", "        bind payments.paymentRequests = paymentRequests;\n"
    )

    assert await scaffold_of_bookshop(files) == (
        AddBind(
            "Bookshop.sysml", "Bookshop::Bookshop", "payments.paymentRequests", "paymentRequests"
        ),
    )


async def test_two_candidate_ports_of_one_definition_give_no_bind() -> None:
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)
    files = changed(
        files,
        "Bookshop/Payments.sysml",
        "        port paymentRequests : PaymentRequestsPort;\n    }\n    part def Payments",
        "        port paymentRequests : PaymentRequestsPort;\n"
        "        port invoicesAgain : ~Billing::InvoicePort;\n    }\n    part def Payments",
    )

    assert await scaffold_of_payments(files) == ()


async def test_two_outer_ports_of_one_definition_give_no_bind() -> None:
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)
    files = changed(
        files,
        "Bookshop/Payments.sysml",
        "        port paymentRequests : PaymentRequestsPort;\n        part checkout",
        "        port paymentRequests : PaymentRequestsPort;\n"
        "        port moreInvoices : ~Billing::InvoicePort;\n        part checkout",
    )

    assert await scaffold_of_payments(files) == ()


async def test_a_port_of_the_other_direction_is_no_candidate_for_a_bind() -> None:
    # Payments' own port is the conjugate, so Checkout's port must be too
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)
    files = changed(
        files,
        "Bookshop/Payments.sysml",
        "        port invoices : ~Billing::InvoicePort;\n        port paymentRequests : "
        "PaymentRequestsPort;\n    }\n    part def Payments",
        "        port invoices : Billing::InvoicePort;\n        port paymentRequests : "
        "PaymentRequestsPort;\n    }\n    part def Payments",
    )

    assert await scaffold_of_payments(files) == ()


async def test_a_port_already_joined_is_not_bound() -> None:
    # Checkout's gateway is joined by `charging`; a port of Payments of the same typing stays open
    files = changed(
        the_model(),
        "Bookshop/Payments.sysml",
        "        port paymentRequests : PaymentRequestsPort;\n        part checkout",
        "        port paymentRequests : PaymentRequestsPort;\n"
        "        port provider : ~Gateway::ChargePort;\n        part checkout",
    )

    assert await scaffold_of_payments(files) == ()


async def test_an_outer_port_already_bound_is_not_bound_again() -> None:
    # Payments' own invoices is bound to Checkout already; a second piece's port of the same
    # typing has no port of Payments left to reach
    files = changed(
        the_model(),
        "Bookshop/Payments.sysml",
        "        port gateway : ~Gateway::ChargePort;\n        port invoices",
        "        port gateway : ~Gateway::ChargePort;\n"
        "        port refunds : ~Billing::InvoicePort;\n        port invoices",
    )

    assert await scaffold_of_payments(files) == ()


async def test_a_piece_used_twice_gives_no_bind_of_its_ports() -> None:
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)
    files = changed(
        files,
        "Bookshop/Payments.sysml",
        "        part checkout : Checkout;\n",
        "        part checkout : Checkout;\n        part spareCheckout : Checkout;\n",
    )

    assert await scaffold_of_payments(files) == ()


async def test_a_piece_used_twice_keeps_another_pieces_port_of_the_same_typing_unbound() -> None:
    # Gateway's refunds is the one open port of its typing that the facts can tell apart, but
    # either Checkout's invoices may be the one that Payments' port waits for
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)
    files = changed(
        files,
        "Bookshop/Payments.sysml",
        "        part checkout : Checkout;\n",
        "        part checkout : Checkout;\n        part spareCheckout : Checkout;\n",
    )
    files = changed(
        files,
        "Bookshop/Payments/Gateway.sysml",
        "        port charges : ChargePort;\n",
        "        port charges : ChargePort;\n        port refunds : ~Billing::InvoicePort;\n",
    )

    assert await scaffold_of_payments(files) == ()


# --- connections ----------------------------------------------------------------------------


async def test_the_systems_missing_connection_is_written_and_named_after_the_using_port() -> None:
    files = changed(the_model(), "Bookshop.sysml", INVOICING)

    assert await scaffold_of_bookshop(files) == (
        AddConnection(
            "Bookshop.sysml",
            "Bookshop::Bookshop",
            "paymentsInvoices",
            "payments.invoices",
            "billing.invoices",
        ),
    )


async def test_the_written_connection_is_read_back_between_the_same_ports() -> None:
    files = changed(the_model(), "Bookshop.sysml", INVOICING)
    tool = FakeSysmlTool()

    edited = await tool.edit(documents(files), await scaffold_of_bookshop(files))

    assert [(j.qualified_name, j.ports) for j in (await tool.facts(edited)).joinings] == [
        (
            "Bookshop::Bookshop::paymentsInvoices",
            ("Payments::Payments::invoices", "Billing::Billing::invoices"),
        ),
        (
            "Payments::Payments::charging",
            ("Payments::Checkout::gateway", "Gateway::Gateway::charges"),
        ),
    ]


async def test_a_taken_name_gives_the_connection_the_next_free_one() -> None:
    files = changed(
        the_model(),
        "Bookshop.sysml",
        INVOICING,
        "        attribute paymentsInvoices : ScalarValues::Integer;\n",
    )

    edits = await scaffold_of_bookshop(files)

    assert [edit.name for edit in edits if isinstance(edit, AddConnection)] == ["paymentsInvoices2"]


async def test_two_connections_of_one_batch_whose_names_would_be_alike_are_named_apart() -> None:
    # usage `x` with port `yZ`, and usage `xY` with port `z`, would both be `xYZ`
    files = {
        MAGE_FILE: MAGE_SYSML,
        "Bookshop.sysml": (
            "package Bookshop {\n    part def Bookshop {\n"
            "        part x : Lib::Px;\n        part q1 : Lib::Q1;\n"
            "        part xY : Lib::Py;\n        part q2 : Lib::Q2;\n    }\n}\n"
            "package Lib {\n    port def D1;\n    port def D2;\n"
            "    part def Px { port yZ : ~D1; }\n    part def Q1 { port o : D1; }\n"
            "    part def Py { port z : ~D2; }\n    part def Q2 { port o : D2; }\n}\n"
        ),
    }
    pairs = PartPairs(
        "Bookshop::Bookshop",
        ("Lib::Px", "Lib::Py", "Lib::Q1", "Lib::Q2"),
        (related("Lib::Px", "Lib::Q1"), related("Lib::Py", "Lib::Q2")),
    )

    edits = await scaffold_of_bookshop(files, pairs)

    names = [edit.name for edit in edits if isinstance(edit, AddConnection)]
    assert sorted(names) == ["xYZ", "xYZ2"]


async def test_a_pair_a_joining_already_joins_gets_no_connection() -> None:
    # `invoicing` joins the pair; a second port that uses Billing's does not get one more
    files = changed(
        the_model(),
        "Bookshop/Payments.sysml",
        "        port invoices : ~Billing::InvoicePort;\n        port paymentRequests : "
        "PaymentRequestsPort;\n        part checkout",
        "        port invoices : ~Billing::InvoicePort;\n        port refunds : "
        "~Billing::InvoicePort;\n        port paymentRequests : PaymentRequestsPort;\n"
        "        part checkout",
    )

    assert [e for e in await scaffold_of_bookshop(files) if isinstance(e, AddConnection)] == []


async def test_a_pair_stated_as_not_connected_gets_no_connection() -> None:
    files = changed(
        the_model(),
        "Bookshop.sysml",
        INVOICING,
        '        @Mage::NotConnected { one = "Payments"; other = "Billing"; '
        'reason = "waits for Billing to add the port invoices"; }\n',
    )

    assert await scaffold_of_bookshop(files) == ()


async def test_a_using_port_already_bound_gets_no_connection() -> None:
    # payments.invoices reaches the outside through the system's own port, not billing
    files = changed(
        the_model(),
        "Bookshop.sysml",
        INVOICING,
        "        port invoices : ~Billing::InvoicePort;\n"
        "        bind payments.invoices = invoices;\n",
    )

    assert await scaffold_of_bookshop(files) == ()


async def test_two_offering_ports_give_no_connection() -> None:
    files = changed(the_model(), "Bookshop.sysml", INVOICING)
    files = changed(
        files,
        "Bookshop/Billing.sysml",
        "        port invoices : InvoicePort;\n",
        "        port invoices : InvoicePort;\n        port copies : InvoicePort;\n",
    )

    assert await scaffold_of_bookshop(files) == ()


async def test_an_unrelated_pair_gets_no_connection() -> None:
    files = changed(the_model(), "Bookshop.sysml", INVOICING)
    unrelated = PartPairs("Bookshop::Bookshop", BOOKSHOP_PAIRS.pieces, ())

    assert await scaffold_of_bookshop(files, unrelated) == ()


async def test_a_port_that_would_be_both_bound_and_connected_gets_neither() -> None:
    # the system also has a port of the using typing: payments.invoices could be bound to it or
    # connected to billing.invoices, and only the agent can tell which
    files = changed(
        the_model(),
        "Bookshop.sysml",
        INVOICING,
        "        port invoices : ~Billing::InvoicePort;\n",
    )

    assert await scaffold_of_bookshop(files) == ()


# --- when it does not run --------------------------------------------------------------------


async def test_a_turn_without_pairs_gets_no_edit() -> None:
    files = changed(the_model(), "Bookshop/Payments.sysml", INVOICES_BIND)

    assert joins_scaffold(await given(files, PAYMENTS, None)) == ()


async def test_the_nameless_root_gets_no_edit() -> None:
    files = changed(the_model(), "Bookshop.sysml", INVOICING)

    assert joins_scaffold(await given(files, NAMELESS, ())) == ()
