"""A send that fixes a Boolean or enumeration field of `new T(...)` to one literal is refused
unless another send of the same action through the same port gives that field another value on
another path of a `decide` (ruling R43, point 3).

On copies of the toy's finished model, read by the real OpenSysML tool and held to the exact
checks:
- the toy's finished model passes;
- changing `Payments::Refund` to return `RefundOutcome(succeeded = false)` (as toy-5 did) is
  refused with `send-constant-field`;
- adding a `decide` on the provider's outcome with a `succeeded = true` send and a
  `succeeded = false` send clears it;
- leaving `succeeded` out of `new RefundOutcome()` also clears it;
- an enumeration literal without a decision is refused, and distinct enum literals per branch of
  a `decide` clear it;
- an action left unchanged from what an earlier pass published is not judged.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = held_in("requirements")
PAYMENTS_FILE = "Bookshop/Payments.sysml"
CODE = "send-constant-field"
REFUND = "Payments::Refund"

PORT_MARKER = "    port def PaymentRequestsPort {\n"
OUTCOME_TYPES = """\
    enum def RefundStatus {
        enum refunded;
        enum declined;
    }

    item def RefundOutcome {
        doc /* Whether a refund succeeded and its status. */
        attribute succeeded : ScalarValues::Boolean;
        attribute status : RefundStatus;
    }

"""
DONE_OUT = "        out attribute done : ScalarValues::Boolean;\n"
DONE_AND_OUTCOME_OUT = DONE_OUT + "        out item refundOutcome : RefundOutcome;\n"

REFUND_TAIL = """\
        action answer send takeOutcome.ok via paymentRequests;
        first start then takeRequest;
        first takeRequest then askRefund;
        first askRefund then takeOutcome;
        first takeOutcome then answer;
        first answer then takeRequest;
"""


def with_refund_tail(tail: str) -> Model:
    model = edited(
        the_toys_finished_model(),
        PAYMENTS_FILE,
        PORT_MARKER,
        OUTCOME_TYPES + PORT_MARKER,
    )
    model = edited(model, PAYMENTS_FILE, DONE_OUT, DONE_AND_OUTCOME_OUT)
    return edited(model, PAYMENTS_FILE, REFUND_TAIL, tail)


async def test_the_toys_finished_model_has_no_constant_send_field(toy: Toy) -> None:
    found = await toy.problems(the_toys_finished_model(), toy.graph, held=HELD)

    assert [p for p in found if p[0] == CODE] == []


async def test_sending_a_constant_boolean_field_is_refused_and_a_decision_or_omission_clears_it(
    toy: Toy,
) -> None:
    constant = with_refund_tail(
        "        action answer send new RefundOutcome(succeeded = false) via paymentRequests;\n"
        "        first start then takeRequest;\n"
        "        first takeRequest then askRefund;\n"
        "        first askRefund then takeOutcome;\n"
        "        first takeOutcome then answer;\n"
        "        first answer then takeRequest;\n"
    )
    decided = with_refund_tail(
        "        decide refunded;\n"
        "        action answerOk send new RefundOutcome(succeeded = true) via paymentRequests;\n"
        "        action answerFail send new RefundOutcome(succeeded = false) via paymentRequests;\n"
        "        first start then takeRequest;\n"
        "        first takeRequest then askRefund;\n"
        "        first askRefund then takeOutcome;\n"
        "        first takeOutcome then refunded;\n"
        "        first refunded if takeOutcome.ok then answerOk;\n"
        "        first refunded if not takeOutcome.ok then answerFail;\n"
        "        first answerOk then takeRequest;\n"
        "        first answerFail then takeRequest;\n"
    )
    omitted = with_refund_tail(
        "        action answer send new RefundOutcome() via paymentRequests;\n"
        "        first start then takeRequest;\n"
        "        first takeRequest then askRefund;\n"
        "        first askRefund then takeOutcome;\n"
        "        first takeOutcome then answer;\n"
        "        first answer then takeRequest;\n"
    )

    assert await toy.problems(constant, toy.graph, held=HELD) == [(CODE, f"{REFUND}::answer")]
    assert await toy.problems(decided, toy.graph, held=HELD) == []
    assert await toy.problems(omitted, toy.graph, held=HELD) == []
    # unchanged from what an earlier pass published: not judged
    assert await toy.problems(constant, toy.graph, held=HELD, published=constant) == []


async def test_sending_a_constant_enum_field_is_refused_and_distinct_enum_branches_clear_it(
    toy: Toy,
) -> None:
    constant = with_refund_tail(
        "        action answer send new RefundOutcome(status = RefundStatus::declined) "
        "via paymentRequests;\n"
        "        first start then takeRequest;\n"
        "        first takeRequest then askRefund;\n"
        "        first askRefund then takeOutcome;\n"
        "        first takeOutcome then answer;\n"
        "        first answer then takeRequest;\n"
    )
    decided = with_refund_tail(
        "        decide refunded;\n"
        "        action answerOk send new RefundOutcome(status = RefundStatus::refunded) "
        "via paymentRequests;\n"
        "        action answerFail send new RefundOutcome(status = RefundStatus::declined) "
        "via paymentRequests;\n"
        "        first start then takeRequest;\n"
        "        first takeRequest then askRefund;\n"
        "        first askRefund then takeOutcome;\n"
        "        first takeOutcome then refunded;\n"
        "        first refunded if takeOutcome.ok then answerOk;\n"
        "        first refunded if not takeOutcome.ok then answerFail;\n"
        "        first answerOk then takeRequest;\n"
        "        first answerFail then takeRequest;\n"
    )

    assert await toy.problems(constant, toy.graph, held=HELD) == [(CODE, f"{REFUND}::answer")]
    assert await toy.problems(decided, toy.graph, held=HELD) == []
