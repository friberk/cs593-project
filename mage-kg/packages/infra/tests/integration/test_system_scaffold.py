"""The system turn's scaffold, written through the real OpenSysML editor: on the toy's system
file with the parts tree, or the context, taken out, the edits give back a model whose facts are
the toy agent's own."""

from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import BILLING, BOOKSHOP, PAYMENTS
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds.system import system_scaffold

ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
PARTS_TREE = (
    "        part billing : Billing::Billing;\n        part payments : Payments::Payments;\n"
)
CONTEXT = BOOKSHOP[BOOKSHOP.index("package BookshopContext") :]
CONTEXT_DEF = BOOKSHOP[BOOKSHOP.index("    part def BookshopContext") : BOOKSHOP.rindex("}")]


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    tool = await OpenSysmlTool.start()
    yield tool
    await tool.close()


def _documents(bookshop: str) -> tuple[SysmlDocument, ...]:
    files = {
        MAGE_FILE: MAGE_SYSML,
        "Bookshop.sysml": bookshop,
        "Bookshop/Billing.sysml": BILLING,
        "Bookshop/Payments.sysml": PAYMENTS,
    }
    return tuple(SysmlDocument(path, text) for path, text in files.items())


async def _scaffolded(tool: OpenSysmlTool, bookshop: str) -> ModelFacts:
    documents = _documents(bookshop)
    facts = await tool.facts(documents)
    given = ScaffoldInput(ROOT, facts, documents, frozenset(), None, None, {})
    edited = await tool.edit(documents, system_scaffold(given))
    return await tool.facts(edited)


async def _toys(tool: OpenSysmlTool) -> ModelFacts:
    return await tool.facts(_documents(BOOKSHOP))


def _shape(facts: ModelFacts) -> tuple[set[str], set[tuple[str, str]]]:
    return {e.qualified_name for e in facts.elements}, set(facts.references)


@pytest.mark.asyncio
async def test_the_parts_tree_is_written_where_the_agents_file_has_none(
    tool: OpenSysmlTool,
) -> None:
    facts = await _scaffolded(tool, BOOKSHOP.replace(PARTS_TREE, ""))

    assert _shape(facts) == _shape(await _toys(tool))


@pytest.mark.asyncio
async def test_the_context_is_written_where_the_agents_file_has_none(tool: OpenSysmlTool) -> None:
    facts = await _scaffolded(tool, BOOKSHOP.replace(CONTEXT, ""))

    assert ("BookshopContext::BookshopContext::bookshop", "Bookshop::Bookshop") in facts.references
    assert "BookshopContext::BookshopContext" in {e.qualified_name for e in facts.elements}


@pytest.mark.asyncio
async def test_the_scaffold_adds_nothing_to_a_file_that_has_both(tool: OpenSysmlTool) -> None:
    documents = _documents(BOOKSHOP)
    facts = await tool.facts(documents)

    edits = system_scaffold(ScaffoldInput(ROOT, facts, documents, frozenset(), None, None, {}))

    assert edits == ()


@pytest.mark.asyncio
async def test_the_context_definition_is_written_beside_the_services_the_package_has(
    tool: OpenSysmlTool,
) -> None:
    facts = await _scaffolded(tool, BOOKSHOP.replace(CONTEXT_DEF, ""))

    assert _shape(facts) == _shape(await _toys(tool))
