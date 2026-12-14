"""The names a model file declares, read from its text the way the checks name elements: a SysML
file's qualified names, and a TLA+ module's operators, constants and variables. The SysML reading
is held to OpenSysML's own facts on the toy's finished model in
`packages/infra/tests/integration/test_declared_names_of_the_toy.py`."""

from mage_modeling.declared import declared_names, names_element

SYSML = """\
package Payments {
    doc /* A Refund { is not declared here } */
    item def OrderToPay {
        attribute total : Real;
    }
    action def ChargeOrder {
        @Mage::Realization { path = "services/payments/api.py"; }
        in port paymentRequests : PaymentRequestsPort;
        action takeOrder accept order : OrderToPay via paymentRequests;
        decide charged;
        action answer send takeOutcome.ok via paymentRequests; // a Refund { here neither
    }
    part def Checkout {
        perform action chargeOrder : ChargeOrder {
            in port paymentRequests = Checkout::paymentRequests;
        }
    }
    part def Payments {
        connection charging connect checkout.gateway to gateway.charges;
    }
}
"""

TLA = """\
---- MODULE TillFill ----
CONSTANTS Bound_Req,
    MaxCounter
VARIABLES counter, phase
\\* Refund == TRUE is only a comment
Paid == counter > 0
IssueInvoice_takeRequest_Effect(p, m) == phase' = "load"
====
"""


def test_a_sysml_file_declares_its_definitions_and_usages_by_qualified_name() -> None:
    names = declared_names("Payments.sysml", SYSML)

    assert {
        "Payments",
        "Payments::OrderToPay",
        "Payments::OrderToPay::total",
        "Payments::ChargeOrder",
        "Payments::ChargeOrder::paymentRequests",
        "Payments::ChargeOrder::takeOrder",
        "Payments::ChargeOrder::takeOrder::order",
        "Payments::ChargeOrder::charged",
        "Payments::ChargeOrder::answer",
        "Payments::Checkout",
        "Payments::Checkout::chargeOrder",
        "Payments::Checkout::chargeOrder::paymentRequests",
        "Payments::Payments::charging",
    } <= names
    assert not {name for name in names if "Refund" in name or "Realization" in name}


def test_a_tla_module_declares_its_operators_constants_and_variables() -> None:
    assert declared_names("TillFill.tla", TLA) == {
        "Bound_Req",
        "MaxCounter",
        "counter",
        "phase",
        "Paid",
        "IssueInvoice_takeRequest_Effect",
    }


def test_an_element_is_named_by_its_qualified_name_or_the_end_of_it() -> None:
    names = declared_names("Payments.sysml", SYSML)

    for element in (
        "Payments::ChargeOrder::takeOrder",
        "ChargeOrder::takeOrder",
        "takeOrder",
        "`ChargeOrder.takeOrder`",
    ):
        assert names_element(names, element), element
    for element in ("Refund", "Order", "ChargeOrder::Refund", "rgeOrder", ""):
        assert not names_element(names, element), element


def test_an_element_spelled_with_the_keyword_of_its_declaration_is_that_element() -> None:
    """toy-acp-smoke-1 (2026-12-05): a reviewer named `action requestCharge`, an action the file
    declares, and MAGE set the objection aside as naming no element of the file."""
    names = declared_names("Payments.sysml", SYSML)

    for element in (
        "action takeOrder",
        "decide charged",
        "in port paymentRequests : PaymentRequestsPort",
        "port paymentRequests",
        "attribute total : Real",
        "item def OrderToPay",
        "action def ChargeOrder",
        "part def Checkout",
        "perform action chargeOrder : ChargeOrder",
        "connection charging",
        "action ChargeOrder::takeOrder",
        "`action takeOrder`",
    ):
        assert names_element(names, element), element
    for element in (
        "action Refund",  # a name the file does not declare is still no element
        "part def Refund",
        "first takeOrder then charged;",  # a statement, not a declaration
        "action takeOrder accept order : OrderToPay via paymentRequests",
        "action",
        "takeOrder action",
    ):
        assert not names_element(names, element), element


def test_an_operator_is_named_with_or_without_its_parameters() -> None:
    names = declared_names("TillFill.tla", TLA)

    assert names_element(names, "IssueInvoice_takeRequest_Effect(p, m)")
    assert names_element(names, "Paid")
    assert not names_element(names, "Refund")


def test_a_file_of_another_kind_declares_nothing() -> None:
    assert declared_names("notes.md", "# Payments\n") == frozenset()
