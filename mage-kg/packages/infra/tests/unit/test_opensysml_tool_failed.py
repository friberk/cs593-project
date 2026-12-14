"""The OpenSysML helper failing is a tool of MAGE's failing (`ToolFailed`), never the model's text
and never the agent: the client's error that is no refusal of the model reaches the caller named
by the tool, with its class and words. A stand-in for the client's connection plays the helper
going away, the boundary MAGE does not own."""

from collections.abc import Sequence
from typing import Any

import opensysml
import pytest
from mage_core.errors import ToolFailed
from mage_core.sysml import SysmlDocument, SysmlTool
from mage_infra.sysml.opensysml import OpenSysmlTool

DOCUMENTS = (SysmlDocument("Shop.sysml", "package Shop;\n"),)


class Gone:
    """A connection whose helper has gone away."""

    def parse_sources(self, sources: Sequence[tuple[str, str]]) -> Any:
        raise opensysml.ConnectionError("the sysml-grpc service went away")


@pytest.mark.parametrize("call", ["check", "facts", "add_ids", "edit", "render"])
async def test_the_helper_going_away_is_a_failure_of_the_tool_named_opensysml(call: str) -> None:
    tool: SysmlTool = OpenSysmlTool(Gone())
    calls = {
        "check": lambda: tool.check(DOCUMENTS),
        "facts": lambda: tool.facts(DOCUMENTS),
        "add_ids": lambda: tool.add_ids(DOCUMENTS, project_id="shop", new_id=lambda: "el"),
        "edit": lambda: tool.edit(DOCUMENTS, ()),
        "render": lambda: tool.render(DOCUMENTS, "Shop::Overview"),
    }

    with pytest.raises(ToolFailed) as raised:
        await calls[call]()

    assert (raised.value.tool, raised.value.cause) == (
        "OpenSysML",
        "ConnectionError: the sysml-grpc service went away",
    )
