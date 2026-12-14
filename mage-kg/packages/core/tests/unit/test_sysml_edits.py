from dataclasses import FrozenInstanceError, astuple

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

EDITS: tuple[ModelEdit, ...] = (
    AddPart("Bookshop.sysml", "Bookshop::Bookshop", "payments", "Payments::Payments"),
    AddPartDef("Bookshop/Payments.sysml", "Payments", "Payments", "Takes payments."),
    AddPackage("Bookshop/Payments.sysml", "Payments"),
    AddPort("Bookshop/Billing.sysml", "Billing::Billing", "invoices", "Billing::InvoicePort", True),
    AddBind("Bookshop/Payments.sysml", "Payments::Payments", "checkout.invoices", "invoices"),
    AddConnection(
        "Bookshop.sysml", "Bookshop::Bookshop", "invoicing", "payments.invoices", "billing.invoices"
    ),
    AddPerform(
        "Bookshop/Billing.sysml",
        "Billing::Billing",
        "issueInvoice",
        "Billing::IssueInvoice",
        (("invoices", "invoices"),),
    ),
    AddRequirement(
        "Bookshop/Requirements.sysml",
        "BookshopRequirements",
        "orderIsInvoiced",
        "BookshopRequirements::OrderIsInvoiced",
    ),
    AddSatisfy(
        "Bookshop.sysml", "Bookshop::Bookshop", "BookshopRequirements::orderIsInvoiced", "billing"
    ),
    AddVerify(
        "Bookshop/BillingVerification.sysml",
        "BillingVerification::InvoiceHasNumber",
        "BookshopRequirements::orderIsInvoiced",
    ),
)


@pytest.mark.parametrize("edit", EDITS, ids=lambda e: type(e).__name__)
def test_an_edit_is_a_frozen_value(edit: ModelEdit) -> None:
    with pytest.raises(FrozenInstanceError):
        edit.document = "Other.sysml"  # pyright: ignore[reportAttributeAccessIssue]


@pytest.mark.parametrize("edit", EDITS, ids=lambda e: type(e).__name__)
def test_an_edit_is_equal_by_its_fields(edit: ModelEdit) -> None:
    same = type(edit)(*astuple(edit))

    assert same == edit
    assert hash(same) == hash(edit)
