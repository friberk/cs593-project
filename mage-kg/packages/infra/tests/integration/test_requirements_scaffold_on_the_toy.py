"""The requirements turn's scaffolds and refusal (`scaffolds.requirements`) on the toy's finished
model, with the real OpenSysML tool reading its facts and writing its edits, applied one scaffold
at a time with the facts read again between them, as the runner applies a turn's scaffolds. What
only the runner (3.3, 3.4) and the toy's replay of scaffolds (3.13) can show is not here."""

from collections.abc import Mapping, Sequence

from mage_core.sysml import SysmlDocument, SysmlTool
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_derivation import (
    BILLING_VERIFIES,
    PAYMENTS_VERIFIES,
    REQUIREMENTS_SATISFIES,
    REQUIREMENTS_TURNS,
    REQUIREMENTS_VERIFIES,
)
from mage_infra.testing.toy_model import the_toys_finished_model
from mage_modeling.recipe import PartRef, Scaffold, ScaffoldInput
from mage_modeling.scaffolds.requirements import (
    requirement_usages,
    requirements_refusal,
    satisfies_scaffold,
    verifies_scaffold,
)

ROOT = PartRef("Bookshop", "Bookshop.sysml", True)
TESTS = frozenset({"tests/test_billing.py", "tests/test_payments.py"})
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
SCAFFOLDS: tuple[Scaffold, ...] = (requirement_usages, satisfies_scaffold, verifies_scaffold)
USAGES = (
    "    requirement paidOrderIsInvoiced : PaidOrderIsInvoiced;\n",
    "    requirement cardIsChargedThroughProvider : CardIsChargedThroughProvider;\n",
    "    requirement chargeCanBeRefunded : ChargeCanBeRefunded;\n",
)
SATISFY_LINES = (
    "    satisfy paidOrderIsInvoiced by BookshopContext::BookshopContext::bookshop;\n",
    "    satisfy cardIsChargedThroughProvider by Bookshop::Bookshop::payments;\n",
    "    satisfy chargeCanBeRefunded by Bookshop::Bookshop::payments;\n",
)


def _the_toys_result() -> Mapping[str, object]:
    (turn,) = REQUIREMENTS_TURNS
    *_, submitted = turn.steps
    assert submitted["name"] == "submit"
    return submitted["arguments"]["result"]


def _as_the_agent_leaves_it(files: Mapping[str, str]) -> dict[str, str]:
    """The finished model without what the requirements turn now leaves to code: the usages, the
    `satisfy` lines and the `verify` lines."""
    left = dict(files)
    for line in (*USAGES, *SATISFY_LINES):
        assert line in left[REQUIREMENTS_FILE]
        left[REQUIREMENTS_FILE] = left[REQUIREMENTS_FILE].replace(line, "")
    for path, verifies in (
        ("Bookshop/BillingVerification.sysml", BILLING_VERIFIES),
        ("Bookshop/PaymentsVerification.sysml", PAYMENTS_VERIFIES),
    ):
        assert verifies in left[path]
        left[path] = left[path].replace(verifies, "")
    return left


async def _scaffolded(
    tool: SysmlTool, files: Mapping[str, str], result: Mapping[str, object]
) -> tuple[SysmlDocument, ...]:
    documents = tuple(SysmlDocument(path, text) for path, text in files.items())
    for scaffold in SCAFFOLDS:
        edits = scaffold(await _given(tool, documents, result))
        if edits:
            documents = await tool.edit(documents, edits)
    return documents


async def _given(
    tool: SysmlTool, documents: Sequence[SysmlDocument], result: Mapping[str, object]
) -> ScaffoldInput:
    facts = await tool.facts(documents)
    return ScaffoldInput(ROOT, facts, tuple(documents), TESTS, None, None, result)


async def test_the_toys_result_names_the_satisfies_and_verifies_its_model_holds() -> None:
    tool = await OpenSysmlTool.start()
    try:
        documents = tuple(
            SysmlDocument(path, text) for path, text in the_toys_finished_model().items()
        )
        given = await _given(tool, documents, _the_toys_result())
    finally:
        await tool.close()
    facts = given.facts
    assert {(s.requirement, s.by) for s in facts.satisfactions} == set(REQUIREMENTS_SATISFIES)
    assert {
        (c.qualified_name, r) for c in facts.cases if c.kind == "verification" for r in c.verifies
    } == set(REQUIREMENTS_VERIFIES)
    assert [scaffold(given) for scaffold in SCAFFOLDS] == [(), (), ()]
    assert requirements_refusal(given) == ()


async def test_code_writes_the_usages_satisfies_and_verifies_the_agent_leaves_out() -> None:
    finished = the_toys_finished_model()
    tool = await OpenSysmlTool.start()
    try:
        written = await _scaffolded(tool, _as_the_agent_leaves_it(finished), _the_toys_result())

        assert await tool.check(written) == ()
        again = await _given(tool, written, _the_toys_result())
        before = await _given(
            tool, tuple(SysmlDocument(p, t) for p, t in finished.items()), _the_toys_result()
        )
    finally:
        await tool.close()
    assert [scaffold(again) for scaffold in SCAFFOLDS] == [(), (), ()]
    assert requirements_refusal(again) == ()
    assert set(again.facts.satisfactions) == set(before.facts.satisfactions)
    assert {(c.qualified_name, c.verifies) for c in again.facts.cases} == {
        (c.qualified_name, c.verifies) for c in before.facts.cases
    }
    text = {d.path: d.text for d in written}[REQUIREMENTS_FILE]
    assert "requirement paidOrderIsInvoiced : PaidOrderIsInvoiced;" in text
    assert "satisfy paidOrderIsInvoiced by BookshopContext::BookshopContext::bookshop;" in text


async def test_a_satisfy_by_a_piece_is_written_by_its_parts_usage_of_it() -> None:
    result = {
        "summary": "s",
        "satisfies": [
            {"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Checkout"}
        ],
        "verifies": [],
    }
    tool = await OpenSysmlTool.start()
    try:
        written = await _scaffolded(tool, the_toys_finished_model(), result)

        assert await tool.check(written) == ()
        facts = (await _given(tool, written, result)).facts
    finally:
        await tool.close()
    text = {d.path: d.text for d in written}[REQUIREMENTS_FILE]
    assert "satisfy chargeCanBeRefunded by Payments::Payments::checkout;" in text
    assert (
        "BookshopRequirements::ChargeCanBeRefunded",
        "Payments::Checkout",
    ) in {(s.requirement, s.by) for s in facts.satisfactions}


async def test_a_satisfy_by_a_part_no_part_definition_uses_is_refused() -> None:
    result = {
        "summary": "s",
        "satisfies": [
            {
                "requirement": "BookshopRequirements::ChargeCanBeRefunded",
                "by": "BookshopContext::PaymentRequester",  # used only as an actor
            }
        ],
        "verifies": [],
    }
    tool = await OpenSysmlTool.start()
    try:
        documents = tuple(
            SysmlDocument(path, text) for path, text in the_toys_finished_model().items()
        )
        given = await _given(tool, documents, result)
    finally:
        await tool.close()
    assert satisfies_scaffold(given) == ()
    (sentence,) = requirements_refusal(given)
    assert sentence.startswith("BookshopContext::PaymentRequester has no usage")
