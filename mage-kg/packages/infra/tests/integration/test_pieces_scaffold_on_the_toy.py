"""A cutting turn's scaffold (`pieces_scaffold`) on the toy's finished model, with the real
OpenSysML tool reading its facts and writing its edits: where Payments' definition lacks its
pieces' usages, code writes them, and the model is valid and holds them as the toy's agent wrote
them. What only the runner (3.3) and the toy's replay of scaffolds (3.13) can show is not here."""

from collections.abc import Mapping

from mage_core.sysml import SysmlDocument, SysmlTool
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import PAYMENTS_CUT_TURN, STRUCTURE_TURNS
from mage_infra.testing.toy_model import edited, the_toys_model
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.pieces import pieces_scaffold

AFTER_THE_CUT = tuple(
    STRUCTURE_TURNS[: [t.name for t in STRUCTURE_TURNS].index(PAYMENTS_CUT_TURN) + 1]
)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", False)
CHECKOUT_USAGE = "        part checkout : Checkout;\n"
GATEWAY_USAGE = "        part gateway : Gateway::Gateway;\n"


async def _scaffold(tool: SysmlTool, files: Mapping[str, str]) -> tuple[SysmlDocument, ...]:
    documents = tuple(SysmlDocument(path, text) for path, text in files.items())
    facts = await tool.facts(documents)
    given = ScaffoldInput(PAYMENTS, facts, documents, frozenset(), None, None, {})
    return await tool.edit(documents, pieces_scaffold(given))


async def test_the_pieces_usages_the_agent_left_out_are_written_and_the_model_is_valid() -> None:
    files = the_toys_model(AFTER_THE_CUT)
    left_out = edited(
        edited(files, "Bookshop/Payments.sysml", CHECKOUT_USAGE, ""),
        "Bookshop/Payments.sysml",
        GATEWAY_USAGE,
        "",
    )
    tool = await OpenSysmlTool.start()
    try:
        written = await _scaffold(tool, left_out)

        assert await tool.check(written) == ()
        facts = await tool.facts(written)
    finally:
        await tool.close()
    usages = {e.qualified_name for e in facts.elements if e.kind == "part"}
    assert {"Payments::Payments::checkout", "Payments::Payments::gateway"} <= usages
    assert ("Payments::Payments::checkout", "Payments::Checkout") in facts.references
    assert ("Payments::Payments::gateway", "Gateway::Gateway") in facts.references


async def test_a_model_whose_agent_wrote_the_usages_gets_no_edit() -> None:
    tool = await OpenSysmlTool.start()
    try:
        files = the_toys_model(AFTER_THE_CUT)
        documents = tuple(SysmlDocument(path, text) for path, text in files.items())
        facts = await tool.facts(documents)
        given = ScaffoldInput(PAYMENTS, facts, documents, frozenset(), None, None, {})
        assert pieces_scaffold(given) == ()
    finally:
        await tool.close()
