"""The model and the code graph decide what code writes (taming the turns, 3.14, spec section 7).

A turn's hooks (`prepare`, `scaffolds`, `refusals`) complete what an agent leaves to code, played
here as the runner plays them (`toy_model.scaffold_edits`: the one function that applies them),
with the real OpenSysML tool reading the model's facts and writing the edits, and the real run
files folding the frozen graph's relations onto the parts' files. Each test alters a copy of the
toy's model, or a copy of the frozen `graph.json`, in the test: the toy repository and its
scripted derivation are untouched.

Where the model decides, taking a line out of the model changes what is written (the system's
parts tree, a piece's usage, a perform, a verify, a satisfy, an extra port that makes the model
ambiguous); where the graph decides, taking the Payments-to-Billing relations out of the graph
changes what is written (the root's connection). A typed answer that code cannot act on is not
written: it is refused, in a sentence the agent is sent.
"""

from collections.abc import Mapping

import pytest
from mage_core.sysml import (
    AddBind,
    AddConnection,
    AddPackage,
    AddPart,
    AddPerform,
    AddPort,
    SysmlDocument,
)
from mage_infra.testing.toy_derivation import (
    BILLING_BEHAVIOR_TURN,
    BILLING_CUT_TURN,
    PAYMENTS_BEHAVIOR_TURN,
    PAYMENTS_CONNECT_TURN,
    PAYMENTS_CUT_TURN,
    ROOT_CONNECT_TURN,
    ROOT_REQUIREMENTS_TURN,
    SYSTEM,
    TURNS,
    ToyTurn,
)
from mage_infra.testing.toy_model import (
    Model,
    Toy,
    edited,
    the_toys_finished_model,
    the_toys_model,
)

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"verification", "requirements"})
"""The duties that hold once the step 5 passes have run."""

BOOKSHOP_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
BILLING_VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"

BILLING_USAGE = "        part billing : Billing::Billing;\n"
PAYMENTS_USAGE = "        part payments : Payments::Payments;\n"
INVOICING = "        connection invoicing connect payments.invoices to billing.invoices;\n"
BILLING_PORT = "        port invoices : InvoicePort;\n"
PAYMENTS_PORT = "        port invoices : ~Billing::InvoicePort;\n"
USES_BILLING = (
    '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; '
    'through = "invoices"; definition = "Billing::InvoicePort"; }\n'
)
USES_BILLING_BY_AN_ITEM = USES_BILLING.replace("Billing::InvoicePort", "Billing::Invoice")
USES_GATEWAY_BY_THE_SAME_PORT = (
    '        @Mage::Crossing { other = "Gateway::Gateway"; direction = "out"; '
    'through = "invoices"; definition = "Gateway::ChargePort"; }\n'
)
CHECKOUT_USAGE = "        part checkout : Checkout;\n"
CHECKOUT_INVOICES_BIND = "        bind checkout.invoices = invoices;\n"
CHECKOUT_REQUESTS_BIND = "        bind checkout.paymentRequests = paymentRequests;\n"
CHARGING = "        connection charging connect checkout.gateway to gateway.charges;\n"
BILLING_PERFORM = (
    "        perform action issueInvoice : IssueInvoice {\n"
    "            in port invoices = Billing::invoices;\n"
    "        }\n"
)
PAYMENTS_PERFORMS = (
    "        perform action chargeOrder : ChargeOrder {\n"
    "            in port paymentRequests = Checkout::paymentRequests;\n"
    "            in port gateway = Checkout::gateway;\n"
    "            in port invoices = Checkout::invoices;\n"
    "        }\n"
    "        perform action refund : Refund {\n"
    "            in port paymentRequests = Checkout::paymentRequests;\n"
    "            in port gateway = Checkout::gateway;\n"
    "        }\n"
)
CHECKOUT_GATEWAY_PORT = "        port gateway : ~Gateway::ChargePort;\n"
CHECKOUT_DEFINITION_END = CHECKOUT_GATEWAY_PORT + "    }\n"
FOURTH_REQUIREMENT = """\
    requirement def InvoiceNumbersAreAssigned {
        doc /* The system shall give each invoice a number. */
        @Mage::Source { path = "tests/test_billing.py"; \
quote = "issue_invoice_assigns_an_invoice_number"; }
    }
    requirement invoiceNumbersAreAssigned : InvoiceNumbersAreAssigned;

"""

TURN = {turn.name: turn for turn in TURNS}


def turn_named(name: str) -> ToyTurn:
    return TURN[name]


def without(files: Mapping[str, str], file: str, *lines: str) -> Model:
    """A copy of `files` whose `file` lacks each of `lines`, each exactly once."""
    left = dict(files)
    for line in lines:
        left = edited(left, file, line, "")
    return left


# the system turn: the parts tree and the context, from the model


async def test_the_system_turn_writes_the_parts_tree_where_the_model_leaves_it_out(
    toy: Toy,
) -> None:
    model = without(the_toys_model(), BOOKSHOP_FILE, BILLING_USAGE, PAYMENTS_USAGE, INVOICING)

    done = await toy.hooks(model, turn_named(SYSTEM))

    assert done.refused == ()
    assert done.written == (
        AddPart(BOOKSHOP_FILE, "Bookshop::Bookshop", "billing", "Billing::Billing"),
        AddPart(BOOKSHOP_FILE, "Bookshop::Bookshop", "payments", "Payments::Payments"),
    )
    facts = await toy.tool.facts(list(done.documents))
    assert ("Bookshop::Bookshop::billing", "Billing::Billing") in facts.references
    assert ("Bookshop::Bookshop::payments", "Payments::Payments") in facts.references


async def test_a_main_part_the_model_gains_gets_its_usage_in_the_system(toy: Toy) -> None:
    shipping = (
        "package Shipping {\n    part def Shipping {\n        doc /* Ships orders. */\n    }\n}\n"
    )
    model = {**the_toys_model(), "Bookshop/Shipping.sysml": shipping}

    done = await toy.hooks(model, turn_named(SYSTEM))

    assert done.written == (
        AddPart(BOOKSHOP_FILE, "Bookshop::Bookshop", "shipping", "Shipping::Shipping"),
    )


async def test_a_main_part_used_under_another_name_gets_no_second_usage(toy: Toy) -> None:
    model = edited(the_toys_model(), BOOKSHOP_FILE, "part billing :", "part invoicer :")
    model = edited(model, BOOKSHOP_FILE, "to billing.invoices", "to invoicer.invoices")

    done = await toy.hooks(model, turn_named(SYSTEM))

    assert done.written == ()


# the cutting and connecting turns of Payments: a piece's usage, from the model; its bind and its
# connection, from the model and the graph


def payments_without_checkout(files: Mapping[str, str]) -> Model:
    """`files` without Payments' usage of Checkout, and without the lines that name the usage (a
    model that names a usage nobody wrote cannot be read, so code could not complete it)."""
    names_it = [
        line
        for line in (CHARGING, CHECKOUT_INVOICES_BIND, CHECKOUT_REQUESTS_BIND)
        if line in files[PAYMENTS_FILE]
    ]
    return without(files, PAYMENTS_FILE, CHECKOUT_USAGE, *names_it)


async def test_the_cutting_turn_writes_a_pieces_usage_where_the_model_leaves_it_out(
    toy: Toy,
) -> None:
    whole = the_toys_model()
    model = payments_without_checkout(whole)

    done = await toy.hooks(model, turn_named(PAYMENTS_CUT_TURN))

    assert done.refused == ()
    assert done.written == (AddPart(PAYMENTS_FILE, "Payments::Payments", "checkout", "Checkout"),)


async def test_the_connecting_turn_writes_the_connection_back_after_the_cut_wrote_the_usage(
    toy: Toy,
) -> None:
    whole = the_toys_model()
    cut = await toy.hooks(payments_without_checkout(whole), turn_named(PAYMENTS_CUT_TURN))

    done = await toy.hooks(cut.model, turn_named(PAYMENTS_CONNECT_TURN))

    assert done.refused == ()
    assert [edit.name for edit in done.written if isinstance(edit, AddConnection)] == [
        "checkoutGateway"
    ]
    assert await toy.problems(done.model, toy.graph) == await toy.problems(whole, toy.graph)


async def test_the_behavior_turn_writes_the_binds_where_the_model_leaves_them_out(
    toy: Toy,
) -> None:
    whole = the_toys_finished_model()
    model = without(whole, PAYMENTS_FILE, CHECKOUT_INVOICES_BIND, CHECKOUT_REQUESTS_BIND)

    done = await toy.hooks(model, turn_named(PAYMENTS_BEHAVIOR_TURN))

    assert done.refused == ()
    assert done.written == (
        AddBind(PAYMENTS_FILE, "Payments::Payments", "checkout.invoices", "invoices"),
        AddBind(PAYMENTS_FILE, "Payments::Payments", "checkout.paymentRequests", "paymentRequests"),
    )
    assert await toy.problems(done.model, toy.graph, held=HELD) == await toy.problems(
        whole, toy.graph, held=HELD
    )


async def test_the_roots_connection_is_written_where_the_graph_relates_the_pair(toy: Toy) -> None:
    model = without(the_toys_model(), BOOKSHOP_FILE, INVOICING)

    done = await toy.hooks(model, turn_named(ROOT_CONNECT_TURN))

    assert done.written == (
        AddConnection(
            BOOKSHOP_FILE,
            "Bookshop::Bookshop",
            "paymentsInvoices",
            "payments.invoices",
            "billing.invoices",
        ),
    )
    assert await toy.problems(done.model, toy.graph) == []


async def test_the_roots_connection_is_not_written_once_the_graph_no_longer_relates_the_pair(
    toy: Toy,
) -> None:
    model = without(the_toys_model(), BOOKSHOP_FILE, INVOICING)

    done = await toy.hooks(model, turn_named(ROOT_CONNECT_TURN), toy.without_relations())

    assert done.written == ()
    assert done.refused == ()
    assert done.model == model


async def test_the_connection_between_checkout_and_gateway_follows_the_graph_too(
    toy: Toy,
) -> None:
    cut = await toy.hooks(
        payments_without_checkout(the_toys_model()), turn_named(PAYMENTS_CUT_TURN)
    )
    unrelated = toy.without_relations("services/payments/*.py", "services/payments/gateway/")

    related = await toy.hooks(cut.model, turn_named(PAYMENTS_CONNECT_TURN))
    apart = await toy.hooks(cut.model, turn_named(PAYMENTS_CONNECT_TURN), unrelated)

    def connections(edits: tuple[object, ...]) -> list[str]:
        return [edit.name for edit in edits if isinstance(edit, AddConnection)]

    assert connections(related.written) == ["checkoutGateway"]
    assert connections(apart.written) == []


# the cutting turns: a port, from the crossing statement the model holds


async def test_a_port_the_crossing_statement_names_is_written_as_the_statement_says(
    toy: Toy,
) -> None:
    model = without(the_toys_model(), BILLING_FILE, BILLING_PORT)
    model = without(model, BOOKSHOP_FILE, INVOICING)

    done = await toy.hooks(model, turn_named(BILLING_CUT_TURN))

    assert done.refused == ()
    assert done.written == (
        AddPort(BILLING_FILE, "Billing::Billing", "invoices", "InvoicePort", False),
    )


async def test_a_port_for_a_crossing_out_is_written_conjugated(toy: Toy) -> None:
    model = edited(the_toys_model(), PAYMENTS_FILE, PAYMENTS_PORT, USES_BILLING)
    model = without(model, BOOKSHOP_FILE, INVOICING)

    done = await toy.hooks(model, turn_named(PAYMENTS_CUT_TURN))

    assert done.refused == ()
    assert done.written == (
        AddPort(PAYMENTS_FILE, "Payments::Payments", "invoices", "Billing::InvoicePort", True),
    )


async def test_two_statements_that_type_one_port_differently_write_no_port(toy: Toy) -> None:
    model = edited(
        the_toys_model(), PAYMENTS_FILE, PAYMENTS_PORT, USES_BILLING + USES_GATEWAY_BY_THE_SAME_PORT
    )
    model = without(model, BOOKSHOP_FILE, INVOICING)

    assert await toy.tool.facts([SysmlDocument(path, text) for path, text in model.items()])

    done = await toy.hooks(model, turn_named(PAYMENTS_CUT_TURN))

    assert done.written == ()
    assert done.refused == ()  # no edit was tried and refused: the scaffold decided not to write


async def test_a_statement_whose_definition_is_no_port_definition_is_refused_for_the_agent(
    toy: Toy,
) -> None:
    model = edited(
        the_toys_model(), PAYMENTS_FILE, PAYMENTS_PORT, PAYMENTS_PORT + USES_BILLING_BY_AN_ITEM
    )

    done = await toy.hooks(model, turn_named(PAYMENTS_CUT_TURN))

    assert done.written == ()
    (sentence,) = done.refused
    assert "answered by your port invoices" in sentence
    assert "cannot be right" in sentence


# the behavior turns: a perform, from the model; ambiguity writes nothing


async def test_billings_perform_is_written_back_when_the_model_leaves_it_out(toy: Toy) -> None:
    whole = the_toys_finished_model()
    model = without(whole, BILLING_FILE, BILLING_PERFORM)
    assert ("action-unperformed", "Billing::IssueInvoice") in await toy.problems(
        model, toy.graph, held=HELD
    )

    done = await toy.hooks(model, turn_named(BILLING_BEHAVIOR_TURN))

    assert done.refused == ()
    assert done.written == (
        AddPerform(
            BILLING_FILE,
            "Billing::Billing",
            "issueInvoice",
            "IssueInvoice",
            (("invoices", "Billing::invoices"),),
        ),
    )
    assert await toy.problems(done.model, toy.graph, held=HELD) == await toy.problems(
        whole, toy.graph, held=HELD
    )


async def test_a_second_port_of_the_same_type_makes_the_performs_ambiguous_and_none_is_written(
    toy: Toy,
) -> None:
    whole = the_toys_finished_model()
    model = without(whole, PAYMENTS_FILE, PAYMENTS_PERFORMS)
    written = (await toy.hooks(model, turn_named(PAYMENTS_BEHAVIOR_TURN))).written
    assert {edit.name for edit in written if isinstance(edit, AddPerform)} == {
        "chargeOrder",
        "refund",
    }
    ambiguous = edited(
        model,
        PAYMENTS_FILE,
        CHECKOUT_DEFINITION_END,
        CHECKOUT_GATEWAY_PORT + "        port spareGateway : ~Gateway::ChargePort;\n" + "    }\n",
    )

    done = await toy.hooks(ambiguous, turn_named(PAYMENTS_BEHAVIOR_TURN))

    assert done.written == ()
    assert ("action-unperformed", "Payments::ChargeOrder") in await toy.problems(
        ambiguous, toy.graph, held=HELD
    )


# the requirements turn: a verify from a quoted test, a satisfy from a typed answer, the step
# file's package; and the answer code cannot act on, refused


async def test_a_requirement_quoted_from_a_test_gets_its_usage_and_the_cases_verify(
    toy: Toy,
) -> None:
    whole = the_toys_finished_model()
    first_use_case = "    use case def PayForAnOrder {"
    model = edited(whole, REQUIREMENTS_FILE, first_use_case, FOURTH_REQUIREMENT + first_use_case)
    # the requirement's usage is the one thing the quoted text leaves out, as the agent leaves it
    model = edited(
        model,
        REQUIREMENTS_FILE,
        "    requirement invoiceNumbersAreAssigned : InvoiceNumbersAreAssigned;\n",
        "",
    )

    done = await toy.hooks(model, turn_named(ROOT_REQUIREMENTS_TURN))

    assert done.refused == ()
    text = done.model
    assert (
        "requirement invoiceNumbersAreAssigned : InvoiceNumbersAreAssigned;"
        in text[REQUIREMENTS_FILE]
    )
    assert text[BILLING_VERIFICATION_FILE].count("verify BookshopRequirements::") == 2
    assert (
        "verify BookshopRequirements::invoiceNumbersAreAssigned;"
        in (text[BILLING_VERIFICATION_FILE])
    )
    again = await toy.hooks(done.model, turn_named(ROOT_REQUIREMENTS_TURN))
    assert again.written == ()


async def test_a_satisfy_by_a_piece_is_written_by_its_parts_usage_of_it(toy: Toy) -> None:
    result = {
        "summary": "s",
        "satisfies": [
            {"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Checkout"}
        ],
        "verifies": [],
    }

    done = await toy.hooks(
        the_toys_finished_model(), turn_named(ROOT_REQUIREMENTS_TURN), result=result
    )

    assert done.refused == ()
    assert (
        "satisfy chargeCanBeRefunded by Payments::Payments::checkout;"
        in (done.model[REQUIREMENTS_FILE])
    )


async def test_a_verify_the_result_names_is_written_into_the_cases_objective(toy: Toy) -> None:
    result = {
        "summary": "s",
        "satisfies": [],
        "verifies": [
            {
                "case": "BillingVerification::InvoiceNumbering",
                "requirement": "BookshopRequirements::ChargeCanBeRefunded",
            }
        ],
    }

    done = await toy.hooks(
        the_toys_finished_model(), turn_named(ROOT_REQUIREMENTS_TURN), result=result
    )

    assert done.refused == ()
    assert (
        "verify BookshopRequirements::chargeCanBeRefunded;"
        in (done.model[BILLING_VERIFICATION_FILE])
    )


async def test_a_satisfy_by_a_piece_its_part_does_not_use_is_refused_in_a_sentence_for_the_agent(
    toy: Toy,
) -> None:
    result = {
        "summary": "s",
        "satisfies": [
            {"requirement": "BookshopRequirements::ChargeCanBeRefunded", "by": "Payments::Checkout"}
        ],
        "verifies": [],
    }
    model = payments_without_checkout(the_toys_finished_model())

    done = await toy.hooks(model, turn_named(ROOT_REQUIREMENTS_TURN), result=result)

    assert done.written == ()
    (sentence,) = done.refused
    assert sentence.startswith("Payments::Checkout has no usage")


async def test_the_step_files_package_is_written_before_the_agent_and_not_over_one_there(
    toy: Toy,
) -> None:
    structure = the_toys_model()

    before = await toy.hooks(structure, turn_named(ROOT_REQUIREMENTS_TURN), kind="prepare")
    there = await toy.hooks(
        the_toys_finished_model(), turn_named(ROOT_REQUIREMENTS_TURN), kind="prepare"
    )

    assert before.written == (AddPackage(REQUIREMENTS_FILE, "BookshopRequirements"),)
    assert there.written == ()
    assert there.refused == ()
