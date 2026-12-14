"""What the real OpenSysML tool reads of the toy's cases and satisfactions (the facts a case's
rules and findings are judged on): each case's objective and untyped members, and whether a
`satisfy` is by a definition."""

from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


async def _toys_facts(tool: OpenSysmlTool) -> ModelFacts:
    model = the_toys_finished_model()
    return await tool.facts([SysmlDocument(path, model[path]) for path in sorted(model)])


async def test_the_toys_use_cases_have_an_objective_and_no_untyped_member(
    tool: OpenSysmlTool,
) -> None:
    facts = await _toys_facts(tool)

    use_cases = {c.qualified_name: c for c in facts.cases if c.kind == "use case"}
    assert sorted(use_cases) == [
        "BookshopRequirements::PayForAnOrder",
        "BookshopRequirements::RefundACharge",
    ]
    assert use_cases["BookshopRequirements::RefundACharge"].objective == (
        "The charge is refunded through the card provider, and whether it was is answered."
    )
    assert {c.untyped for c in use_cases.values()} == {()}


async def test_the_toys_verification_cases_have_an_objective_with_no_doc(
    tool: OpenSysmlTool,
) -> None:
    facts = await _toys_facts(tool)

    verification = [c for c in facts.cases if c.kind == "verification"]
    assert verification
    assert {(c.objective, c.untyped) for c in verification} == {("", ())}


async def test_none_of_the_toys_satisfactions_is_by_a_definition(tool: OpenSysmlTool) -> None:
    facts = await _toys_facts(tool)

    assert facts.satisfactions
    assert [s for s in facts.satisfactions if s.by_definition] == []
