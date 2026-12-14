"""Changing the code graph changes what an agent is shown of it (the graph evidence design, section
7): the same model with another graph gives another text.

On the toy's finished model and its frozen graph, with the real run files folding the graph's
relations and the real OpenSysML tool reading the model's facts, the evidence an agent is shown is
the pure words of `mage_modeling.evidence` over what the run files answer. The Payments-to-Billing
relations taken out of a copy of the graph (as `test_graph_changes_what_mage_accepts.py` does)
leave Billing out of Payments' boundary. The toy's folders are shown as the graph relates them.
"""

import re

import pytest
from mage_infra.testing.toy_derivation import BILLING_CROSSING, BOOKSHOP_SEPARATE
from mage_infra.testing.toy_model import Toy, edited, the_toys_model, with_a_relation

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PAYMENTS = "Payments::Payments"
DECLARED = "What each part your part uses declares now:"
IN_A_PIECE = "its code lies in your piece"
NEEDED = "The pairs that need a reason why they are separate pieces:"


async def test_the_boundary_of_payments_lists_billing_with_the_calls_from_payments(
    toy: Toy,
) -> None:
    text = await toy.boundary_text(the_toys_model(), PAYMENTS, toy.graph)

    assert "- Your part uses `Billing::Billing`" in text
    assert "  - services/payments/api.py charge_order() calls services/billing.py" in text


async def test_the_pieces_text_of_payments_lists_the_ports_of_gateway_and_checkout(
    toy: Toy,
) -> None:
    text = await toy.pairs_text(the_toys_model(), PAYMENTS, toy.graph)

    ports = text.split("\n\nThe ports of your pieces:\n", 1)[1]
    assert "- `Gateway::Gateway`: `charges : Gateway::ChargePort`" in ports
    assert "- `Payments::Checkout`: `gateway : ~Gateway::ChargePort`" in ports


async def test_the_boundary_of_billing_lists_no_test_file(toy: Toy) -> None:
    """A test file is no part's code: the toy's tests that call Billing are shown only by the
    `tests` evidence, never as code in no part that uses Billing."""
    text = await toy.boundary_text(the_toys_model(), "Billing::Billing", toy.graph)

    assert "tests/" not in text
    assert "- Code in no part uses your part" not in text
    assert "- `Payments::Payments` uses your part" in text


async def test_without_those_relations_in_the_graph_billing_is_not_listed(toy: Toy) -> None:
    text = await toy.boundary_text(the_toys_model(), PAYMENTS, toy.without_relations())

    # Payments' code relates to nothing else once those relations are gone: its gateway is one of
    # its own files, and its test file is no code that crosses, so the boundary has no crossing at
    # all, and says so
    assert (
        text == "The code graph has no relation between your part's code and the rest of the code."
    )


async def test_the_toys_folders_text_lists_the_folders_the_graph_relates(toy: Toy) -> None:
    text = await toy.folders_text(toy.graph)

    lines = text.splitlines()
    assert lines[0].endswith("12 of them between files of two different folders.")
    assert lines[1] == "The pairs of folders, the most related first:"
    # the folder of the payments code and the one of its gateway, the heaviest pair, then the
    # services folder (billing) and the payments folder; the tests' folder is no code to cover
    assert lines[2].startswith("- `services/payments` (4 files) and `services/payments/gateway`")
    assert any(
        line.startswith("- `services` (1 file) and `services/payments` (4 files)") for line in lines
    )
    assert "`tests`" not in text


async def test_without_those_relations_in_the_graph_the_folders_text_loses_the_services_pair(
    toy: Toy,
) -> None:
    text = await toy.folders_text(toy.without_relations())

    lines = text.splitlines()
    assert lines[0] == (
        "The code graph has 34 relations between two code files, 9 of them between files of two "
        "different folders."
    )  # the real graph has 37 and 12: the three relations between Billing and Payments are gone
    assert lines[2].startswith("- `services/payments` (4 files) and `services/payments/gateway`")
    assert not any(line.startswith("- `services` (1 file)") for line in lines)


async def test_the_boundary_of_payments_says_what_ports_billing_declares(toy: Toy) -> None:
    text = await toy.boundary_text(the_toys_model(), PAYMENTS, toy.graph)

    assert (
        f"\n\n{DECLARED}\n- `Billing::Billing`: its ports `invoices` (`Billing::InvoicePort`)"
        in text
    )


async def test_with_billings_port_taken_out_of_the_model_payments_is_told_billing_has_none(
    toy: Toy,
) -> None:
    without_the_port = edited(
        edited(
            the_toys_model(),
            "Bookshop/Billing.sysml",
            "        port invoices : InvoicePort;\n",
            "",
        ),
        "Bookshop.sysml",  # the connection that joined Payments' port to the one taken out
        "        connection invoicing connect payments.invoices to billing.invoices;\n",
        "",
    )

    text = await toy.boundary_text(without_the_port, PAYMENTS, toy.graph)

    assert "- `Billing::Billing`: no port yet. A port of yours that uses it waits:" in text
    assert "its ports" not in text


async def test_payments_boundary_says_no_crossing_lies_in_a_piece_while_the_gateway_crosses_nothing(
    toy: Toy,
) -> None:
    text = await toy.boundary_text(the_toys_model(), PAYMENTS, toy.graph)

    assert IN_A_PIECE not in text


async def test_a_gateway_call_to_billing_beside_paymentss_own_is_not_said_to_lie_in_the_gateway(
    toy: Toy,
) -> None:
    """Payments' own code calls Billing too, so the crossing is Payments' to answer, wholly: the
    evidence does not say it lies in the piece (mtk-p6m.66)."""
    graph = with_a_relation(
        toy.graph,
        toy.folder / "graph-with-gateway-calling-billing.json",
        "services/payments/gateway/client.py",
        "services/billing.py",
    )

    text = await toy.boundary_text(the_toys_model(), PAYMENTS, graph)

    assert IN_A_PIECE not in text
    assert "- Your part uses `Billing::Billing`: 4 relations" in text


def relations_of(shape: str, file: str) -> int:
    """The count the shape's most related files give `file`; 0 when it is not among them."""
    found = re.search(rf"^- `{re.escape(file)}`: (\d+) relations?$", shape, re.MULTILINE)
    return int(found[1]) if found else 0


async def test_the_roots_shape_lists_billing_among_the_most_related_files_with_its_count(
    toy: Toy,
) -> None:
    text = await toy.shape_text(the_toys_model(), None, toy.graph)

    assert text.splitlines()[0] == (
        "Your part's code (the repository's, at the system): 9 files, with 6 classes, 13 "
        "functions and 0 other symbols."
    )
    assert "- `services/billing.py`: 3 relations" in text.splitlines()
    assert "tests/" not in text  # a test file is no part of the code that is shaped


async def test_without_those_relations_in_the_graph_billings_count_falls_by_three(
    toy: Toy,
) -> None:
    before = await toy.shape_text(the_toys_model(), None, toy.graph)
    after = await toy.shape_text(the_toys_model(), None, toy.without_relations())

    assert relations_of(before, "services/billing.py") == 3
    assert relations_of(after, "services/billing.py") == 0  # the three were all it had
    assert relations_of(after, "services/payments/api.py") == (
        relations_of(before, "services/payments/api.py") - 3
    )


async def test_the_shape_of_payments_counts_only_the_files_its_patterns_match(toy: Toy) -> None:
    text = await toy.shape_text(the_toys_model(), PAYMENTS, toy.graph)

    assert text.splitlines()[0].startswith(
        "Your part's code (the repository's, at the system): 8 files, "
    )
    assert "- `services/billing.py`" not in text.splitlines()
    assert "1 file beyond your part" in text  # community 0 holds billing.py too


# What the model answers of each crossing, and of the pairs of pieces that need a reason.

REFERENCE = "the reference Payments::Payments::invoices -> Billing::InvoicePort"
BILLING_FILE = "Bookshop/Billing.sysml"
BILLING_PORT = "        port invoices : InvoicePort;\n"
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BOOKSHOP_FILE = "Bookshop.sysml"


def without_the_reference(files: dict[str, str]) -> dict[str, str]:
    """Payments' port typed by a port definition of Payments' own, and the root's connection of
    the two ports taken out: no declaration of Payments refers to one of Billing's, so Billing's
    statement is all that answers its crossing."""
    own = edited(
        edited(
            files,
            BOOKSHOP_FILE,
            "        connection invoicing connect payments.invoices to billing.invoices;\n",
            "",
        ),
        PAYMENTS_FILE,
        "port invoices : ~Billing::InvoicePort;",
        "port invoices : OrderPort;",
    )
    return edited(
        own,
        PAYMENTS_FILE,
        "package Payments {\n",
        "package Payments {\n    port def OrderPort {\n        doc /* Hands out an order. */\n"
        "        out attribute total : ScalarValues::Real;\n    }\n\n",
    )


async def test_billings_boundary_shows_its_crossing_answered_by_paymentss_reference(
    toy: Toy,
) -> None:
    text = await toy.boundary_text(the_toys_model(), "Billing::Billing", toy.graph)

    head = next(line for line in text.splitlines() if line.startswith("- `Payments::Payments`"))
    assert head.endswith(f"; answered by {REFERENCE}")


async def test_billings_boundary_shows_its_crossing_answered_by_the_port_invoices(toy: Toy) -> None:
    text = await toy.boundary_text(
        without_the_reference(the_toys_model()), "Billing::Billing", toy.graph
    )

    head = next(line for line in text.splitlines() if line.startswith("- `Payments::Payments`"))
    assert head.endswith("; answered by the port invoices (Billing::InvoicePort)")


async def test_without_billings_statement_its_boundary_shows_the_statement_to_write(
    toy: Toy,
) -> None:
    model = edited(without_the_reference(the_toys_model()), BILLING_FILE, BILLING_CROSSING, "")

    text = await toy.boundary_text(model, "Billing::Billing", toy.graph)

    head = next(line for line in text.splitlines() if line.startswith("- `Payments::Payments`"))
    assert "; not answered: " in head
    assert (
        '@Mage::Crossing { other = "Payments::Payments"; direction = "in"; '
        'through = "..."; definition = "..."; }'
    ) in head
    assert (
        '@Mage::Crossing { other = "Payments::Payments"; direction = "in"; reason = "..."; }'
    ) in head


async def test_with_billings_port_usage_removed_the_statements_port_is_to_be_written_by_mage(
    toy: Toy,
) -> None:
    model = edited(without_the_reference(the_toys_model()), BILLING_FILE, BILLING_PORT, "")

    text = await toy.boundary_text(model, "Billing::Billing", toy.graph)

    head = next(line for line in text.splitlines() if line.startswith("- `Payments::Payments`"))
    assert head.endswith(
        "; answered by the port invoices (Billing::InvoicePort), to be written by MAGE"
    )


async def test_a_reason_for_billings_crossing_sends_the_reader_to_the_files_of_its_example(
    toy: Toy,
) -> None:
    model = edited(
        without_the_reference(the_toys_model()),
        BILLING_FILE,
        BILLING_CROSSING,
        '        @Mage::Crossing { other = "Payments::Payments"; direction = "in"; '
        'reason = "A queue the index cannot see."; }\n',
    )

    text = await toy.boundary_text(model, "Billing::Billing", toy.graph)

    assert '; answered by your stated reason: "A queue the index cannot see."' in text
    (read,) = [line for line in text.splitlines() if "Read before you accept:" in line]
    assert "`services/billing.py`" in read
    assert "`services/payments/api.py`" in read


async def test_the_roots_pieces_text_lists_billing_and_payments_as_a_pair_that_needs_a_reason(
    toy: Toy,
) -> None:
    model = edited(the_toys_model(), BOOKSHOP_FILE, BOOKSHOP_SEPARATE, "")

    text = await toy.pieces_text(model, "Bookshop::Bookshop", toy.graph)

    needed = text.split(f"{NEEDED}\n", 1)[1]
    assert needed.startswith("- Billing and Payments: not stated\n  - Read before you accept: ")
    assert "`services/billing.py`" in needed


async def test_the_roots_pieces_text_shows_the_reason_the_toy_states_for_that_pair(
    toy: Toy,
) -> None:
    text = await toy.pieces_text(the_toys_model(), "Bookshop::Bookshop", toy.graph)

    needed = text.split(f"{NEEDED}\n", 1)[1]
    assert needed.startswith("- Billing and Payments: stated: Billing numbers and issues")
    assert "  - Read before you accept: `services/payments/api.py`, `services/billing.py`" in needed


async def test_without_those_relations_the_roots_pieces_text_has_no_pair_that_needs_a_reason(
    toy: Toy,
) -> None:
    text = await toy.pieces_text(the_toys_model(), "Bookshop::Bookshop", toy.without_relations())

    assert f"{NEEDED} none." in text
