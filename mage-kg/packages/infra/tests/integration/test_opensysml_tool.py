import gc
import os
import subprocess
import threading
import warnings

import pytest
from mage_core.sysml import (
    ActionAttribute,
    Bind,
    DependencyTie,
    ModelFacts,
    PortTyping,
    SentField,
    Step,
    Succession,
    SuccessionGuard,
    SysmlDocument,
)
from mage_core.testing.sysml import DOCUMENTS, FakeSysmlTool, Ids, step_5, ties, with_text
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import the_toys_finished_model


def helpers() -> list[int]:
    """The pids of this process's `sysml-grpc` children."""
    listing = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    found: list[int] = []
    for row in listing.splitlines():
        pid, ppid, command = row.split(None, 2)
        if int(ppid) == os.getpid() and "sysml-grpc" in command:
            found.append(int(pid))
    return found


async def test_one_helper_process_serves_every_call_and_close_ends_it() -> None:
    tool = await OpenSysmlTool.start()
    try:
        await tool.check(DOCUMENTS)
        first = helpers()
        await tool.facts(DOCUMENTS)
        await tool.check(DOCUMENTS)

        assert len(first) == 1
        assert helpers() == first
    finally:
        await tool.close()

    assert helpers() == []


async def test_closing_leaves_no_pipe_of_the_helper_open() -> None:
    before = set(threading.enumerate())
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        tool = await OpenSysmlTool.start()
        await tool.check(DOCUMENTS)
        readers = [t for t in threading.enumerate() if t not in before and t.daemon]
        await tool.close()
        # the client's pipe readers end at the helper's exit; once they have, nothing but an
        # open pipe is left to report at collection
        for reader in readers:
            reader.join(timeout=10)
        del tool
        gc.collect()

    assert [str(w.message) for w in caught if w.category is ResourceWarning] == []


REDEFINING = """\
package Garage {
    part def Engine { doc /* Turns. */ }
    part def Car {
        doc /* Drives. */
        part engine : Engine;
    }
    part car : Car {
        part :>> engine;
        part :>> engine;
    }
}
"""


async def test_a_name_two_redefinitions_give_in_one_namespace_is_a_problem_at_the_second() -> None:
    # the fake reads no redefinition, so the case is the real tool's alone
    tool = await OpenSysmlTool.start()
    try:
        documents = [*DOCUMENTS, SysmlDocument("Garage.sysml", REDEFINING)]
        once = with_text(
            documents, "Garage.sysml", REDEFINING.replace("        part :>> engine;\n", "", 1)
        )

        problems = await tool.check(documents)

        assert [(p.path, p.line) for p in problems] == [("Garage.sysml", 9)]
        assert "Garage::car::engine is declared more than once" in problems[0].message
        assert await tool.check(once) == ()
        await tool.add_ids(once, project_id="garage", new_id=Ids())
    finally:
        await tool.close()


async def test_an_unnamed_connection_and_dependency_still_tie_by_their_positional_names() -> None:
    unnamed = ties(
        "        connection connect payments.invoices to billing.invoices;\n",
        "    dependency from Checks::Checks to Payments::Payments;\n",
    )
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(unnamed)
    finally:
        await tool.close()

    assert [(j.qualified_name, j.ends) for j in facts.joinings] == [
        ("Bookshop::Bookshop::@5", ("Payments::Payments", "Billing::Billing"))
    ]
    assert facts.dependencies == (
        DependencyTie("Bookshop::@1", "Checks::Checks", "Payments::Payments"),
    )


ANONYMOUS = (
    "        part : Checks::Checks {{ part a : Payments::Payments; part b : Billing::Billing; "
    "{tie} }}\n"
)
UNTOLD: dict[str, list[SysmlDocument]] = {
    "a connection in an anonymous usage": ties(
        ANONYMOUS.format(tie="connection c connect a to b;")
    ),
    "a dependency in an anonymous usage": ties(ANONYMOUS.format(tie="dependency dd from a to b;")),
    "a connection of three ends": ties(
        "        connection three connect (payments.invoices, billing.invoices, outside);\n"
    ),
    "a statement in an anonymous usage": ties(
        "        part : Checks::Checks { "
        '@Mage::NotConnected { one = "Checks"; other = "Billing"; reason = "r"; } }\n'
    ),
}
"""Valid ties the real tool gives no fact for (the fake refuses every one of them)."""


@pytest.mark.parametrize("case", sorted(UNTOLD))
async def test_a_tie_with_no_fact_to_give_gives_none_and_no_error(case: str) -> None:
    tool = await OpenSysmlTool.start()
    try:
        assert await tool.check(UNTOLD[case]) == ()
        facts = await tool.facts(UNTOLD[case])
    finally:
        await tool.close()

    assert (facts.joinings, facts.dependencies, facts.not_connected) == ((), (), ())


async def test_a_dependency_at_the_top_of_a_file_still_ties() -> None:
    top = SysmlDocument("Top.sysml", "dependency top from Checks::Checks to Payments::Payments;\n")
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts([*ties(), top])
    finally:
        await tool.close()

    assert facts.dependencies == (DependencyTie("top", "Checks::Checks", "Payments::Payments"),)


async def test_a_negated_satisfy_is_no_satisfaction() -> None:
    # the fake reads no `not satisfy`, so the case is the real tool's alone
    negated = "    not satisfy refundIsRecorded by Bookshop::Bookshop::payments;\n"
    tool = await OpenSysmlTool.start()
    try:
        assert await tool.check(step_5(negated)) == ()
        facts = await tool.facts(step_5(negated))
        plain = await tool.facts(step_5())
    finally:
        await tool.close()

    assert facts.satisfactions == plain.satisfactions


async def test_typed_ends_written_out_join_their_part_usages() -> None:
    typed_ends = (
        "        connection invoicing {\n"
        "            end part payer ::> payments;\n"
        "            end part payee ::> billing;\n"
        "        }\n"
    )
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(ties(typed_ends))
    finally:
        await tool.close()

    assert [j.ends for j in facts.joinings] == [("Payments::Payments", "Billing::Billing")]


async def test_a_connection_between_inherited_part_usages_has_no_ends_to_tell() -> None:
    inheriting = (
        "    part def Base {\n"
        "        doc /* A base. */\n"
        "        part p : Payments::Payments;\n"
        "        part q : Billing::Billing;\n"
        "    }\n"
        "    part def Derived :> Base {\n"
        "        doc /* Derived. */\n"
        "        connection c connect p.invoices to q.invoices;\n"
        "    }\n"
    )
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(ties(in_package=inheriting))
    finally:
        await tool.close()

    assert [(j.qualified_name, j.ends) for j in facts.joinings] == [
        ("Bookshop::Derived::c", (None, None))
    ]


async def the_toys_finished_facts() -> ModelFacts:
    tool = await OpenSysmlTool.start()
    try:
        return await tool.facts(
            [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
        )
    finally:
        await tool.close()


async def test_every_port_of_the_toy_has_its_typing() -> None:
    facts = await the_toys_finished_facts()

    assert facts.ports == (
        PortTyping("Billing::Billing::invoices", "Billing::InvoicePort", conjugated=False),
        PortTyping("Billing::IssueInvoice::invoices", "Billing::InvoicePort", conjugated=False),
        PortTyping(
            "Bookshop::Bookshop::paymentRequests", "Payments::PaymentRequestsPort", conjugated=False
        ),
        PortTyping("Gateway::Gateway::charges", "Gateway::ChargePort", conjugated=False),
        PortTyping("Gateway::HandleCharge::charges", "Gateway::ChargePort", conjugated=False),
        PortTyping("Payments::ChargeOrder::gateway", "Gateway::ChargePort", conjugated=True),
        PortTyping("Payments::ChargeOrder::invoices", "Billing::InvoicePort", conjugated=True),
        PortTyping(
            "Payments::ChargeOrder::paymentRequests",
            "Payments::PaymentRequestsPort",
            conjugated=False,
        ),
        PortTyping("Payments::Checkout::gateway", "Gateway::ChargePort", conjugated=True),
        PortTyping("Payments::Checkout::invoices", "Billing::InvoicePort", conjugated=True),
        PortTyping(
            "Payments::Checkout::paymentRequests", "Payments::PaymentRequestsPort", conjugated=False
        ),
        PortTyping("Payments::Payments::invoices", "Billing::InvoicePort", conjugated=True),
        PortTyping(
            "Payments::Payments::paymentRequests", "Payments::PaymentRequestsPort", conjugated=False
        ),
        PortTyping("Payments::Refund::gateway", "Gateway::ChargePort", conjugated=True),
        PortTyping(
            "Payments::Refund::paymentRequests", "Payments::PaymentRequestsPort", conjugated=False
        ),
    )


async def test_every_bind_of_the_toy_joins_its_two_ports() -> None:
    facts = await the_toys_finished_facts()

    assert facts.binds == (
        Bind(
            "Bookshop::Bookshop",
            "Bookshop.sysml",
            ("Payments::Payments::paymentRequests", "Bookshop::Bookshop::paymentRequests"),
        ),
        Bind(
            "Payments::Payments",
            "Bookshop/Payments.sysml",
            ("Payments::Checkout::invoices", "Payments::Payments::invoices"),
        ),
        Bind(
            "Payments::Payments",
            "Bookshop/Payments.sysml",
            ("Payments::Checkout::paymentRequests", "Payments::Payments::paymentRequests"),
        ),
    )


async def test_the_toys_connections_join_their_ports() -> None:
    facts = await the_toys_finished_facts()

    assert [(j.qualified_name, j.ports) for j in facts.joinings] == [
        (
            "Bookshop::Bookshop::invoicing",
            ("Payments::Payments::invoices", "Billing::Billing::invoices"),
        ),
        (
            "Payments::Payments::charging",
            ("Payments::Checkout::gateway", "Gateway::Gateway::charges"),
        ),
    ]


async def test_the_toys_finished_model_has_no_import() -> None:
    tool = await OpenSysmlTool.start()
    try:
        model = the_toys_finished_model()
        facts = await tool.facts([SysmlDocument(path, text) for path, text in model.items()])
    finally:
        await tool.close()

    assert facts.imports == ()


async def test_the_toys_directed_features_are_those_of_its_port_and_action_definitions() -> None:
    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(documents)
    finally:
        await tool.close()

    assert [
        (d.owner, d.name, d.direction, d.kind, d.type, d.conjugated) for d in facts.directed
    ] == [
        ("Billing::InvoicePort", "amount", "in", "attribute", "ScalarValues::Real", False),
        ("Billing::InvoicePort", "invoice", "out", "item", "Billing::Invoice", False),
        ("Billing::IssueInvoice", "invoices", "in", "port", "Billing::InvoicePort", False),
        ("Gateway::ChargePort", "charge", "in", "item", "Gateway::Charge", False),
        ("Gateway::ChargePort", "ok", "out", "attribute", "ScalarValues::Boolean", False),
        ("Gateway::HandleCharge", "charges", "in", "port", "Gateway::ChargePort", False),
        ("Payments::ChargeOrder", "gateway", "in", "port", "Gateway::ChargePort", True),
        ("Payments::ChargeOrder", "invoices", "in", "port", "Billing::InvoicePort", True),
        (
            "Payments::ChargeOrder",
            "paymentRequests",
            "in",
            "port",
            "Payments::PaymentRequestsPort",
            False,
        ),
        (
            "Payments::PaymentRequestsPort",
            "done",
            "out",
            "attribute",
            "ScalarValues::Boolean",
            False,
        ),
        ("Payments::PaymentRequestsPort", "order", "in", "item", "Payments::OrderToPay", False),
        (
            "Payments::PaymentRequestsPort",
            "refundRequest",
            "in",
            "item",
            "Payments::RefundRequest",
            False,
        ),
        ("Payments::Refund", "gateway", "in", "port", "Gateway::ChargePort", True),
        (
            "Payments::Refund",
            "paymentRequests",
            "in",
            "port",
            "Payments::PaymentRequestsPort",
            False,
        ),
    ]


async def test_the_toys_behavior_elements_have_their_kinds() -> None:
    documents = [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts(documents)
    finally:
        await tool.close()

    kinds = {e.qualified_name: e.kind for e in facts.elements}
    assert {
        kinds["Payments::ChargeOrder::takeOrder"],
        kinds["Payments::ChargeOrder::askCharge"],
        kinds["Payments::Checkout::chargeOrder"],
        kinds["Payments::ChargeOrder::charged"],
        kinds["BookshopRequirements::PayForAnOrder::chargeOrder"],
        kinds["Payments::ChargeOrder::takeOrder::order"],
        kinds["Payments::PaymentRequestsPort::order"],
    } == {"accept", "send", "perform", "decision", "action", "reference", "item"}
    assert "other" not in {
        kind
        for name, kind in kinds.items()
        if not name.startswith("Mage::") and "::payload" not in name
    }


FLOWS = """\
package Flows {
    item def Parcel { attribute weight : ScalarValues::Real; }
    part def Sender { out item parcel : Parcel; }
    part def Route {
        part a : Sender;
        part b : Sender;
        flow aToB of Parcel from a.parcel to b.parcel;
        message note of Parcel from a.parcel to b.parcel;
        succession flow later of Parcel from a.parcel to b.parcel;
    }
    state def Lamp {
        state off;
        state on;
        transition flip first off then on;
    }
}
"""


async def test_a_flow_a_message_a_state_def_a_state_and_a_transition_have_their_kinds() -> None:
    tool = await OpenSysmlTool.start()
    try:
        facts = await tool.facts([SysmlDocument("Flows.sysml", FLOWS)])
    finally:
        await tool.close()

    kinds = {e.qualified_name: e.kind for e in facts.elements}
    assert {
        name: kinds[name]
        for name in (
            "Flows::Route::aToB",
            "Flows::Route::note",
            "Flows::Route::later",
            "Flows::Lamp",
            "Flows::Lamp::on",
            "Flows::Lamp::flip",
            "Flows::Parcel::weight",
        )
    } == {
        "Flows::Route::aToB": "flow",
        "Flows::Route::note": "flow",
        "Flows::Route::later": "flow",
        "Flows::Lamp": "state def",
        "Flows::Lamp::on": "state",
        "Flows::Lamp::flip": "transition",
        "Flows::Parcel::weight": "attribute",
    }


async def the_facts_of(documents: list[SysmlDocument]) -> ModelFacts:
    tool = await OpenSysmlTool.start()
    try:
        return await tool.facts(documents)
    finally:
        await tool.close()


def the_toys_documents() -> list[SysmlDocument]:
    return [SysmlDocument(path, text) for path, text in the_toys_finished_model().items()]


async def test_the_steps_of_the_toys_actions_are_read_with_their_kinds_ports_and_payloads() -> None:
    # the fake cannot read `accept`, `send` or `decide`, so the steps are the real tool's alone
    facts = await the_facts_of(the_toys_documents())

    issue, charge, refund = "Billing::IssueInvoice", "Payments::ChargeOrder", "Payments::Refund"
    handle = "Gateway::HandleCharge"
    assert facts.steps == (
        Step(
            issue,
            "issue",
            "send",
            f"{issue}::invoices",
            None,
            sends="new Billing::Invoice",
            sent_fields=(SentField("total", None),),
        ),
        Step(issue, "takeRequest", "accept", f"{issue}::invoices", "ScalarValues::Real", "amount"),
        Step(handle, "answer", "send", f"{handle}::charges", None, sends="ok"),
        Step(handle, "takeCharge", "accept", f"{handle}::charges", "Gateway::Charge", "charge"),
        Step(charge, "answer", "send", f"{charge}::paymentRequests", None, sends="takeOutcome.ok"),
        Step(
            charge,
            "askCharge",
            "send",
            f"{charge}::gateway",
            None,
            sends="new Gateway::Charge",
            sent_fields=(SentField("amount", None), SentField("currency", None)),
        ),
        Step(
            charge,
            "askInvoice",
            "send",
            f"{charge}::invoices",
            None,
            sends="takeOrder.order.total",
        ),
        Step(charge, "charged", "decide", None, None),
        Step(charge, "takeInvoice", "accept", f"{charge}::invoices", "Billing::Invoice", "invoice"),
        Step(
            charge,
            "takeOrder",
            "accept",
            f"{charge}::paymentRequests",
            "Payments::OrderToPay",
            "order",
        ),
        Step(charge, "takeOutcome", "accept", f"{charge}::gateway", "ScalarValues::Boolean", "ok"),
        Step(refund, "answer", "send", f"{refund}::paymentRequests", None, sends="takeOutcome.ok"),
        Step(
            refund,
            "askRefund",
            "send",
            f"{refund}::gateway",
            None,
            sends="new Gateway::Charge",
            sent_fields=(SentField("amount", None), SentField("currency", None)),
        ),
        Step(refund, "takeOutcome", "accept", f"{refund}::gateway", "ScalarValues::Boolean", "ok"),
        Step(
            refund,
            "takeRequest",
            "accept",
            f"{refund}::paymentRequests",
            "Payments::RefundRequest",
            "request",
        ),
    )


async def test_the_successions_of_the_toys_actions_are_read_with_their_guards() -> None:
    facts = await the_facts_of(the_toys_documents())

    issue, charge, refund = "Billing::IssueInvoice", "Payments::ChargeOrder", "Payments::Refund"
    handle = "Gateway::HandleCharge"
    assert facts.successions == (
        Succession(issue, "issue", "takeRequest", guarded=False),
        Succession(issue, "start", "takeRequest", guarded=False),
        Succession(issue, "takeRequest", "issue", guarded=False),
        Succession(handle, "answer", "takeCharge", guarded=False),
        Succession(handle, "start", "takeCharge", guarded=False),
        Succession(handle, "takeCharge", "answer", guarded=False),
        Succession(charge, "answer", "takeOrder", guarded=False),
        Succession(charge, "askCharge", "takeOutcome", guarded=False),
        Succession(charge, "askInvoice", "takeInvoice", guarded=False),
        Succession(
            charge,
            "charged",
            "answer",
            guarded=True,
            guard=SuccessionGuard(("takeOutcome", "ok"), True, "not takeOutcome.ok"),
        ),
        Succession(
            charge,
            "charged",
            "askInvoice",
            guarded=True,
            guard=SuccessionGuard(("takeOutcome", "ok"), False, "takeOutcome.ok"),
        ),
        Succession(charge, "start", "takeOrder", guarded=False),
        Succession(charge, "takeInvoice", "answer", guarded=False),
        Succession(charge, "takeOrder", "askCharge", guarded=False),
        Succession(charge, "takeOutcome", "charged", guarded=False),
        Succession(refund, "answer", "takeRequest", guarded=False),
        Succession(refund, "askRefund", "takeOutcome", guarded=False),
        Succession(refund, "start", "takeRequest", guarded=False),
        Succession(refund, "takeOutcome", "answer", guarded=False),
        Succession(refund, "takeRequest", "askRefund", guarded=False),
    )


TAKE = """\
package Shop {
    item def Order { doc /* An order. */ }
    port def OrderPort {
        doc /* Where orders come in. */
        in item order : Order;
    }
    action def Take {
        doc /* Takes orders. */
        in port orders : OrderPort;
        action take accept order : Order via orders;
        action { action inner; }
        action anywhere accept other : Order;
        merge again;
        fork split;
        join joined;
        first start then take;
        first take then again;
        first again then split;
        first split then joined;
        first joined then done;
    }
    part def Shop {
        doc /* A shop. */
        action notAStep;
    }
}
"""
"""An action with each kind of node, an unnamed step with a step inside it, an accept with no
`via`, and an action usage in a part definition, which is no action's step."""


async def test_each_step_an_action_owns_is_read_with_its_kind_and_an_unnamed_one_by_its_place() -> (
    None
):
    facts = await the_facts_of([SysmlDocument("Shop.sysml", TAKE)])

    assert facts.steps == (
        Step("Shop::Take", "@3", "action", None, None),
        Step("Shop::Take", "again", "merge", None, None),
        Step("Shop::Take", "anywhere", "accept", None, "Shop::Order", "other"),
        Step("Shop::Take", "joined", "join", None, None),
        Step("Shop::Take", "split", "fork", None, None),
        Step("Shop::Take", "take", "accept", "Shop::Take::orders", "Shop::Order", "order"),
    )


async def test_successions_to_done_and_between_nodes_are_read() -> None:
    facts = await the_facts_of([SysmlDocument("Shop.sysml", TAKE)])

    assert facts.successions == (
        Succession("Shop::Take", "again", "split", guarded=False),
        Succession("Shop::Take", "joined", "done", guarded=False),
        Succession("Shop::Take", "split", "joined", guarded=False),
        Succession("Shop::Take", "start", "take", guarded=False),
        Succession("Shop::Take", "take", "again", guarded=False),
    )


async def test_the_fake_reports_an_accept_it_cannot_read_where_the_real_tool_reads_it() -> None:
    documents = [SysmlDocument("Shop.sysml", TAKE)]

    problems = await FakeSysmlTool().check(documents)

    assert ("Shop.sysml", 10) in [(p.path, p.line) for p in problems if "accept" in p.message]
    assert (await the_facts_of(documents)).steps != ()


TELL = """\
package Shop {
    item def Order { doc /* An order. */ }
    port def OrderPort {
        doc /* Where orders come in. */
        in item order : Order;
    }
    action def Tell {
        doc /* Tells. */
        in port orders : OrderPort;
        in item order : Order;
        action tell send order to orders;
        perform action again : Tell;
        first start then tell;
    }
}
"""


async def test_a_send_to_a_port_goes_via_none_and_another_kind_of_action_usage_is_other() -> None:
    facts = await the_facts_of([SysmlDocument("Shop.sysml", TELL)])

    assert facts.steps == (
        Step("Shop::Tell", "again", "other", None, None),
        Step("Shop::Tell", "tell", "send", None, None, sends="order"),
    )


async def test_an_action_of_a_library_package_has_no_steps_of_the_model() -> None:
    library = SysmlDocument(
        "Lib.sysml",
        "library package Lib {\n    action def Helper { action help; first start then help; }\n}\n",
    )

    facts = await the_facts_of([SysmlDocument("Shop.sysml", TELL), library])

    assert {s.action for s in (*facts.steps, *facts.successions)} == {"Shop::Tell"}


GUARDED = """\
package Shop {
    item def Order {
        doc /* An order. */
        attribute total : ScalarValues::Real;
    }
    port def OrderPort {
        doc /* Where orders come in. */
        in item order : Order;
    }
    action def Decide {
        doc /* Decides what to do with an order. */
        in port orders : OrderPort;
        attribute ok : ScalarValues::Boolean;
        action takeOrder accept order : Order via orders;
        decide check;
        action big;
        action small;
        action other;
        first start then takeOrder;
        first takeOrder then check;
        first check if takeOrder.order.total > 0 then big;
        first check if ok then small;
        first check if not ok then other;
    }
}
"""
"""A decision whose three guards are a comparison, an action's own attribute and its negation."""


async def test_a_guard_that_is_an_attribute_of_the_action_reads_it_with_no_step() -> None:
    facts = await the_facts_of([SysmlDocument("Shop.sysml", GUARDED)])

    guards = {(s.target, s.guard) for s in facts.successions if s.guarded}
    assert (
        "small",
        SuccessionGuard(("", "ok"), negated=False, text="ok"),
    ) in guards
    assert ("other", SuccessionGuard(("", "ok"), negated=True, text="not ok")) in guards


async def test_a_guard_that_is_no_feature_reads_nothing_and_keeps_its_text() -> None:
    facts = await the_facts_of([SysmlDocument("Shop.sysml", GUARDED)])

    big = next(s for s in facts.successions if s.target == "big")
    assert big.guard == SuccessionGuard(None, negated=False, text="takeOrder.order.total > 0")


async def test_a_succession_with_no_guard_has_none() -> None:
    facts = await the_facts_of([SysmlDocument("Shop.sysml", GUARDED)])

    assert [s.guard for s in facts.successions if not s.guarded] == [None, None]


async def test_the_one_attribute_an_action_of_the_toy_owns_is_gateways_ok() -> None:
    facts = await the_facts_of(the_toys_documents())

    assert facts.attributes == (
        ActionAttribute("Gateway::HandleCharge", "ok", "ScalarValues::Boolean"),
    )


SENT_LITERALS = """\
package Shared {
    enum def Status {
        enum ok;
        enum failed;
    }
    item def Outcome {
        attribute succeeded : ScalarValues::Boolean;
        attribute status : Status;
        attribute count : ScalarValues::Integer;
        attribute label : ScalarValues::String;
    }
}
"""
SENT_FIELDS_ACT = """\
package Shop {
    private import ScalarValues::*;
    private import Shared::Status::*;
    item def Req {
        attribute ok : ScalarValues::Boolean;
        attribute status : Shared::Status;
    }
    port def P {
        in item req : Req;
        out item outcome : Shared::Outcome;
    }
    action def Act {
        in port p : P;
        action take accept r : Req via p;
        action sendConst send new Shared::Outcome(
            label = "a, b = c",
            succeeded = false,
            status = Shared::Status::failed,
            count = 1
        ) via p;
        action sendImported send new Shared::Outcome(status = ok, succeeded = true) via p;
        action sendVar send new Shared::Outcome(
            succeeded = take.r.ok,
            status = take.r.status
        ) via p;
        action sendPositional send new Shared::Outcome(false, Shared::Status::ok) via p;
        action sendEmpty send new Shared::Outcome() via p;
        first start then take;
        first take then sendConst;
        first sendConst then sendImported;
        first sendImported then sendVar;
        first sendVar then sendPositional;
        first sendPositional then sendEmpty;
        first sendEmpty then take;
    }
}
"""


async def test_sent_fields_of_a_new_send_record_boolean_and_enum_literals_only() -> None:
    facts = await the_facts_of(
        [
            SysmlDocument("Shared.sysml", SENT_LITERALS),
            SysmlDocument("Shop.sysml", SENT_FIELDS_ACT),
        ]
    )
    by_name = {s.name: s.sent_fields for s in facts.steps if s.kind == "send"}

    assert by_name == {
        "sendConst": (
            SentField("count", None),
            SentField("label", None),
            SentField("status", "Shared::Status::failed"),
            SentField("succeeded", "false"),
        ),
        "sendImported": (
            SentField("status", "Shared::Status::ok"),
            SentField("succeeded", "true"),
        ),
        "sendVar": (
            SentField("status", None),
            SentField("succeeded", None),
        ),
        "sendPositional": (
            SentField("status", "Shared::Status::ok"),
            SentField("succeeded", "false"),
        ),
        "sendEmpty": (),
    }
