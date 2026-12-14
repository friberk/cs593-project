"""Changing the code graph changes what MAGE accepts of a part's crossings (plan-g2's T18, the
proof of T10's rules, spec section 7).

The toy's model as the structure pass leaves it is held to the crossings of every part's boundary
(`crossing-unanswered`, `statement-unneeded`), with the real OpenSysML tool reading its facts and
the real run files folding the frozen graph's relations onto each part's files. Each test alters a
copy of that model, or a copy of the frozen `graph.json`, in the test: the toy repository and its
scripted derivation are untouched.

In the toy, Payments' code calls Billing's: Billing has a crossing "in" from Payments, Payments one
"out" to Billing. Billing states its crossing through its port `invoices`
(`BILLING_CROSSING`), because when Billing is cut nothing else answers it. Once Payments is cut,
its port `invoices : ~Billing::InvoicePort` refers to Billing's own definition, and a reference
between the two sides answers both crossings; so the statement is what answers Billing's crossing
only in a model where that reference is gone (Payments' port typed by a port definition of its
own, and the root's connection of the two ports taken out with it).
"""

from collections.abc import Mapping

import pytest
from mage_infra.testing.toy_derivation import BILLING_CROSSING
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure"})
"""The duties that hold once the structure pass has run."""

BILLING = "Billing::Billing"
PAYMENTS = "Payments::Payments"
BOOKSHOP_FILE = "Bookshop.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_FILE = "Bookshop/Payments.sysml"

INVOICING = "        connection invoicing connect payments.invoices to billing.invoices;\n"
BILLING_PORT = "        port invoices : InvoicePort;\n"
PAYMENTS_PORT = "port invoices : ~Billing::InvoicePort;"
PAYMENTS_OWN_PORT = "port invoices : OrderPort;"
PAYMENTS_PACKAGE = "package Payments {\n"
ORDER_PORT = """\
package Payments {
    port def OrderPort {
        doc /* What Payments hands out for an order, in its own terms. */
        out attribute total : ScalarValues::Real;
    }

"""
NAMED = 'other = "Payments::Payments"; direction = "in";'
REASON = "Payments hands each paid order over through a queue the index cannot see."

PAYMENTS_UNANSWERED = ("crossing-unanswered", PAYMENTS)
BILLING_UNANSWERED = ("crossing-unanswered", BILLING)
UNTIED = ("relation-untied", "Bookshop::Bookshop")


def stated(files: Mapping[str, str], statement: str) -> Model:
    """The model with Billing's statement replaced by `statement`, written in its place."""
    return edited(
        files, BILLING_FILE, BILLING_CROSSING, f"        @Mage::Crossing {{ {statement} }}\n"
    )


def without_the_reference(files: Mapping[str, str]) -> Model:
    """Payments' port typed by a port definition of Payments' own, and the root's connection of
    the two ports taken out: valid, and no declaration of Payments refers to one of Billing's."""
    own = edited(
        edited(files, BOOKSHOP_FILE, INVOICING, ""), PAYMENTS_FILE, PAYMENTS_PORT, PAYMENTS_OWN_PORT
    )
    return edited(own, PAYMENTS_FILE, PAYMENTS_PACKAGE, ORDER_PORT)


async def test_every_crossing_of_the_toys_model_is_answered(toy: Toy) -> None:
    assert BILLING_CROSSING in the_toys_model()[BILLING_FILE]
    assert await toy.problems(the_toys_model(), toy.graph, held=HELD, crossings=True) == []


async def test_without_the_relations_billings_statement_is_unneeded_and_payments_has_no_crossing(
    toy: Toy,
) -> None:
    graph = toy.without_relations()

    crossings = {part.part: part.crossings for part in await toy.crossings(the_toys_model(), graph)}
    assert crossings[PAYMENTS] == ()
    assert crossings[BILLING] == ()
    assert await toy.problems(the_toys_model(), graph, held=HELD, crossings=True) == [
        ("connection-unbacked", "Bookshop::Bookshop::invoicing"),
        ("statement-unneeded", BILLING),
    ]


async def test_in_the_toys_model_payments_reference_answers_billings_crossing_too(
    toy: Toy,
) -> None:
    model = edited(the_toys_model(), BILLING_FILE, BILLING_CROSSING, "")

    assert await toy.problems(model, toy.graph, held=HELD, crossings=True) == []


async def test_with_payments_port_typed_by_its_own_definition_only_billings_statement_answers(
    toy: Toy,
) -> None:
    """Payments' crossing is unanswered (its port no longer refers to Billing), and the pair is
    untied at the root; Billing's crossing is answered by its statement alone."""
    model = without_the_reference(the_toys_model())

    assert await toy.problems(model, toy.graph, held=HELD, crossings=True) == [
        PAYMENTS_UNANSWERED,
        UNTIED,
    ]


@pytest.mark.parametrize(
    ("statement", "answered"),
    [
        pytest.param(None, False, id="no statement"),
        pytest.param(NAMED, False, id="neither a port nor a reason"),
        pytest.param(f'{NAMED} reason = "{REASON}";', True, id="a reason"),
        pytest.param(f'{NAMED} through = "bills";', False, id="a port Billing does not have"),
    ],
)
async def test_billings_statement_answers_its_crossing_by_a_port_it_has_or_a_reason(
    toy: Toy, statement: str | None, answered: bool
) -> None:
    base = without_the_reference(the_toys_model())
    model = (
        edited(base, BILLING_FILE, BILLING_CROSSING, "")
        if statement is None
        else stated(base, statement)
    )

    found = await toy.problems(model, toy.graph, held=HELD, crossings=True)

    unanswered = [] if answered else [BILLING_UNANSWERED]
    assert found == [*unanswered, PAYMENTS_UNANSWERED, UNTIED]


@pytest.mark.parametrize(
    ("definition", "answered"),
    [
        pytest.param("Billing::InvoicePort", True, id="a port definition of Billing's"),
        pytest.param("Billing::Invoice", False, id="no port definition"),
    ],
)
async def test_without_its_port_billings_crossing_is_answered_by_the_port_mage_will_write(
    toy: Toy, definition: str, answered: bool
) -> None:
    base = edited(without_the_reference(the_toys_model()), BILLING_FILE, BILLING_PORT, "")
    model = stated(base, f'{NAMED} through = "invoices"; definition = "{definition}";')

    found = await toy.problems(model, toy.graph, held=HELD, crossings=True)

    unanswered = [] if answered else [BILLING_UNANSWERED]
    assert found == [*unanswered, PAYMENTS_UNANSWERED, UNTIED]
