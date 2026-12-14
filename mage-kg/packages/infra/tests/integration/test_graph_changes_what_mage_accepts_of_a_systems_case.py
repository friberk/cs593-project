"""Changing the code graph changes what MAGE accepts of the system's verification case, for a test
file the graph relates to no code (the requirements and views design, section 7; rulings R30).

The toy gets one more test file, `tests/test_http.py`, kept by the walk and added to a copy of its
frozen graph with one test function and no relation to any code: a test that asserts an HTTP
response through a web framework's dispatch, which the graph does not see. It reaches no part, so
it is the system's. The toy's finished model, with the system's case of that file added, is held
to the exact checks of the whole model as
`test_graph_changes_what_mage_accepts_of_a_verification_case.py` holds it, with the real OpenSysML
tool and the real run files.

The case says why the graph does not see what the test checks (`@Mage::NotInGraph` with a
reason): then MAGE accepts it and lists it apart. Without the reason, or with an empty one, it is
unbacked; without the case the file is untied, and a statement that it verifies nothing unties
it. Once the graph relates the file to Billing's code, the reason is a statement MAGE does not
need, and the same case without it passes.
"""

from pathlib import Path

import pytest
from mage_infra.testing.toy_model import (
    BILLING_CODE,
    Model,
    Toy,
    the_toys_finished_model,
    with_a_relation,
)

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
"""The duties that hold once the requirements pass has run."""

HTTP_TEST = "tests/test_http.py"
SYSTEMS_FILE = "Bookshop/BookshopVerification.sysml"
SYSTEMS_CASE = "BookshopVerification::FrontPageIsServed"
REASON = (
    "The test sends its request through the web framework's dispatch, which calls the page's "
    "handler: the code graph does not see that call."
)
CASE = """\
package BookshopVerification {
    verification def FrontPageIsServed {
        doc /* A request for the shop's front page is answered with the page. */
        @Mage::Realization { path = "tests/test_http.py"; }
        @Mage::Source { path = "tests/test_http.py"; quote = "assert response.status_code == 200"; }
%s        subject bookshop : Bookshop::Bookshop;
    }
}
"""
NOT_IN_GRAPH = '        @Mage::NotInGraph { reason = "%s"; }\n'
HTTP_TEXT = (
    "def test_front_page_is_served(client) -> None:\n"
    '    response = client.get("/")\n'
    "    assert response.status_code == 200\n"
)
NOT_VERIFYING = """\
package BookshopVerification {
    @Mage::NotVerifying { path = "tests/test_http.py"; reason = "It holds a stand-in client."; }
}
"""

UNBACKED = [("verification-unbacked", SYSTEMS_CASE)]
UNNEEDED = [("statement-unneeded", SYSTEMS_CASE)]
UNTIED = [("test-untied", HTTP_TEST)]


def stated(reason: str | None) -> Model:
    """The toy's finished model with the system's case of the HTTP test, saying `reason` in a
    `@Mage::NotInGraph` (None: no statement)."""
    text = CASE % ("" if reason is None else NOT_IN_GRAPH % reason)
    return {**the_toys_finished_model(), SYSTEMS_FILE: text}


@pytest.fixture
def blind(toy: Toy) -> tuple[Toy, Path]:
    """The toy with `tests/test_http.py` kept and in a copy of its graph, related to no code."""
    return toy.with_a_test_file(HTTP_TEST, "test_front_page_is_served", HTTP_TEXT)


async def test_the_systems_case_that_says_why_the_graph_does_not_see_its_test_passes(
    blind: tuple[Toy, Path],
) -> None:
    toy, graph = blind

    assert HTTP_TEST in toy.frozen(graph).tests
    assert await toy.problems(stated(REASON), graph, held=HELD) == []


async def test_the_case_is_listed_apart_as_verified_by_a_reading(blind: tuple[Toy, Path]) -> None:
    toy, graph = blind

    found = await toy.findings(stated(REASON), graph)

    assert found.unseen == (f"{SYSTEMS_CASE}: {HTTP_TEST} ({REASON})",)


async def test_without_a_reason_the_systems_case_is_unbacked(blind: tuple[Toy, Path]) -> None:
    toy, graph = blind

    assert await toy.problems(stated(None), graph, held=HELD) == UNBACKED
    assert await toy.problems(stated(""), graph, held=HELD) == UNBACKED
    assert await toy.problems(stated("   "), graph, held=HELD) == UNBACKED


async def test_without_the_case_the_test_file_is_untied_and_a_statement_unties_it(
    blind: tuple[Toy, Path],
) -> None:
    toy, graph = blind
    without = the_toys_finished_model()
    with_statement = {**without, SYSTEMS_FILE: NOT_VERIFYING}

    assert await toy.problems(without, graph, held=HELD) == UNTIED
    assert await toy.problems(with_statement, graph, held=HELD) == []


async def test_once_the_graph_relates_the_test_to_code_the_reason_is_not_needed(
    blind: tuple[Toy, Path],
) -> None:
    toy, graph = blind
    reaching = with_a_relation(
        graph, toy.folder / "graph-http-reaches-billing.json", HTTP_TEST, BILLING_CODE
    )

    assert await toy.problems(stated(REASON), reaching, held=HELD) == UNNEEDED
    assert await toy.problems(stated(None), reaching, held=HELD) == []
