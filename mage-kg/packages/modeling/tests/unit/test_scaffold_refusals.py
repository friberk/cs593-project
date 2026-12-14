"""How a scaffold's edit the SysML tool refused is put to the agent whose turn it completes."""

import pytest
from mage_core.sysml import (
    AddBind,
    AddConnection,
    AddPackage,
    AddPart,
    AddPartDef,
    AddPerform,
    AddPort,
    AddRequirement,
    AddSatisfy,
    AddVerify,
    ModelEdit,
)
from mage_modeling.scaffolds.refused import described, refused_edit

FILE = "Bookshop/Billing.sysml"


@pytest.mark.parametrize(
    ("edit", "text"),
    [
        (
            AddPart(FILE, "Billing::Billing", "ledger", "Ledger::Ledger"),
            "the part usage `ledger : Ledger::Ledger` in `Billing::Billing`",
        ),
        (
            AddPartDef(FILE, "Billing", "Ledger", "Keeps the ledger."),
            "the part definition `Ledger` in `Billing`",
        ),
        (AddPackage(FILE, "Billing"), f"the package `Billing` in `{FILE}`"),
        (
            AddPort(FILE, "Billing::Billing", "payments", "Payments::PaymentPort", True),
            "the port `payments : ~Payments::PaymentPort` in `Billing::Billing`",
        ),
        (
            AddPort(FILE, "Billing::Billing", "invoices", "InvoicePort", False),
            "the port `invoices : InvoicePort` in `Billing::Billing`",
        ),
        (
            AddBind(FILE, "Billing::Billing", "issuer.invoices", "invoices"),
            "the bind `issuer.invoices = invoices` in `Billing::Billing`",
        ),
        (
            AddConnection(FILE, "Payments::Payments", "charges", "checkout", "gateway"),
            "the connection `charges` from `checkout` to `gateway` in `Payments::Payments`",
        ),
        (
            AddPerform(FILE, "Billing::Billing", "issueInvoice", "Billing::IssueInvoice", ()),
            "the perform `issueInvoice` of `Billing::IssueInvoice` in `Billing::Billing`",
        ),
        (
            AddRequirement(FILE, "Reqs", "invoiced", "Reqs::Invoiced"),
            "the requirement `invoiced : Reqs::Invoiced` in `Reqs`",
        ),
        (
            AddSatisfy(FILE, "Reqs", "Reqs::invoiced", "Bookshop::Bookshop::billing"),
            "`satisfy Reqs::invoiced by Bookshop::Bookshop::billing` in `Reqs`",
        ),
        (
            AddVerify(FILE, "Cases::BillingCase", "Reqs::invoiced"),
            "`verify Reqs::invoiced` in the case `Cases::BillingCase`",
        ),
    ],
)
def test_each_edit_is_described_as_what_it_adds_and_where(edit: ModelEdit, text: str) -> None:
    assert described(edit) == text


def test_a_refused_edit_says_what_code_writes_what_the_tool_said_and_what_to_do() -> None:
    edit = AddPart(FILE, "Billing::Billing", "ledger", "Ledger::Ledger")

    message = refused_edit(edit, "unresolved reference: Ledger::Ledger")

    assert message == (
        "MAGE's code adds the part usage `ledger : Ledger::Ledger` in `Billing::Billing` when "
        "your work ends, and OpenSysML refuses it: unresolved reference: Ledger::Ledger. "
        "This is MAGE's generated name or reference: rename the definition `Ledger::Ledger` "
        "in your files and update its references, or declare a valid usage of it yourself "
        "so MAGE need not add one."
    )


def test_a_refusal_that_names_no_edit_still_says_what_the_tool_said() -> None:
    message = refused_edit(None, "the edited model is not valid")

    assert message == (
        "MAGE's code adds to your model when your work ends, and OpenSysML refuses it: the "
        "edited model is not valid. Change what in your files stands in its way, or write it "
        "yourself."
    )


def test_a_refused_generated_name_says_the_cause_is_mages_and_what_the_agent_can_change() -> None:
    message = refused_edit(AddPart(FILE, "Billing::Billing", "action", "Action"), "bad name")

    assert "MAGE's" in message
    assert "generated name" in message
    assert "rename the definition `Action`" in message
    assert "write it yourself" not in message
