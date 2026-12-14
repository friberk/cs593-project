"""The gate sends a turn back for what lies in its own files, and sets aside what lies in another
part's (`mage_modeling.gate.verdict`).

The grader is handed the gate's own split of the same problems (`mage_modeling.gate.split`).

The toy's finished model (every write and edit of the stand-in agents' script applied in order) is
held to the exact checks of the whole model, with its facts read by the real OpenSysML tool, and
the gate routes each problem by the files it lies in against the turn's real writable patterns:
Billing's behavior turn writes `Bookshop/Billing.sysml` alone, and Payments' connecting turn
`Bookshop/Payments.sysml` alone, while its piece Gateway's file is
`Bookshop/Payments/Gateway.sysml`.
Each test alters a copy of that model in the test.
"""

from collections.abc import Mapping

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.gate import split, verdict
from mage_modeling.problems import Problem
from mage_modeling.recipe import PartRef
from mage_modeling.stages import STAGES

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

BILLING = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)
PAYMENTS = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)
GATEWAY_FILE = "Bookshop/Payments/Gateway.sysml"

BILLING_DOC = "        doc /* Issues an invoice for every order that has been paid. */\n"
PAYMENTS_DOC = (
    "        doc /* Takes payment for orders through the card provider, and refunds charges. */\n"
)
GATEWAY_TYPE = "attribute amount : ScalarValues::Real;"
GATEWAY_UNRESOLVED = "attribute amount : ScalarValues::NoSuchType;"


async def checked(toy: Toy, files: Mapping[str, str]) -> tuple[list[Problem], dict[str, str]]:
    """The exact checks of the whole model `files`, OpenSysML's errors among them, with the duties
    the toy's finished model is checked under (its last agent pass, requirements), and the model's
    packages by name with the file that declares each (`{}` when the facts cannot be read)."""
    documents = [SysmlDocument(path, files[path]) for path in sorted(files)]
    errors = await toy.tool.check(documents)
    facts = None if errors else await toy.tool.facts(documents)
    frozen = toy.frozen(toy.graph)
    problems = exact_checks(
        CheckInput(
            problems=errors,
            facts=facts,
            kept=frozen.kept,
            code=frozen.code,
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(files),
            tests=frozen.tests,
            held=held_in("requirements"),
        )
    )
    packages = (
        {}
        if facts is None
        else {
            element.qualified_name: element.document
            for element in facts.elements
            if element.kind == "package" and "::" not in element.qualified_name
        }
    )
    return list(problems), packages


async def billings_turn(toy: Toy, files: Model) -> tuple[str, str]:
    """The gate's verdict on Billing's behavior turn over the model `files`."""
    behavior = STAGES["behavior"].after
    assert behavior is not None
    problems, packages = await checked(toy, files)
    return verdict(
        problems,
        packages=packages,
        part_path=BILLING.path,
        writable=behavior.writable(BILLING),
        again=frozenset(),
    )


async def test_billings_turn_on_the_finished_model_is_clean(toy: Toy) -> None:
    problems, _ = await checked(toy, the_toys_finished_model())

    assert problems == []
    assert await billings_turn(toy, the_toys_finished_model()) == ("merge", "")


async def test_without_billings_doc_billings_turn_is_sent_back_with_doc_missing(toy: Toy) -> None:
    model = edited(the_toys_finished_model(), BILLING.file, BILLING_DOC, "")

    decision, text = await billings_turn(toy, model)

    assert decision == "back"
    assert "doc-missing Billing::Billing: " in text


async def test_without_payments_doc_billings_turn_merges_and_the_final_checks_hold_it(
    toy: Toy,
) -> None:
    model = edited(the_toys_finished_model(), PAYMENTS.file, PAYMENTS_DOC, "")

    problems, _ = await checked(toy, model)

    assert [(p.code, p.where) for p in problems] == [("doc-missing", "Payments::Payments")]
    assert await billings_turn(toy, model) == ("merge", "")


async def test_an_error_in_gateways_file_sends_payments_connecting_turn_back_to_name_gateway(
    toy: Toy,
) -> None:
    connecting = STAGES["structure"].after
    assert connecting is not None
    model = edited(the_toys_finished_model(), GATEWAY_FILE, GATEWAY_TYPE, GATEWAY_UNRESOLVED)
    problems, packages = await checked(toy, model)

    def decided(again: frozenset[str]) -> tuple[str, str]:
        return verdict(
            problems,
            packages=packages,
            part_path=PAYMENTS.path,
            writable=connecting.writable(PAYMENTS),
            again=again,
        )

    decision, text = decided(frozenset())

    assert problems
    assert all(p.code == "invalid" for p in problems)
    assert all(p.where.startswith(f"{GATEWAY_FILE}:") for p in problems)
    assert decision == "back"
    assert "your piece Gateway" in text
    assert decided(frozenset({"Gateway"})) == ("merge", "")


async def test_billings_graders_split_gives_it_billings_problem_and_sets_aside_payments(
    toy: Toy,
) -> None:
    behavior = STAGES["behavior"].after
    assert behavior is not None
    model = edited(the_toys_finished_model(), BILLING.file, BILLING_DOC, "")
    model = edited(model, PAYMENTS.file, PAYMENTS_DOC, "")
    problems, packages = await checked(toy, model)

    found = split(
        problems,
        packages=packages,
        part_path=BILLING.path,
        writable=behavior.writable(BILLING),
    )

    docs = [p for p in problems if p.code == "doc-missing"]  # `held` is empty here
    assert [p for p in found.mine if p in docs] == [
        p for p in docs if p.where == "Billing::Billing"
    ]
    assert [p for p in found.set_aside if p in docs] == [
        p for p in docs if p.where == "Payments::Payments"
    ]
    assert len(docs) == 2


async def test_payments_connecting_graders_split_sets_aside_an_error_in_gateways_file(
    toy: Toy,
) -> None:
    connecting = STAGES["structure"].after
    assert connecting is not None
    model = edited(the_toys_finished_model(), GATEWAY_FILE, GATEWAY_TYPE, GATEWAY_UNRESOLVED)
    problems, packages = await checked(toy, model)

    found = split(
        problems,
        packages=packages,
        part_path=PAYMENTS.path,
        writable=connecting.writable(PAYMENTS),
    )

    assert not found.mine  # a piece's file is its own agent's, asked of through `again`
    assert found.set_aside == tuple(problems)
