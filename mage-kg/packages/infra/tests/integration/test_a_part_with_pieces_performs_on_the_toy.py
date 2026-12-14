"""A part with pieces may perform the action that arrives at it (rulings R40), on the toy.

On the first real runs on Java (2026-11-30) the structure pass published a part with a piece and
the request arrived at that part; the exact checks refused the perform there, and the behavior
turn, which may not change what structure published, performed the action on a part the request
never reaches. Here Payments, which has two pieces, performs an action of its own at
`paymentRequests`, the port a `bind` also joins to Checkout's: the exact checks of the behavior
pass accept it, read by the real OpenSysML tool. A part's own actions are specified as a module of
their own (`PaymentsOwn`, G5) where the skeleton follows them; at a port bound to a piece too,
whose messages could be either's, they are not: the specification's generator names the action as
left out of Payments' composition and of the system's, with that reason, writes no module of it,
and still specifies Gateway and Checkout under it and composes them.
"""

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_derivation import BEHAVIOR_TURNS, STRUCTURE_TURNS
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_model
from mage_modeling.specs.generate import generated_files, left_out, not_specified, unwritten

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PAYMENTS_FILE = "Bookshop/Payments.sysml"
PAYMENTS = "Payments::Payments"
AUDIT = "Payments::Audit"
LEFT_OUT = (
    f"{PAYMENTS}'s own actions ({AUDIT}) are not specified: {PAYMENTS}::paymentRequests is where "
    f"{PAYMENTS}'s own actions take and send their messages, and it is bound to "
    "Payments::Checkout::paymentRequests too: whose messages it carries cannot be told, a form the "
    "specification does not follow yet: the part is not specified."
)
AUDIT_DEF = """\
    action def Audit {
        doc /* Way in: an order to pay arriving at Payments itself, answered as done. */
        @Mage::Realization { path = "services/payments/api.py"; }
        in port paymentRequests : PaymentRequestsPort;
        action takeOrder accept order : OrderToPay via paymentRequests;
        action answer send true via paymentRequests;
        first start then takeOrder;
        first takeOrder then answer;
        first answer then takeOrder;
    }

    part def Checkout {
"""
AUDIT_PERFORM = """\
        bind checkout.paymentRequests = paymentRequests;
        perform action audit : Audit {
            in port paymentRequests = Payments::paymentRequests;
        }
"""


def with_payments_performing() -> Model:
    model = the_toys_model((*STRUCTURE_TURNS, *BEHAVIOR_TURNS))
    model = edited(model, PAYMENTS_FILE, "    part def Checkout {\n", AUDIT_DEF)
    return edited(
        model,
        PAYMENTS_FILE,
        "        bind checkout.paymentRequests = paymentRequests;\n",
        AUDIT_PERFORM,
    )


async def test_a_perform_by_a_part_with_pieces_passes_the_behavior_pass(toy: Toy) -> None:
    found = await toy.problems(with_payments_performing(), toy.graph, held=held_in("behavior"))

    assert found == []


async def test_its_action_is_left_out_of_every_composition_that_holds_it(toy: Toy) -> None:
    model = with_payments_performing()
    facts = await toy.tool.facts([SysmlDocument(path, model[path]) for path in sorted(model)])

    assert [(r.where, r.reason) for r in left_out(PAYMENTS, facts)] == [(PAYMENTS, LEFT_OUT)]
    assert [(r.where, r.reason) for r in left_out("Bookshop::Bookshop", facts)] == [
        ("Bookshop::Bookshop", LEFT_OUT)
    ]
    assert not_specified(PAYMENTS, facts) == ()
    assert unwritten(PAYMENTS, facts) == ()


async def test_the_pieces_under_it_are_specified_as_before(toy: Toy) -> None:
    model = with_payments_performing()
    facts = await toy.tool.facts([SysmlDocument(path, model[path]) for path in sorted(model)])

    assert not_specified("Gateway::Gateway", facts) == ()
    assert left_out("Gateway::Gateway", facts) == ()
    gateway = [f.path for f in generated_files("Gateway::Gateway", facts, (), {})]
    assert "Bookshop/Payments/Gateway/GatewayState.tla" in gateway
    checkout = [f.path for f in generated_files(PAYMENTS, facts, (), {})]
    assert "Bookshop/Payments/CheckoutState.tla" in checkout
    assert not [path for path in checkout if "PaymentsOwn" in path]
    assert not_specified("Bookshop::Bookshop", facts) == ()
