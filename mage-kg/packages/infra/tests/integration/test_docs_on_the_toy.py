"""Docs and the word "component" are held to the toy's finished model (ADR 0044's requirements
and the form rules): the model as it stands has none of the three codes, and each alteration of
a copy of it, made in the test, gives exactly the code it breaks, at its place."""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
BILLING_FILE = "Bookshop/Billing.sysml"
VERIFICATION_FILE = "Bookshop/BillingVerification.sysml"
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"

ISSUE_DOC = (
    "        doc /* Way in: an invoice request, the amount of a paid order, arriving at invoices. "
    "Issues the invoice for it and hands the invoice out. */\n"
)
NUMBERING_DOC = (
    "        doc /* Issuing an invoice for an order gives the invoice that order's id "
    "and a number. */\n"
)
REQUIREMENT_DOC = (
    "        doc /* The system shall give every paid order an invoice with a number. */\n"
)
BILLING_DOC = "        doc /* Issues an invoice for every order that has been paid. */\n"


def without(file: str, text: str) -> Model:
    return edited(the_toys_finished_model(), file, text, "")


async def codes(toy: Toy, model: Model) -> list[tuple[str, str]]:
    return await toy.problems(model, toy.graph, held=HELD)


async def test_the_toys_model_has_no_doc_or_word_problem(toy: Toy) -> None:
    assert await codes(toy, the_toys_finished_model()) == []


async def test_an_action_def_without_a_doc_is_doc_missing(toy: Toy) -> None:
    model = without(BILLING_FILE, ISSUE_DOC)

    assert await codes(toy, model) == [("doc-missing", "Billing::IssueInvoice")]


async def test_a_verification_def_without_a_doc_is_doc_missing(toy: Toy) -> None:
    model = without(VERIFICATION_FILE, NUMBERING_DOC)

    assert await codes(toy, model) == [("doc-missing", "BillingVerification::InvoiceNumbering")]


async def test_a_use_case_def_without_a_doc_is_doc_missing(toy: Toy) -> None:
    text = the_toys_finished_model()[REQUIREMENTS_FILE]
    start = text.index("use case def PayForAnOrder {\n") + len("use case def PayForAnOrder {\n")
    doc = text[start : text.index("\n", start) + 1]
    assert "doc /*" in doc

    model = without(REQUIREMENTS_FILE, doc)

    assert await codes(toy, model) == [("doc-missing", "BookshopRequirements::PayForAnOrder")]


async def test_a_second_sentence_in_a_requirement_doc_is_not_one_sentence(toy: Toy) -> None:
    model = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        REQUIREMENT_DOC,
        "        doc /* The system shall give every paid order an invoice with a number. "
        "It shall also email it. */\n",
    )

    assert await codes(toy, model) == [
        ("doc-not-one-sentence", "BookshopRequirements::PaidOrderIsInvoiced")
    ]


async def test_the_word_component_in_a_doc_is_word_component_and_gone_when_undone(
    toy: Toy,
) -> None:
    model = edited(
        the_toys_finished_model(),
        BILLING_FILE,
        BILLING_DOC,
        "        doc /* The component that issues an invoice for every paid order. */\n",
    )

    assert await codes(toy, model) == [("word-component", "Billing::Billing")]
    assert await codes(toy, the_toys_finished_model()) == []
