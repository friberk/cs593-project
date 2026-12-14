"""Changing the model's branches changes what MAGE accepts of an exit (`mtk-dq6.50`), in the manner
of the "changing the graph changes..." acceptance tests: on the toy's finished model, read by the
real OpenSysML, with the ways the toy's code and graphify's real graph give
(`flow.part_ways_of`, the runner's builder):

- every way in and every exit the behavior owes is accounted for;
- with the decline's branch taken out of Checkout's `ChargeOrder` (the succession from the
  decision to `answer`, which answers `charge_order`'s raise), the raise is `exit-unanswered`;
- a reason stated for that exit clears it, and an empty reason does not;
- Gateway's `HandleCharge` is two ways in, `charge` and `refund`: without its `WayIn` for
  `refund`, the refund is `way-in-unmodelled`, and the reasons stated for its exits name no way
  in of the action, which is said (`statement-unread`), never ignored;
- the ways in with one path out that no action is tied to are a finding, computed.
"""

from pathlib import Path

import pytest
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import Model, edited, held_in, the_toys_finished_model
from mage_infra.testing.toy_repo import ToyIndex
from mage_infra.testing.toy_spec_runs import Graph
from mage_modeling.owed_ways import owed_way_problems, untied_ways

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PAYMENTS_FILE = "Bookshop/Payments.sysml"
DECLINE = "        first charged if not takeOutcome.ok then answer;\n"
REFUND_WAY_IN = (
    '        @Mage::WayIn { path = "services/payments/gateway/client.py"; symbol = "refund"; }\n'
)
RAISE_ANSWERED = '        @Mage::Exit { line = 24; symbol = "charge_order"; step = "answer"; }\n'


async def problems(toy_index: ToyIndex, folder: Path, model: Model) -> list[tuple[str, str, str]]:
    tool = await OpenSysmlTool.start()
    try:
        documents = [SysmlDocument(path, model[path]) for path in sorted(model)]
        assert await tool.check(documents) == (), "the model is valid SysML"
        facts: ModelFacts = await tool.facts(documents)
    finally:
        await tool.close()
    graph = Graph.of(toy_index, folder)
    ways = await graph.ways(facts, held_in("behavior"), only=None)
    assert ways is not None
    return [(p.code, p.where, p.message) for p in owed_way_problems(facts, ways)]


async def test_the_toy_accounts_for_every_way_in_and_every_exit(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    assert await problems(toy_index, tmp_path, the_toys_finished_model()) == []


async def test_without_the_decline_s_branch_the_raise_is_unanswered(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    merged = edited(the_toys_finished_model(), PAYMENTS_FILE, DECLINE, "")

    ((code, where, message),) = await problems(toy_index, tmp_path, merged)

    assert (code, where) == ("exit-unanswered", "Payments::ChargeOrder")
    assert (
        "line 24 is answered by answer, which no guarded succession out of a decision leads to"
    ) in message


async def test_a_reason_clears_the_exit_and_an_empty_one_does_not(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    def stated(reason: str) -> Model:
        merged = edited(the_toys_finished_model(), PAYMENTS_FILE, DECLINE, "")
        return edited(
            merged,
            PAYMENTS_FILE,
            RAISE_ANSWERED,
            f'        @Mage::ExitNotModelled {{ line = 24; symbol = "charge_order"; '
            f'reason = "{reason}"; }}\n',
        )

    assert await problems(toy_index, tmp_path, stated("the decline is the caller's")) == []
    assert [code for code, _, _ in await problems(toy_index, tmp_path, stated(""))] == [
        "exit-unanswered"
    ]


async def test_without_the_refund_s_way_in_the_refund_is_unmodelled_and_its_exits_unread(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    gateway = next(
        path for path, text in the_toys_finished_model().items() if REFUND_WAY_IN in text
    )
    untied = edited(the_toys_finished_model(), gateway, REFUND_WAY_IN, "")

    found = await problems(toy_index, tmp_path, untied)

    assert [(code, where) for code, where, _ in found] == [
        ("statement-unread", "Gateway::HandleCharge"),
        ("statement-unread", "Gateway::HandleCharge"),
        ("way-in-unmodelled", "Gateway::Gateway"),
    ]
    assert "`refund` in services/payments/gateway/client.py" in found[2][2]


async def test_the_ways_in_with_one_path_no_action_is_tied_to_are_a_finding(
    toy_index: ToyIndex, tmp_path: Path
) -> None:
    model = the_toys_finished_model()
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts([SysmlDocument(path, model[path]) for path in sorted(model)])
    finally:
        await tool.close()
    ways = await Graph.of(toy_index, tmp_path).ways(facts, held_in("behavior"), only=None)
    assert ways is not None

    # Gateway's three constructors are no ways in: no other part is shown calling them
    assert untied_ways(facts, ways) == ()
