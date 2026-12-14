"""What a change touches, on the toy's finished model read by the real OpenSysML."""

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_model import Toy, the_toys_finished_model
from mage_modeling.touches import Touched, touches

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


async def test_a_billing_file_touches_billing_its_requirements_and_its_case(toy: Toy) -> None:
    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    facts = await toy.tool.facts(documents)

    touched = {t.element: t for t in touches(documents, facts, ["services/billing.py"])}

    assert set(touched) == {"Billing::Billing", "Billing::IssueInvoice"}
    assert touched["Billing::Billing"] == Touched(
        "services/billing.py",
        "Billing::Billing",
        ("BookshopRequirements::PaidOrderIsInvoiced",),
        ("BillingVerification::InvoiceNumbering",),
        (),
    )


async def test_a_dropped_path_and_a_missing_one_are_answered_as_not_in_the_model(
    toy: Toy,
) -> None:
    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    facts = await toy.tool.facts(documents)

    assert touches(documents, facts, ["suppliers/list.py", "no/such/file.py"]) == (
        Touched("suppliers/list.py", None, (), (), ()),
        Touched("no/such/file.py", None, (), (), ()),
    )
