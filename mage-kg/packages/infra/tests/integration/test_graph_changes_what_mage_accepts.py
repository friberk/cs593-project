"""Changing the code graph changes what MAGE accepts of a model (the graph-first design, section 7).

The toy's finished model (every write and edit of the stand-in agents' script, applied in order)
is held to the two exact checks of a connecting turn, `relation-untied` and `connection-unbacked`,
with the real OpenSysML tool reading its facts and the real run files folding the frozen graph's
relations onto the pieces' files. Each test alters a copy of that model, or a copy of the frozen
`graph.json`, in the test: the toy repository and its scripted derivation are untouched.

In the toy the root's pair is Billing and Payments: the graph relates them (Checkout calls
billing), and the model ties them twice over, by the root's `invoicing` connection and by
Payments' port `invoices : ~Billing::InvoicePort`, which refers to Billing's own definition. A
reference is a tie, so taking the connection out leaves the pair tied: that is where the exact
check ends and the grader's judgement of whether the reference is enough begins.
"""

from collections.abc import Mapping

import pytest
from mage_infra.testing.toy_derivation import BOOKSHOP_CONNECTED, BOOKSHOP_DOC
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure"})
"""The duties that hold once the structure pass has run."""

ROOT = "Bookshop::Bookshop"
BOOKSHOP_FILE = "Bookshop.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"

INVOICING = "connection invoicing connect payments.invoices to billing.invoices;"
INVOICES_PORT = "port invoices : ~Billing::InvoicePort;"
PAYMENTS_OWN_PORT = "port invoices : OrderPort;"
PAYMENTS_PACKAGE = "package Payments {\n"
ORDER_PORT = """\
package Payments {
    port def OrderPort {
        doc /* What Payments hands out for an order, in its own terms. */
        out attribute total : ScalarValues::Real;
    }

"""
NOT_CONNECTED = (
    '        @Mage::NotConnected { one = "Payments"; other = "Billing"; reason = "%s"; }\n'
)
NOT_IN_GRAPH = (
    ' {\n            @Mage::NotInGraph { reason = "%s"; }\n        }'  # replaces the `;` of a usage
)
REASON = "The framework hands each paid order over, which the index cannot see."

UNBACKED = [("connection-unbacked", f"{ROOT}::invoicing")]
UNTIED = [("relation-untied", ROOT)]


def without_the_connection(files: Mapping[str, str]) -> Model:
    return edited(files, BOOKSHOP_FILE, BOOKSHOP_CONNECTED, BOOKSHOP_DOC)


def without_the_reference_too(files: Mapping[str, str]) -> Model:
    """Payments' port typed by a definition of Payments' own, and no connection: valid, and no
    declaration of Payments refers to one of Billing's."""
    own = edited(without_the_connection(files), PAYMENTS_FILE, INVOICES_PORT, PAYMENTS_OWN_PORT)
    return edited(own, PAYMENTS_FILE, PAYMENTS_PACKAGE, ORDER_PORT)


async def test_the_toys_model_with_its_real_graph_passes_both_checks(toy: Toy) -> None:
    assert await toy.problems(the_toys_model(), toy.graph, held=HELD) == []


async def test_without_the_relations_in_the_graph_the_connection_is_unbacked(toy: Toy) -> None:
    assert await toy.problems(the_toys_model(), toy.without_relations(), held=HELD) == UNBACKED


async def test_without_only_the_connection_the_pair_is_still_tied_by_a_reference(
    toy: Toy,
) -> None:
    model = without_the_connection(the_toys_model())

    assert INVOICES_PORT in model[PAYMENTS_FILE]  # the reference to Billing's own port definition
    assert await toy.problems(model, toy.graph, held=HELD) == []


async def test_without_the_reference_too_the_pair_is_untied(toy: Toy) -> None:
    model = without_the_reference_too(the_toys_model())

    assert await toy.problems(model, toy.graph, held=HELD) == UNTIED
    assert (
        await toy.problems(model, toy.without_relations(), held=HELD) == []
    )  # the graph relates nothing


async def test_a_stated_reason_clears_each_problem_and_a_blank_one_does_not(toy: Toy) -> None:
    unbacked = the_toys_model()
    untied = without_the_reference_too(unbacked)

    def backed(reason: str) -> Model:
        return edited(unbacked, BOOKSHOP_FILE, INVOICING, INVOICING[:-1] + NOT_IN_GRAPH % reason)

    def stated(reason: str) -> Model:
        return edited(untied, BOOKSHOP_FILE, BOOKSHOP_DOC, BOOKSHOP_DOC + NOT_CONNECTED % reason)

    without = toy.without_relations()
    assert await toy.problems(backed(REASON), without, held=HELD) == []
    assert await toy.problems(backed(""), without, held=HELD) == UNBACKED
    assert await toy.problems(backed("   "), without, held=HELD) == UNBACKED
    assert await toy.problems(stated(REASON), toy.graph, held=HELD) == []
    assert await toy.problems(stated(""), toy.graph, held=HELD) == UNTIED
    assert await toy.problems(stated("   "), toy.graph, held=HELD) == UNTIED


async def test_a_statement_for_the_related_pair_is_unneeded_once_the_graph_does_not_relate_it(
    toy: Toy,
) -> None:
    untied = without_the_reference_too(the_toys_model())
    stated = edited(untied, BOOKSHOP_FILE, BOOKSHOP_DOC, BOOKSHOP_DOC + NOT_CONNECTED % REASON)

    assert await toy.problems(stated, toy.graph, held=HELD) == []
    assert await toy.problems(stated, toy.without_relations(), held=HELD) == [
        ("statement-unneeded", ROOT)
    ]


# A wait for a piece stands only while the result names that piece in `again` (plan-g3 3.17)

WAITING = '@Mage::NotConnected { one = "Billing"; other = "Payments"; reason = "%s"; }'


def waiting(reason: str) -> Model:
    """The toy's model with the root's `invoicing` connection replaced by a statement that the
    pair is not connected, for `reason`: the pair stays tied by Payments' reference to Billing."""
    return edited(the_toys_model(), BOOKSHOP_FILE, INVOICING, WAITING % reason)


async def test_a_wait_for_billing_stands_while_billing_is_named_in_again(toy: Toy) -> None:
    model = waiting("waits for Billing to add a port")

    assert await toy.problems(model, toy.graph, again=frozenset({"Billing"}), held=HELD) == []
    assert await toy.problems(model, toy.graph, again=frozenset(), held=HELD) == [
        ("wait-unnamed", ROOT)
    ]


async def test_a_reason_that_does_not_wait_stands_whatever_again_names(toy: Toy) -> None:
    model = waiting(REASON)

    assert await toy.problems(model, toy.graph, again=frozenset({"Billing"}), held=HELD) == []
    assert await toy.problems(model, toy.graph, again=frozenset(), held=HELD) == []
