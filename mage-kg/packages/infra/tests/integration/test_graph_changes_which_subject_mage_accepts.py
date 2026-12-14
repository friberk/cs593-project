"""Changing the code graph changes which subject MAGE accepts of a verification case (the
requirements and views design, section 7).

A case's subject is what its tests reach most: of the part whose verification file holds it and
the pieces modelled in place in that part's file (at the system, the system's definition alone),
the one with the most relations from the case's test files, then the one with the fewest files.
The toy's finished model is held to the exact checks of the whole model, with the duties that
hold once the requirements pass has run, the real OpenSysML tool reading its facts and the real
run files folding the frozen graph's relations from each test file.

In the toy, every relation of `tests/test_payments.py` into Payments lands in the files of
`Checkout`, a piece Payments models in place (`services/payments/*.py`), so Payments' case has
`Payments::Checkout` as its subject. A relation from that test into the gateway's code, which
Payments holds and Checkout does not, makes Payments the part its tests reach most.
"""

import pytest
from mage_infra.testing.toy_model import Toy, edited, the_toys_finished_model, with_a_relation

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
"""The duties that hold once the requirements pass has run."""

PAYMENTS_CASE = "PaymentsVerification::ChargingAndRefunding"
PAYMENTS_TEST = "tests/test_payments.py"
VERIFICATION_FILE = "Bookshop/PaymentsVerification.sysml"
BY_CHECKOUT = "subject checkout : Payments::Checkout;"
BY_PAYMENTS = "subject payments : Payments::Payments;"
GATEWAY_CODE = "services/payments/gateway/client.py"

NOT_REACHED_MOST = [("subject-not-reached-most", PAYMENTS_CASE)]


async def test_payments_case_passes_with_the_piece_its_tests_reach_as_its_subject(
    toy: Toy,
) -> None:
    model = the_toys_finished_model()

    assert BY_CHECKOUT in model[VERIFICATION_FILE]
    assert await toy.problems(model, toy.graph, held=HELD) == []


async def test_retyped_by_the_part_that_holds_the_piece_the_case_is_refused(toy: Toy) -> None:
    model = edited(the_toys_finished_model(), VERIFICATION_FILE, BY_CHECKOUT, BY_PAYMENTS)

    assert await toy.problems(model, toy.graph, held=HELD) == NOT_REACHED_MOST


async def test_with_a_relation_from_the_test_into_the_gateway_the_part_is_the_subject(
    toy: Toy,
) -> None:
    graph = with_a_relation(toy.graph, toy.folder / "graph.json", PAYMENTS_TEST, GATEWAY_CODE)
    by_payments = edited(the_toys_finished_model(), VERIFICATION_FILE, BY_CHECKOUT, BY_PAYMENTS)

    assert await toy.problems(the_toys_finished_model(), graph, held=HELD) == NOT_REACHED_MOST
    assert await toy.problems(by_payments, graph, held=HELD) == []


async def test_without_the_relations_from_the_test_into_payments_only_the_case_is_unbacked(
    toy: Toy,
) -> None:
    graph = toy.without_relations(PAYMENTS_TEST, "services/payments/")

    assert await toy.problems(the_toys_finished_model(), graph, held=HELD) == [
        ("verification-unbacked", PAYMENTS_CASE)
    ]
