"""The SysML the behavior pass's texts show, held to the real OpenSysML tool (never a rule of our
own): the forms are valid, they bring in only the libraries the exact checks allow, and the id step
leaves them valid and as they are."""

import itertools
from collections.abc import AsyncIterator, Callable, Sequence

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.checks import ALLOWED_LIBRARIES
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.stages.behavior import BEHAVIOR, FORM
from mage_modeling.steps import step_problems

# The forms the behavior turn's texts show. Each form is a line of its own, so that a text test can
# quote it. The package is MAGE's own example of the texts: Billing issues an invoice when a
# request arrives, and refuses an empty one.
OFFERED_PORT = "port invoiceRequests : InvoicePort;"
PERFORMED = (
    "perform action issueInvoice : IssueInvoice "
    "{ in port invoiceRequests = Billing::invoiceRequests; }"
)
WAY_IN_PARAMETER = "in port invoiceRequests : InvoicePort;"
REALIZATION = '@Mage::Realization { path = "services/billing.py"; }'
ACCEPT = "action takeRequest accept request : InvoiceRequest via invoiceRequests;"
DECIDE = "decide whatKind;"
SEND_ANSWER = "action answer send new Invoice(total = 20.0) via invoiceRequests;"
SEND_REFUSAL = "action refuse send new Invoice(total = 0.0) via invoiceRequests;"
STEP = "action total;"
FIRST_STEP = "first start then takeRequest;"
TO_DECISION = "first takeRequest then whatKind;"
IF_THEN = "if takeRequest.request.lines > 0 then total;"
ELSE = "else refuse;"
THEN_ANSWER = "first total then answer;"
BACK_TO_ACCEPT = "first answer then takeRequest;"
REFUSED_BACK_TO_ACCEPT = "first refuse then takeRequest;"

BEHAVIOR_FORMS = f"""\
package Billing {{
    private import ScalarValues::*;
    item def InvoiceRequest {{ attribute lines : Integer; }}
    item def Invoice {{ attribute total : Real; }}
    port def InvoicePort {{
        doc /* Takes an invoice request and gives back its invoice. */
        in item request : InvoiceRequest;
        out item invoice : Invoice;
    }}
    part def Billing {{
        doc /* Issues invoices. */
        {OFFERED_PORT}
        {PERFORMED}
    }}
    action def IssueInvoice {{
        doc /* Way in: an invoice request arriving at invoiceRequests. Totals it and answers. */
        {REALIZATION}
        {WAY_IN_PARAMETER}
        {ACCEPT}
        {DECIDE}
        {STEP}
        {SEND_ANSWER}
        {SEND_REFUSAL}
        {FIRST_STEP}
        {TO_DECISION}
        {IF_THEN}
        {ELSE}
        {THEN_ANSWER}
        {BACK_TO_ACCEPT}
        {REFUSED_BACK_TO_ACCEPT}
    }}
}}
"""


# The other forms the language text permits: a state definition the part exhibits, a calculation a
# decision's guard calls, and a constraint an action asserts. Each sits in the Billing package.
STATE_FORM = """\
state def BillingStates {
    doc /* Whether Billing waits for a request or has one to answer. */
    in port invoiceRequests : InvoicePort;
    entry; then waiting;
    state waiting;
    state answering;
    transition waiting_to_answering first waiting
        accept request : InvoiceRequest via invoiceRequests then answering;
    transition answering_to_waiting first answering
        accept again : InvoiceRequest via invoiceRequests then waiting;
}
"""
EXHIBIT = (
    "exhibit state lifecycle : BillingStates "
    "{ in port invoiceRequests = Billing::invoiceRequests; }"
)
CALC_FORM = """\
calc def HasLines {
    doc /* Whether a request has any lines. */
    in lines : Integer;
    return : Boolean = lines > 0;
}
"""
CALC_GUARDED_ACTION = """\
action def GuardedIssue {
    doc /* Totals only a request that has lines. */
    in item request : InvoiceRequest;
    decide check;
    action total;
    action refuse;
    first start then check;
    if HasLines(request.lines) then total;
    else refuse;
}
"""
CONSTRAINT_FORM = """\
constraint def NotEmpty {
    doc /* A request has lines. */
    in lines : Integer;
    lines > 0
}
"""
ASSERTION = "assert constraint hasLines : NotEmpty { in lines = request.lines; }"
CONSTRAINED_ACTION = f"""\
action def ConstrainedIssue {{
    doc /* Totals a request that has lines. */
    in item request : InvoiceRequest;
    {ASSERTION}
}}
"""


def _billing_with(*members: str, exhibit: str = "") -> str:
    body = "\n".join(members)
    return f"""\
package Billing {{
    private import ScalarValues::*;
    item def InvoiceRequest {{ attribute lines : Integer; }}
    item def Invoice {{ attribute total : Real; }}
    port def InvoicePort {{
        doc /* Takes an invoice request and gives back its invoice. */
        in item request : InvoiceRequest;
        out item invoice : Invoice;
    }}
    part def Billing {{
        doc /* Issues invoices. */
        port invoiceRequests : InvoicePort;
        {exhibit}
    }}
{body}
}}
"""


OTHER_FORMS = {
    "state": _billing_with(STATE_FORM, exhibit=EXHIBIT),
    "calc": _billing_with(CALC_FORM, CALC_GUARDED_ACTION),
    "constraint": _billing_with(CONSTRAINT_FORM, CONSTRAINED_ACTION),
}


def _with_library(*documents: SysmlDocument) -> list[SysmlDocument]:
    return [SysmlDocument(MAGE_FILE, MAGE_SYSML), *documents]


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


async def test_the_behavior_forms_bring_in_only_allowed_libraries(tool: OpenSysmlTool):
    facts = await tool.facts(_with_library(SysmlDocument("Billing.sysml", BEHAVIOR_FORMS)))
    assert facts.libraries <= ALLOWED_LIBRARIES


def _counter(prefix: str) -> Callable[[], str]:
    numbers = itertools.count()
    return lambda: f"{prefix}_{next(numbers)}"


async def _ids_of(tool: OpenSysmlTool, documents: Sequence[SysmlDocument]) -> dict[str, str]:
    facts = await tool.facts(documents)
    return {e.qualified_name: e.element_id for e in facts.elements if e.element_id is not None}


DOCUMENTS = _with_library(SysmlDocument("Billing.sysml", BEHAVIOR_FORMS))
WITH_OWN_ACTIONS_PACKAGE = _with_library(
    SysmlDocument("Billing.sysml", BEHAVIOR_FORMS),
    SysmlDocument("Actions.sysml", "package Actions { }\n"),
)


async def test_the_behavior_forms_are_valid(tool: OpenSysmlTool):
    assert await tool.check(DOCUMENTS) == ()


async def test_the_forms_stay_valid_and_keep_their_ids_when_ids_are_added(tool: OpenSysmlTool):
    first = await tool.add_ids(DOCUMENTS, project_id="repo_1", new_id=_counter("el_a"))
    again = await tool.add_ids(first, project_id="repo_1", new_id=_counter("el_b"))
    assert await tool.check(again) == ()
    assert "el_b" not in "".join(d.text for d in again)  # a second pass adds none
    assert await _ids_of(tool, first) == await _ids_of(tool, again)


async def test_the_id_step_gives_an_action_definition_its_id_and_keeps_its_doc_and_realization(
    tool: OpenSysmlTool,
):
    identified = await tool.add_ids(DOCUMENTS, project_id="repo_1", new_id=_counter("el_a"))
    (action,) = [
        e
        for e in (await tool.facts(identified)).elements
        if e.qualified_name == "Billing::IssueInvoice"
    ]
    assert action.element_id is not None
    assert action.doc is not None
    assert action.realizations == ("services/billing.py",)


async def test_a_package_named_as_a_standard_library_still_lets_the_id_step_name_the_documents(
    tool: OpenSysmlTool,
):
    # On 2026-11-24 a real agent's `package Actions { }` made `add_ids` raise "OpenSysML named no
    # document" for its model's root package. Today, on these forms and on the toy's model, with
    # the package in a file of its own, in the system's file, before or after the rest, it does
    # not: the model stays valid and gets its ids. That raise is not a rule of MAGE's; it is a fact
    # of the tool at one moment.
    identified = await tool.add_ids(
        WITH_OWN_ACTIONS_PACKAGE, project_id="repo_1", new_id=_counter("el_a")
    )
    assert await tool.check(identified) == ()
    assert await _ids_of(tool, identified) != {}


async def test_a_package_named_as_a_standard_library_hides_the_library_from_the_checks(
    tool: OpenSysmlTool,
):
    # which is why the texts forbid one: with its own `Actions` the library is no longer listed,
    # so `library-not-allowed` cannot see what the model uses
    facts = await tool.facts(WITH_OWN_ACTIONS_PACKAGE)
    assert "Actions" not in facts.libraries


# The packages the example names, as small as the example needs them.
EXAMPLE_NEIGHBOURS = """\
package Gateway {
    item def Charge { attribute amount : ScalarValues::Real; }
    port def ChargePort {
        in item charge : Charge;
        out attribute ok : ScalarValues::Boolean;
    }
    part def Gateway { port charges : ChargePort; }
}
package Billing {
    item def Invoice { attribute total : ScalarValues::Real; }
    port def InvoicePort {
        in item request : Invoice;
        out item invoice : Invoice;
    }
}
"""
# The two lines the text for the system shows inline, beside the example.
SYSTEM_PORT = "port paymentRequests : Payments::PaymentRequestPort;"
SYSTEM_BIND = "bind payments.paymentRequests = paymentRequests;"
BOOKSHOP = f"""\
package Bookshop {{
    part def Bookshop {{
        part payments : Payments::Payments;
        {SYSTEM_PORT}
        {SYSTEM_BIND}
    }}
}}
"""


def _example_documents(example: str = FORM, *, system: bool = False) -> list[SysmlDocument]:
    documents = [
        SysmlDocument("Neighbours.sysml", EXAMPLE_NEIGHBOURS),
        SysmlDocument("Payments.sysml", example),
    ]
    if system:
        documents.append(SysmlDocument("Bookshop.sysml", BOOKSHOP))
    return _with_library(*documents)


async def test_the_example_the_behavior_instructions_show_is_valid(tool: OpenSysmlTool):
    assert await tool.check(_example_documents()) == ()
    assert step_problems(await tool.facts(_example_documents())) == []


async def test_the_behavior_forms_have_no_constant_send_field(tool: OpenSysmlTool):
    found = step_problems(await tool.facts(DOCUMENTS))
    assert [p for p in found if p.code == "send-constant-field"] == []


async def test_a_broken_line_of_the_example_is_named_by_the_check(tool: OpenSysmlTool):
    broken = FORM.replace("first answer then takeOrder;", "first answer then takeNothing;")
    assert broken != FORM
    assert await tool.check(_example_documents(broken)) != ()


async def test_the_example_brings_in_only_allowed_libraries(tool: OpenSysmlTool):
    facts = await tool.facts(_example_documents())
    assert facts.libraries <= ALLOWED_LIBRARIES


async def test_the_example_stays_valid_and_keeps_its_ids_when_ids_are_added(tool: OpenSysmlTool):
    documents = _example_documents()
    first = await tool.add_ids(documents, project_id="repo_1", new_id=_counter("el_a"))
    again = await tool.add_ids(first, project_id="repo_1", new_id=_counter("el_b"))
    assert await tool.check(again) == ()
    assert "el_b" not in "".join(d.text for d in again)  # a second pass adds none
    assert await _ids_of(tool, first) == await _ids_of(tool, again)


async def test_the_systems_port_and_bind_the_instructions_show_are_valid(tool: OpenSysmlTool):
    assert await tool.check(_example_documents(system=True)) == ()


def test_the_instructions_show_the_example_that_is_held_here():
    assert BEHAVIOR.after is not None
    instructions = BEHAVIOR.after.instructions
    assert FORM in instructions
    assert SYSTEM_PORT in instructions
    assert SYSTEM_BIND in instructions


@pytest.mark.parametrize("form", OTHER_FORMS)
async def test_a_form_brings_in_only_allowed_libraries(tool: OpenSysmlTool, form: str):
    facts = await tool.facts(_with_library(SysmlDocument("Billing.sysml", OTHER_FORMS[form])))
    assert facts.libraries <= ALLOWED_LIBRARIES


@pytest.mark.parametrize("form", OTHER_FORMS)
async def test_a_form_is_valid(tool: OpenSysmlTool, form: str):
    documents = _with_library(SysmlDocument("Billing.sysml", OTHER_FORMS[form]))
    assert await tool.check(documents) == ()


@pytest.mark.parametrize("form", OTHER_FORMS)
async def test_a_form_stays_valid_when_ids_are_added(tool: OpenSysmlTool, form: str):
    documents = _with_library(SysmlDocument("Billing.sysml", OTHER_FORMS[form]))
    first = await tool.add_ids(documents, project_id="repo_1", new_id=_counter("el_a"))
    again = await tool.add_ids(first, project_id="repo_1", new_id=_counter("el_b"))
    assert await tool.check(again) == ()
    assert "el_b" not in "".join(d.text for d in again)
