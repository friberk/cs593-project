"""The SysML the `verification` and `requirements` texts show, held to the real OpenSysML tool
(never a rule of our own): the forms are valid beside `Mage.sysml` and the packages they name,
they bring in only the libraries the exact checks allow, the id step leaves them valid, and the
tool reads from them the facts that step 5's rules are built on. The requirements example is held
as its agent writes it and as the stage's scaffolds complete it from the result the text shows."""

import itertools
import json
from collections.abc import AsyncIterator, Callable, Mapping, Sequence

import pytest
from mage_core.sysml import NotAUseCase, NotVerifying, Satisfaction, Source, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.checks import ALLOWED_LIBRARIES
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.stages import requirements, verification
from mage_modeling.stages.requirements import (
    ACTOR,
    SATISFY_BY_MAIN_PART,
    SATISFY_BY_PIECE,
    SATISFY_BY_SYSTEM,
    VERIFY,
    WRITTEN_SATISFY,
)
from mage_modeling.stages.results import RequirementsResult

# The packages the examples name, as small as the examples need them: the system with its
# context, Payments with a piece modelled in place (`Checkout`) and one with a file of its own
# (`Gateway`), and Billing; one way in each where the use case names one.
BOOKSHOP = f"""\
package Bookshop {{
    part def Bookshop {{
        doc /* Sells books. */
        part payments : Payments::Payments;
        part billing : Billing::Billing;
    }}
}}
package BookshopContext {{
    part def CardProvider {{ doc /* Charges cards. */ }}
    {ACTOR}
    part def BookshopContext {{
        doc /* The bookshop and the card provider it uses. */
        part bookshop : Bookshop::Bookshop;
        part cardProvider : CardProvider;
    }}
}}
"""
PAYMENTS = """\
package Payments {
    part def Checkout { doc /* Takes payment for an order. */ }
    part def Payments {
        doc /* Takes payment for orders, and refunds charges. */
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
    }
    action def ChargeOrder { doc /* Way in: an order to pay. */ }
    action def Refund { doc /* Way in: a charge to refund. */ }
}
"""
GATEWAY = """\
package Gateway {
    part def Gateway { doc /* Talks to the card provider. */ }
}
"""
BILLING = """\
package Billing {
    part def Billing { doc /* Issues invoices. */ }
    action def IssueInvoice { doc /* Way in: an invoice request. */ }
}
"""
ROOT = PartRef("Bookshop", "Bookshop.sysml", is_root=True)
TESTS = frozenset({"tests/test_payments.py"})
RESULT: Mapping[str, object] = RequirementsResult.model_validate(
    {
        "summary": "s",
        "satisfies": [
            json.loads(e) for e in (SATISFY_BY_SYSTEM, SATISFY_BY_PIECE, SATISFY_BY_MAIN_PART)
        ],
        "verifies": [json.loads(VERIFY)],
    }
).model_dump()  # the example's result, held to the result type


def _model(
    requirements_text: str | None = requirements.FORM, case: str = verification.FORM
) -> list[SysmlDocument]:
    documents = [
        SysmlDocument(MAGE_FILE, MAGE_SYSML),
        SysmlDocument("Bookshop.sysml", BOOKSHOP),
        SysmlDocument("Bookshop/Payments.sysml", PAYMENTS),
        SysmlDocument("Bookshop/Payments/Gateway.sysml", GATEWAY),
        SysmlDocument("Bookshop/Billing.sysml", BILLING),
        SysmlDocument("Bookshop/PaymentsVerification.sysml", case),
    ]
    if requirements_text is not None:
        documents.append(SysmlDocument("Bookshop/Requirements.sysml", requirements_text))
    return documents


AS_THE_VERIFICATION_PASS_LEAVES_IT = _model(None)
AS_THE_AGENT_LEAVES_IT = _model()


async def _completed(
    tool: OpenSysmlTool,
    documents: Sequence[SysmlDocument] = AS_THE_AGENT_LEAVES_IT,
    result: Mapping[str, object] = RESULT,
) -> list[SysmlDocument]:
    """The documents once the requirements turn's scaffolds have written what `result` names,
    one scaffold at a time with the facts read again, as the runner applies them."""
    assert requirements.REQUIREMENTS.after is not None
    written = list(documents)
    for scaffold in requirements.REQUIREMENTS.after.scaffolds:
        facts = await tool.facts(written)
        edits = scaffold(ScaffoldInput(ROOT, facts, tuple(written), TESTS, None, None, result))
        if edits:
            written = list(await tool.edit(written, edits))
    return written


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


def _counter(prefix: str) -> Callable[[], str]:
    numbers = itertools.count()
    return lambda: f"{prefix}_{next(numbers)}"


async def test_the_verification_example_is_valid_before_any_requirement_exists(
    tool: OpenSysmlTool,
):
    assert await tool.check(AS_THE_VERIFICATION_PASS_LEAVES_IT) == ()


async def test_the_requirements_example_is_valid_as_its_agent_writes_it(tool: OpenSysmlTool):
    assert await tool.check(AS_THE_AGENT_LEAVES_IT) == ()


async def test_the_requirements_example_is_valid_once_mage_writes_what_its_result_names(
    tool: OpenSysmlTool,
):
    completed = await _completed(tool)
    assert await tool.check(completed) == ()
    text = {d.path: d.text for d in completed}["Bookshop/Requirements.sysml"]
    assert WRITTEN_SATISFY in text
    assert "requirement chargeCanBeRefunded : ChargeCanBeRefunded;" in text
    assert requirements.REQUIREMENTS.after is not None
    facts = await tool.facts(completed)
    given = ScaffoldInput(ROOT, facts, tuple(completed), TESTS, None, None, RESULT)
    assert [refuse(given) for refuse in requirements.REQUIREMENTS.after.refusals] == [()]


async def _documents(tool: OpenSysmlTool, which: str) -> list[SysmlDocument]:
    if which == "verification":
        return AS_THE_VERIFICATION_PASS_LEAVES_IT
    return AS_THE_AGENT_LEAVES_IT if which == "requirements" else await _completed(tool)


WHICH = ["verification", "requirements", "completed"]


@pytest.mark.parametrize("which", WHICH)
async def test_the_examples_bring_in_only_allowed_libraries(tool: OpenSysmlTool, which: str):
    assert (await tool.facts(await _documents(tool, which))).libraries <= ALLOWED_LIBRARIES


@pytest.mark.parametrize("which", WHICH)
async def test_the_examples_stay_valid_when_ids_are_added(tool: OpenSysmlTool, which: str):
    documents = await _documents(tool, which)
    first = await tool.add_ids(documents, project_id="repo_1", new_id=_counter("el_a"))
    again = await tool.add_ids(first, project_id="repo_1", new_id=_counter("el_b"))
    assert await tool.check(again) == ()
    assert "el_b" not in "".join(d.text for d in again)  # a second pass adds none


# What the rules of step 5 read from the examples (the facts of `SysmlTool.facts`).


async def test_the_case_has_the_piece_its_test_reaches_as_its_subject_and_the_test_as_realization(
    tool: OpenSysmlTool,
):
    facts = await tool.facts(AS_THE_VERIFICATION_PASS_LEAVES_IT)
    (case,) = facts.cases
    assert (case.qualified_name, case.kind) == (
        "PaymentsVerification::ChargingAndRefunding",
        "verification",
    )
    assert case.subject == "Payments::Checkout"
    assert case.verifies == ()
    (element,) = [e for e in facts.elements if e.qualified_name == case.qualified_name]
    assert element.realizations == ("tests/test_payments.py",)
    assert element.doc is not None


SYSTEMS_CASE = [
    *AS_THE_VERIFICATION_PASS_LEAVES_IT,
    SysmlDocument("Bookshop/BookshopVerification.sysml", verification.SYSTEM_FORM),
]


async def test_the_systems_case_of_a_test_the_graph_does_not_see_is_valid_and_says_why(
    tool: OpenSysmlTool,
):
    assert await tool.check(SYSTEMS_CASE) == ()
    facts = await tool.facts(SYSTEMS_CASE)
    assert facts.libraries <= ALLOWED_LIBRARIES
    (case,) = [c for c in facts.cases if c.document == "Bookshop/BookshopVerification.sysml"]
    assert (case.qualified_name, case.subject) == (
        "BookshopVerification::FrontPageIsServed",
        "Bookshop::Bookshop",
    )
    assert case.not_in_graph is not None
    assert "the code graph does not see that call" in case.not_in_graph
    (element,) = [e for e in facts.elements if e.qualified_name == case.qualified_name]
    assert element.realizations == ("tests/test_http.py",)


async def test_the_file_that_checks_nothing_is_stated_with_its_reason(tool: OpenSysmlTool):
    facts = await tool.facts(AS_THE_VERIFICATION_PASS_LEAVES_IT)
    assert facts.not_verifying == (
        NotVerifying(
            "PaymentsVerification",
            "tests/payments_stubs.py",
            "It holds the stand-in for the card provider that the tests of Payments use, and "
            "checks nothing.",
        ),
    )


async def test_the_case_verifies_what_the_result_names_and_the_requirement_its_test_states(
    tool: OpenSysmlTool,
):
    facts = await tool.facts(await _completed(tool))
    (case,) = [c for c in facts.cases if c.kind == "verification"]
    assert case.verifies == (
        "BookshopRequirements::ChargeCanBeRefunded",  # quoted from the test the case realizes
        "BookshopRequirements::PaidOrderIsInvoiced",  # named in the result's `verifies`
    )


async def test_the_use_case_has_the_system_its_actors_and_the_ways_in_as_its_steps(
    tool: OpenSysmlTool,
):
    facts = await tool.facts(AS_THE_AGENT_LEAVES_IT)
    (use_case,) = [c for c in facts.cases if c.kind == "use case"]
    assert use_case.qualified_name == "BookshopRequirements::PayForAnOrder"
    assert use_case.subject == "Bookshop::Bookshop"
    assert use_case.actors == ("BookshopContext::CardProvider", "BookshopContext::Customer")
    assert use_case.steps == ("Payments::ChargeOrder", "Payments::Refund")


async def test_the_way_in_that_is_no_use_case_is_stated_with_its_reason(tool: OpenSysmlTool):
    facts = await tool.facts(AS_THE_AGENT_LEAVES_IT)
    assert facts.not_use_cases == (
        NotAUseCase(
            "BookshopRequirements",
            "Billing::IssueInvoice",
            "Only Payments calls it, for an order it has charged.",
        ),
    )


async def test_each_requirement_has_one_source_with_its_quote(tool: OpenSysmlTool):
    facts = await tool.facts(AS_THE_AGENT_LEAVES_IT)
    sources = {e.qualified_name: e.sources for e in facts.elements if e.kind == "requirement def"}
    assert sources == {
        "BookshopRequirements::PaidOrderIsInvoiced": (
            Source("docs/requirements.md", "Every paid order gets an invoice with a number."),
        ),
        "BookshopRequirements::CardIsChargedThroughProvider": (
            Source("docs/requirements.md", "A card is charged through the card provider."),
        ),
        "BookshopRequirements::ChargeCanBeRefunded": (  # a line its test observes on
            Source("tests/test_payments.py", 'assert refund("ch_1", 25.0, "EUR") is True'),
        ),
    }


async def test_a_quote_reads_a_double_quote_written_with_a_backslash(tool: OpenSysmlTool):
    # the text says: write a `"` inside a quote as `\"`; its example quotes a test's line
    assert 'quote = "assert refund(\\"ch_1\\", 25.0, \\"EUR\\") is True"' in requirements.FORM
    facts = await tool.facts(_model(requirements.FORM))
    (refunded,) = [
        e for e in facts.elements if e.qualified_name == "BookshopRequirements::ChargeCanBeRefunded"
    ]
    assert refunded.sources == (
        Source("tests/test_payments.py", 'assert refund("ch_1", 25.0, "EUR") is True'),
    )


# `by` (the form the texts settle on): the result names a part definition, and MAGE writes the
# part usage of it, named in full from the requirements' own package, in the definition that
# holds it.


async def test_each_satisfy_reads_as_the_part_definition_the_result_names(
    tool: OpenSysmlTool,
):
    facts = await tool.facts(await _completed(tool))
    assert facts.satisfactions == (
        Satisfaction(
            "BookshopRequirements::CardIsChargedThroughProvider",
            "Gateway::Gateway",  # a piece with a file of its own, by Payments' usage of it
            "BookshopRequirements",
        ),
        Satisfaction(
            "BookshopRequirements::ChargeCanBeRefunded",
            "Payments::Payments",  # a main part, by the system's usage of it
            "BookshopRequirements",
        ),
        Satisfaction(
            "BookshopRequirements::PaidOrderIsInvoiced",
            "Bookshop::Bookshop",  # the system, by its context's usage of it
            "BookshopRequirements",
        ),
    )


async def test_a_satisfy_by_a_piece_modelled_in_place_reads_as_the_pieces_definition(
    tool: OpenSysmlTool,
):
    in_place = SATISFY_BY_PIECE.replace("Gateway::Gateway", "Payments::Checkout")
    assert in_place != SATISFY_BY_PIECE
    result = {**RESULT, "satisfies": [json.loads(in_place)]}
    completed = await _completed(tool, result=result)
    assert "by Payments::Payments::checkout;" in "".join(d.text for d in completed)
    facts = await tool.facts(completed)
    (by_piece,) = [
        s
        for s in facts.satisfactions
        if s.requirement == "BookshopRequirements::CardIsChargedThroughProvider"
    ]
    assert by_piece.by == "Payments::Checkout"


def test_the_texts_show_the_examples_held_here():
    assert verification.VERIFICATION.after is not None
    assert requirements.REQUIREMENTS.after is not None
    assert verification.FORM in verification.VERIFICATION.after.instructions
    assert verification.SYSTEM_FORM in verification.VERIFICATION.after.instructions
    shown = requirements.REQUIREMENTS.after.instructions
    for form in (
        requirements.FORM,
        ACTOR,
        VERIFY,
        SATISFY_BY_MAIN_PART,
        SATISFY_BY_PIECE,
        SATISFY_BY_SYSTEM,
        WRITTEN_SATISFY,
    ):
        assert form in shown
