"""The toy's hand-built specification facts (`mage_infra.testing.toy_specs.FACTS`) held to the
real OpenSysML, and the skeleton held to the facts the real tool gives (plan "Taming the turns",
group 4, g4.5; made exact by repair 3).

`FACTS` is what g4.9's skeleton, g4.16's evidence and g4.26's compositions were built on; here the
real tool reads the toy's finished model, and the same facts come out of it, in the same order
(the reader's, which `FACTS` is put in). The skeleton takes its facts in that order whatever order
they come in (`skeleton.in_order`), so over the real tool's facts it writes the goldens exactly.
"""

from pathlib import Path

import pytest
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_specs import FACTS, LEAVES
from mage_modeling.specs.skeleton import leaf_files

GOLDENS = Path(__file__).resolve().parents[3] / "modeling" / "tests" / "data" / "toy_skeleton"


async def _real_facts() -> ModelFacts:
    tool = await OpenSysmlTool.start()
    try:
        documents = [SysmlDocument(p, t) for p, t in the_toys_finished_model().items()]
        return await tool.facts(documents)
    finally:
        await tool.close()


@pytest.mark.parametrize(
    "field",
    ["steps", "successions", "attributes", "performs", "ports", "binds", "joinings"],
)
async def test_the_real_tools_facts_of_the_toy_are_the_hand_built_ones_in_their_order(
    field: str,
) -> None:
    real = await _real_facts()

    assert getattr(real, field) == getattr(FACTS, field)


async def test_the_real_tool_reads_every_directed_feature_the_hand_built_facts_hold() -> None:
    real = await _real_facts()

    assert set(FACTS.directed) <= set(real.directed)


@pytest.mark.parametrize("leaf", LEAVES)
async def test_the_skeleton_over_the_real_facts_writes_the_goldens(leaf: str) -> None:
    real = await _real_facts()

    files = leaf_files(leaf, real)

    for file in (files.state, files.run, files.stub):
        golden = (GOLDENS / file.path.rsplit("/", 1)[-1]).read_text()
        assert file.text == golden, file.path
