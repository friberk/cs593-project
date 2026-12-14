"""A scaffold's edit the real OpenSysML editor writes and MAGE's reading of the model refuses: the
editor holds the model to its own errors only, so an edit can leave a name declared twice, and
the facts of the edited model cannot be read. The scaffold's edits are refused as problems at
their document, never raised into the run."""

from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from mage_core.sysml import AddPackage, ModelEdit, ModelFacts, SysmlDocument, SysmlTool
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.derivation.writing import apply_scaffolds

SHOP = (SysmlDocument("Shop.sysml", "package Shop {\n    part def Shop;\n}\n"),)


@pytest.fixture
async def tool() -> AsyncIterator[SysmlTool]:
    started = await OpenSysmlTool.start()
    yield started
    await started.close()


async def given(_documents: Sequence[SysmlDocument], _facts: ModelFacts) -> Any:
    return None


def repeating(_given: Any) -> tuple[ModelEdit, ...]:
    return (AddPackage("Other.sysml", "Shop"),)


async def test_an_edit_that_leaves_facts_unreadable_is_refused_and_nothing_is_written(
    tool: SysmlTool,
) -> None:
    facts = await tool.facts(SHOP)

    documents, after, refused, written = await apply_scaffolds(
        tool, (repeating,), given, SHOP, facts, owner=""
    )

    assert (documents, after, written) == (SHOP, facts, ())
    assert [(p.code, p.where) for p in refused] == [("invalid", "Other.sysml")]
    assert "declared more than once" in refused[0].message
