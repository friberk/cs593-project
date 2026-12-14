"""Performs written by code (taming the turns, 3.8): each action definition no part performs gets
its `perform` on the one part definition of its file that has a port for every port the action
takes. Where more than one definition qualifies, or none, nothing is written and the agent
decides. A part with pieces is a candidate like any other (rulings R40): the perform lies where
the code receives the request; where the part and a piece both qualify, the agent decides.

The facts are read from SysML text by the fake tool; the real tool's reading of the toy is held in
`packages/infra/tests/integration/test_performs_scaffold_on_the_toy.py`."""

from collections.abc import Mapping

from mage_core.sysml import AddPerform, ModelEdit, SysmlDocument
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.performs import perform_problems
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.performs import performs_scaffold

BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
BOOKSHOP = PartRef("Bookshop", "Bookshop.sysml", True)
NAMELESS = PartRef("", "", True)


async def test_a_perform_avoids_a_reserved_name_and_its_taken_suffix() -> None:
    docs = (
        SysmlDocument(
            BILLING.file,
            """
        package Billing {
            action def Action;
            part def Billing { part action2; }
        }
    """,
        ),
    )
    facts = await FakeSysmlTool().facts(docs)
    given = ScaffoldInput(BILLING, facts, docs, frozenset(), None, None, {})

    assert performs_scaffold(given) == (
        AddPerform(BILLING.file, "Billing::Billing", "action3", "Action", ()),
    )


BILLING_FILE = """\
package Billing {
    port def InvoicePort;
    action def IssueInvoice {
        in port invoices : InvoicePort;
    }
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
    action def ChargeOrder {
        in port paymentRequests : PaymentRequestsPort;
        in port gateway : ~Gateway::ChargePort;
        in port invoices : ~Billing::InvoicePort;
    }
    action def Refund {
        in port paymentRequests : PaymentRequestsPort;
        in port gateway : ~Gateway::ChargePort;
    }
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
    }
}
"""

BOOKSHOP_FILE = """\
package Bookshop {
    part def Bookshop {
        part billing : Billing::Billing;
        part payments : Payments::Payments;
    }
}
"""

ISSUE = (
    "        perform action issueInvoice : IssueInvoice { in port invoices = Billing::invoices; }\n"
)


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


def documents(files: Mapping[str, str]) -> tuple[SysmlDocument, ...]:
    return tuple(SysmlDocument(path, files[path]) for path in sorted(files))


async def given(files: Mapping[str, str], part: PartRef) -> ScaffoldInput:
    tool = FakeSysmlTool()
    docs = documents(files)
    assert await tool.check(docs) == (), "the model is valid"
    return ScaffoldInput(
        part=part,
        facts=await tool.facts(docs),
        documents=docs,
        tests=frozenset(),
        own_tests=None,
        pairs=None,
        result={},
    )


async def scaffold(files: Mapping[str, str], part: PartRef) -> tuple[ModelEdit, ...]:
    return performs_scaffold(await given(files, part))


async def test_billings_action_gets_its_perform_bound_to_billings_port() -> None:
    assert await scaffold(the_model(), BILLING) == (
        AddPerform(
            "Bookshop/Billing.sysml",
            "Billing::Billing",
            "issueInvoice",
            "IssueInvoice",
            (("invoices", "Billing::invoices"),),
        ),
    )


async def test_the_written_perform_is_read_back_and_clears_the_unperformed_action() -> None:
    files = the_model()
    tool = FakeSysmlTool()
    edits = await scaffold(files, BILLING)

    edited = await tool.edit(documents(files), edits)

    facts = await tool.facts(edited)
    (perform,) = facts.performs
    assert perform.performer == "Billing::Billing"
    assert perform.action == "Billing::IssueInvoice"
    assert perform.bindings == (("invoices", "Billing::Billing::invoices"),)
    assert [p.code for p in perform_problems(facts) if p.where.startswith("Billing")] == []
    assert any(
        p.code == "action-unperformed" for p in perform_problems(await tool.facts(documents(files)))
    )


async def test_both_of_payments_actions_go_to_checkout_never_to_payments() -> None:
    edits = await scaffold(the_model(), PAYMENTS)

    assert edits == (
        AddPerform(
            "Bookshop/Payments.sysml",
            "Payments::Checkout",
            "chargeOrder",
            "ChargeOrder",
            (
                ("gateway", "Checkout::gateway"),
                ("invoices", "Checkout::invoices"),
                ("paymentRequests", "Checkout::paymentRequests"),
            ),
        ),
        AddPerform(
            "Bookshop/Payments.sysml",
            "Payments::Checkout",
            "refund",
            "Refund",
            (("gateway", "Checkout::gateway"), ("paymentRequests", "Checkout::paymentRequests")),
        ),
    )


async def test_an_action_a_perform_names_already_gets_none() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "        port invoices : InvoicePort;\n    }\n}",
        "        port invoices : InvoicePort;\n" + ISSUE + "    }\n}",
    )

    assert await scaffold(files, BILLING) == ()


async def test_two_definitions_with_a_port_for_each_of_the_actions_give_none() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "    part def Billing {",
        "    part def Archive {\n        port invoices : InvoicePort;\n    }\n"
        "    part def Billing {",
    )

    assert await scaffold(files, BILLING) == ()


async def test_a_definition_that_lacks_a_port_the_action_takes_is_no_candidate() -> None:
    files = changed(
        the_model(),
        "Bookshop/Payments.sysml",
        "        port gateway : ~Gateway::ChargePort;\n        port invoices",
        "        port invoices",
    )

    assert await scaffold(files, PAYMENTS) == ()


async def test_a_port_of_the_wrong_direction_of_conjugation_is_no_match() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "        port invoices : InvoicePort;\n    }\n}",
        "        port invoices : ~InvoicePort;\n    }\n}",
    )

    assert await scaffold(files, BILLING) == ()


async def test_two_ports_of_one_typing_give_no_perform() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "        port invoices : InvoicePort;\n    }\n}",
        "        port invoices : InvoicePort;\n        port archive : InvoicePort;\n    }\n}",
    )

    assert await scaffold(files, BILLING) == ()


async def test_two_ports_the_action_takes_of_one_typing_need_two_ports_to_bind() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "        in port invoices : InvoicePort;\n",
        "        in port invoices : InvoicePort;\n        in port copies : InvoicePort;\n",
    )

    assert await scaffold(files, BILLING) == ()


async def test_an_action_that_takes_no_port_goes_to_the_one_definition_of_its_file() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "        in port invoices : InvoicePort;\n",
        "",
    )

    assert await scaffold(files, BILLING) == (
        AddPerform(
            "Bookshop/Billing.sysml", "Billing::Billing", "issueInvoice", "IssueInvoice", ()
        ),
    )


async def test_a_part_with_pieces_that_is_the_one_candidate_is_given_the_perform() -> None:
    one_definition = """\
package Payments {
    port def PaymentRequestsPort;
    action def Refund {
        in port paymentRequests : PaymentRequestsPort;
    }
    part def Payments {
        port paymentRequests : PaymentRequestsPort;
        part gateway : Gateway::Gateway;
    }
}
"""
    files = {**the_model(), "Bookshop/Payments.sysml": one_definition}

    assert await scaffold(files, PAYMENTS) == (
        AddPerform(
            "Bookshop/Payments.sysml",
            "Payments::Payments",
            "refund",
            "Refund",
            (("paymentRequests", "Payments::paymentRequests"),),
        ),
    )


async def test_a_part_with_pieces_and_a_piece_that_both_qualify_get_none() -> None:
    # the part's port and its piece's are typed alike: which receives the request is the agent's
    both = """\
package Payments {
    port def PaymentRequestsPort;
    action def Refund {
        in port paymentRequests : PaymentRequestsPort;
    }
    part def Checkout {
        port paymentRequests : PaymentRequestsPort;
    }
    part def Payments {
        port paymentRequests : PaymentRequestsPort;
        part checkout : Checkout;
    }
}
"""
    files = {**the_model(), "Bookshop/Payments.sysml": both}

    assert await scaffold(files, PAYMENTS) == ()


async def test_an_action_of_the_context_package_gets_none() -> None:
    files = {
        **the_model(),
        "Bookshop.sysml": BOOKSHOP_FILE
        + "package BookshopContext {\n    action def Wait;\n    part def Customer;\n}\n",
    }

    assert await scaffold(files, BOOKSHOP) == ()


async def test_the_nameless_root_gets_none() -> None:
    assert await scaffold(the_model(), NAMELESS) == ()


async def test_two_actions_of_one_short_name_get_two_perform_names() -> None:
    files = changed(
        the_model(),
        "Bookshop/Billing.sysml",
        "    part def Billing {",
        "    part def Billing {\n        port other : InvoicePort2;",
    )
    files = changed(
        files,
        "Bookshop/Billing.sysml",
        "    port def InvoicePort;\n",
        "    port def InvoicePort;\n    port def InvoicePort2;\n",
    )
    files = changed(
        files,
        "Bookshop/Billing.sysml",
        "        port invoices : InvoicePort;\n    }\n}",
        "        port invoices : InvoicePort;\n    }\n}\n"
        "package Billing2 {\n    action def IssueInvoice {\n"
        "        in port other : Billing::InvoicePort2;\n    }\n}\n",
    )

    edits = await scaffold(files, BILLING)

    assert [(e.name, e.action) for e in edits if isinstance(e, AddPerform)] == [
        ("issueInvoice", "IssueInvoice"),
        ("issueInvoice2", "Billing2::IssueInvoice"),
    ]
