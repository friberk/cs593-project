"""The four metadata definitions of the TLA+ group (`Specification`, `Property`, `NotSpecified`,
`Verdict`), accepted by the real OpenSysML in the unnamed `about` form."""

from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.library import MAGE_FILE, MAGE_SYSML

PAYMENTS = """\
package Payments {
    part def Payments {
        doc /* Takes payment. */
    }
    action def ChargeOrder {
        doc /* Charges an order. */
        action askInvoice;
    }
}
"""


def stated(statements: str) -> list[SysmlDocument]:
    return [
        SysmlDocument(MAGE_FILE, MAGE_SYSML),
        SysmlDocument("Payments.sysml", PAYMENTS),
        SysmlDocument("Specs.sysml", f"package Specs {{\n{statements}}}\n"),
    ]


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    yield started
    await started.close()


@pytest.mark.parametrize(
    "statement",
    [
        '@Mage::Specification about Payments::Payments { path = "Shop/Payments.tla";'
        ' module = "Payments"; config = "Base"; }',
        '@Mage::Property about Payments::ChargeOrder { module = "Payments";'
        ' operator = "NoDoubleCharge"; unstated = "no document says it"; }',
        '@Mage::NotSpecified about Payments::ChargeOrder::askInvoice { reason = "a boundary"; }',
        '@Mage::Verdict about Payments::Payments { config = "Base"; result = "holds";'
        ' property = "NoDoubleCharge"; states = 1042; trace = "none"; assumptions = "r1"; }',
        '@Mage::Verdict about Payments::Payments { config = "Base"; result = "unchecked";'
        ' property = "NoDoubleCharge"; states = 1042; trace = ""; assumptions = "";'
        " deadline = 60.0; }",
    ],
    ids=["Specification", "Property", "NotSpecified", "Verdict", "Verdict-deadline"],
)
async def test_an_unnamed_statement_about_a_declaration_is_accepted_and_adds_no_element(
    tool: OpenSysmlTool, statement: str
) -> None:
    documents = stated(f"    {statement}\n")

    assert await tool.check(documents) == ()
    facts = await tool.facts(documents)
    assert {e.qualified_name for e in facts.elements} == {
        e.qualified_name for e in (await tool.facts(stated(""))).elements
    }


@pytest.mark.parametrize(
    "statement",
    [
        '@Mage::Specification about Payments::Payments { file = "x.tla"; }',
        '@Mage::Property about Payments::ChargeOrder { why = "x"; }',
        '@Mage::NotSpecified about Payments::ChargeOrder { path = "x"; }',
        '@Mage::Verdict about Payments::Payments { states = "many"; }',
        "@Mage::Verdict about Payments::Payments { count = 3; }",
    ],
    ids=["Specification", "Property", "NotSpecified", "Verdict-type", "Verdict-feature"],
)
async def test_a_feature_the_definition_does_not_declare_is_refused(
    tool: OpenSysmlTool, statement: str
) -> None:
    assert await tool.check(stated(f"    {statement}\n"))
