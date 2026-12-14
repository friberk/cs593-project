"""A cutting turn's port scaffold (`ports_scaffold`) on the toy's model, with the real OpenSysML
tool reading its facts and writing its edits: where Payments states `@Mage::Crossing` for a port it
does not declare, code writes the port, conjugated where Payments uses Billing, and the model is
valid and holds the port as the toy's agent wrote it. What only the runner (3.3) and the toy's
replay of scaffolds (3.13) can show is not here."""

from collections.abc import Mapping

from mage_core.runfiles import Crossing, RelationExample
from mage_core.sysml import ModelFacts, PortTyping, SysmlDocument, SysmlTool
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import PAYMENTS_CUT_TURN, STRUCTURE_TURNS
from mage_infra.testing.toy_model import edited, the_toys_model
from mage_modeling.crossings import PartCrossings, answer
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.ports import ports_refusal, ports_scaffold

AFTER_THE_CUT = tuple(
    STRUCTURE_TURNS[: [t.name for t in STRUCTURE_TURNS].index(PAYMENTS_CUT_TURN) + 1]
)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
THE_PORT = "        port invoices : ~Billing::InvoicePort;\n"
USES_BILLING = (
    '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; '
    'through = "invoices"; definition = "Billing::InvoicePort"; }\n'
)
REQUESTS_PORT_DEF = (
    "    port def RequestsPort {\n"
    "        doc /* Where billing asks payments for a charge. */\n"
    "        in item request : ScalarValues::String;\n"
    "    }\n\n"
)
OFFERED_TO_BILLING = (
    '        @Mage::Crossing { other = "Billing::Billing"; direction = "in"; '
    'through = "requests"; definition = "Payments::RequestsPort"; }\n'
)
PAYMENTS_DEFINITION = "    part def Payments {\n"


def _given(facts: ModelFacts, documents: tuple[SysmlDocument, ...]) -> ScaffoldInput:
    return ScaffoldInput(PAYMENTS, facts, documents, frozenset(), None, None, {})


async def _facts_and_scaffold(
    tool: SysmlTool, files: Mapping[str, str]
) -> tuple[ScaffoldInput, tuple[SysmlDocument, ...]]:
    documents = tuple(SysmlDocument(path, text) for path, text in files.items())
    given = _given(await tool.facts(documents), documents)
    return given, await tool.edit(documents, ports_scaffold(given))


def _uses_billing() -> Crossing:
    example = RelationExample("services/payments/api.py", "charge_order", "calls", "x.py", "y")
    return Crossing("Billing::Billing", True, (("calls", 1),), (example,), ("a.py",))


async def test_a_port_the_agent_stated_and_left_out_is_written_conjugated_and_the_model_is_valid():
    files = edited(the_toys_model(AFTER_THE_CUT), "Bookshop/Payments.sysml", THE_PORT, USES_BILLING)
    tool = await OpenSysmlTool.start()
    try:
        given, written = await _facts_and_scaffold(tool, files)

        assert await tool.check(written) == ()
        facts = await tool.facts(written)
    finally:
        await tool.close()
    assert ports_refusal(given) == ()
    assert PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", True) in facts.ports
    part = PartCrossings("Payments::Payments", "Bookshop/Payments", (_uses_billing(),), {})
    assert answer(facts, part, _uses_billing()) is not None


async def test_an_offered_port_is_written_unconjugated_typed_by_the_parts_own_definition():
    model = the_toys_model(AFTER_THE_CUT)
    with_def = edited(
        model,
        "Bookshop/Payments.sysml",
        PAYMENTS_DEFINITION,
        REQUESTS_PORT_DEF + PAYMENTS_DEFINITION,
    )
    files = edited(with_def, "Bookshop/Payments.sysml", THE_PORT, THE_PORT + OFFERED_TO_BILLING)
    tool = await OpenSysmlTool.start()
    try:
        _, written = await _facts_and_scaffold(tool, files)

        assert await tool.check(written) == ()
        facts = await tool.facts(written)
    finally:
        await tool.close()
    assert (
        PortTyping("Payments::Payments::requests", "Payments::RequestsPort", False) in facts.ports
    )


async def test_a_model_whose_agent_wrote_the_port_gets_no_edit() -> None:
    files = edited(
        the_toys_model(AFTER_THE_CUT), "Bookshop/Payments.sysml", THE_PORT, THE_PORT + USES_BILLING
    )
    tool = await OpenSysmlTool.start()
    try:
        documents = tuple(SysmlDocument(path, text) for path, text in files.items())
        given = _given(await tool.facts(documents), documents)
    finally:
        await tool.close()
    assert ports_scaffold(given) == ()
    assert ports_refusal(given) == ()
