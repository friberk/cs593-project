"""The requirements turn's scaffold (`quoted_verifies`) on the toy's finished model, with the real
OpenSysML tool reading its facts and writing its edits: a requirement quoted from a test file,
which no case verifies, gets its `verify` on the case that realizes the test, and the model is
valid and holds it. What only the runner (3.3) and the toy's replay of scaffolds (3.13) can show
is not here."""

from collections.abc import Mapping

from mage_core.sysml import SysmlDocument, SysmlTool
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.verifies import quoted_verifies

ROOT = PartRef("Bookshop", "Bookshop.sysml", True)
TESTS = frozenset({"tests/test_billing.py", "tests/test_payments.py"})
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
BILLING_FILE = "Bookshop/BillingVerification.sysml"
FOURTH = """\
    requirement def InvoiceNumbersAreAssigned {
        doc /* The system shall give each invoice a number. */
        @Mage::Source { path = "tests/test_billing.py"; \
quote = "issue_invoice_assigns_an_invoice_number"; }
    }
    requirement invoiceNumbersAreAssigned : InvoiceNumbersAreAssigned;
"""
DEFINITION = "BookshopRequirements::InvoiceNumbersAreAssigned"


def _with_the_fourth(files: Mapping[str, str]) -> Mapping[str, str]:
    marker = "    use case def "
    first = files[REQUIREMENTS_FILE].index(marker)
    text = files[REQUIREMENTS_FILE]
    return {**files, REQUIREMENTS_FILE: text[:first] + FOURTH + text[first:]}


async def _scaffold(tool: SysmlTool, files: Mapping[str, str]) -> tuple[SysmlDocument, ...]:
    documents = tuple(SysmlDocument(path, text) for path, text in files.items())
    facts = await tool.facts(documents)
    given = ScaffoldInput(ROOT, facts, documents, TESTS, None, None, {})
    return await tool.edit(documents, quoted_verifies(given))


async def test_a_requirement_quoted_from_billings_test_gets_the_verify_on_its_case() -> None:
    files = _with_the_fourth(the_toys_finished_model())
    tool = await OpenSysmlTool.start()
    try:
        written = await _scaffold(tool, files)

        assert await tool.check(written) == ()
        facts = await tool.facts(written)
        again = ScaffoldInput(ROOT, facts, written, TESTS, None, None, {})
        assert quoted_verifies(again) == ()
    finally:
        await tool.close()
    case = next(
        c for c in facts.cases if c.qualified_name == "BillingVerification::InvoiceNumbering"
    )
    assert DEFINITION in case.verifies
    assert "BookshopRequirements::PaidOrderIsInvoiced" in case.verifies
    text = {d.path: d.text for d in written}[BILLING_FILE]
    assert text.count("verify BookshopRequirements::invoiceNumbersAreAssigned;") == 1


async def test_the_toys_three_document_quoted_requirements_get_no_edit() -> None:
    files = the_toys_finished_model()
    tool = await OpenSysmlTool.start()
    try:
        documents = tuple(SysmlDocument(path, text) for path, text in files.items())
        facts = await tool.facts(documents)
        given = ScaffoldInput(ROOT, facts, documents, TESTS, None, None, {})
        assert quoted_verifies(given) == ()
    finally:
        await tool.close()
