"""Every exit of a way in is owed (`mtk-dq6.45`), on the toy's code and graphify's real graph of it.

The toy's Fills as its agents wrote them (`mage_infra.testing.toy_specs.fill`) account for every
exit of the code their actions' ties cite: `charge_order` raises on a decline before it asks for
an invoice, and `ChargeOrder_answer` quotes both the raise and the return; Gateway's `charge`
catches the provider's error and answers it as a decline, which `HandleCharge_answer` quotes.
Without that tie the catch is `spec-exit-unaccounted`; a stated reason accounts for it too.
"""

from dataclasses import replace

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_indexing.graphify_adapter import read_graph
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_infra.testing.toy_repo import ToyIndex
from mage_infra.testing.toy_specs import fill
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import spec_parts
from mage_modeling.specs.owed_exits import exit_problems

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

FOLDERS = {
    "Billing": "Bookshop/Billing",
    "Checkout": "Bookshop/Payments",
    "Gateway": "Bookshop/Payments/Gateway",
}
DECLINE_TIE = (
    "\\* @code HandleCharge_answer services/payments/gateway/client.py charge "
    '"return ChargeResult(ok=False, reason=decline_reason(error.code))"\n'
)
CATCH_TIE = (
    "\\* @code HandleCharge_answer services/payments/gateway/client.py charge "
    '"except ProviderError as error:"\n'
)


@pytest.fixture
async def facts() -> ModelFacts:
    tool = await OpenSysmlTool.start()
    try:
        model = the_toys_finished_model()
        return await tool.facts([SysmlDocument(p, t) for p, t in sorted(model.items())])
    finally:
        await tool.close()


def code_graph(toy: ToyIndex) -> CodeGraph:
    raw = read_graph(toy.graph_file)
    return CodeGraph(
        tuple(
            GraphNode(
                n.id,
                n.label,
                n.kind,
                n.language,
                n.file,
                n.line,
                n.end_line,
                n.exits,
                n.observations,
            )
            for n in raw.nodes
        ),
        tuple(GraphRelation(r.source, r.target, r.relation) for r in raw.relations),
    )


def owed(
    toy: ToyIndex, facts: ModelFacts, module: str, text: str | None = None
) -> list[tuple[str, str]]:
    path = f"{FOLDERS[module]}/{module}Fill.tla"
    files = (SysmlDocument(path, fill(module) if text is None else text),)
    ((part, _, _),) = spec_parts(files, facts)
    texts = {p: (toy.repository / p).read_text("utf-8") for p in toy.kept}
    spec = PartSpec(part, module, files, None, (), ())
    return [(p.code, p.message) for p in exit_problems(spec, facts, code_graph(toy), texts)]


@pytest.mark.parametrize("module", sorted(FOLDERS))
async def test_the_toy_s_fills_account_for_every_exit(
    toy_index: ToyIndex, facts: ModelFacts, module: str
) -> None:
    assert owed(toy_index, facts, module) == []


async def test_without_its_tie_the_gateway_s_catch_is_not_owed(
    toy_index: ToyIndex, facts: ModelFacts
) -> None:
    """`mtk-dq6.55`: a catch is no exit the specification owes, as the behavior owes none (it
    was owed before)."""
    gateway = fill("Gateway")
    assert CATCH_TIE in gateway

    assert owed(toy_index, facts, "Gateway", gateway.replace(CATCH_TIE, "")) == []


async def test_an_exit_the_behavior_answers_needs_no_tie_and_one_it_left_open_does(
    toy_index: ToyIndex, facts: ModelFacts
) -> None:
    """`mtk-dq6.55`: Gateway's behavior states line 31 of `charge` as not modelled, with a
    reason, so the Fill owes it no tie; without that statement, the Fill owes it."""
    untied = fill("Gateway").replace(DECLINE_TIE, "")
    assert DECLINE_TIE in fill("Gateway")

    assert owed(toy_index, facts, "Gateway", untied) == []
    left_open = replace(
        facts,
        exits_not_modelled=tuple(
            x for x in facts.exits_not_modelled if not (x.symbol == "charge" and x.line == 31)
        ),
    )
    (found,) = owed(toy_index, left_open, "Gateway", untied)
    assert found[0] == "spec-exit-unaccounted"
    assert "line 31 (return: `return ChargeResult(ok=False" in found[1]


async def test_a_stated_reason_accounts_for_the_catch(
    toy_index: ToyIndex, facts: ModelFacts
) -> None:
    stated = fill("Gateway").replace(
        CATCH_TIE,
        "\\* @exit-not-modelled services/payments/gateway/client.py charge "
        '"except ProviderError as error:" "the decline is answered by the return after it"\n',
    )
    assert owed(toy_index, facts, "Gateway", stated) == []
