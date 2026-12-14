"""`mage_modeling.declared` reads a SysML file's qualified names from its text; OpenSysML is the
oracle for them. On the toy's finished model, every element the real tool reports in a file is a
name the text reading declares for that file, so an objection that names a real element is never
set aside for it."""

from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_modeling.declared import declared_names


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


async def test_every_element_opensysml_reads_in_a_file_is_a_name_its_text_declares(
    tool: OpenSysmlTool,
) -> None:
    model = the_toys_finished_model()
    facts = await tool.facts([SysmlDocument(path, model[path]) for path in sorted(model)])
    assert facts.elements

    missing = [
        f"{element.document}: {element.kind} {element.qualified_name}"
        for element in facts.elements
        if element.qualified_name not in declared_names(element.document, model[element.document])
    ]

    assert missing == []
