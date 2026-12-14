"""Every document the requirements turn is given is either cited by a requirement or stated to hold
none with a reason (ruling R43, point 3).

On copies of the toy's finished model, read by the real OpenSysML tool and held to the exact
checks of the whole model with the requirements duty held:
- the toy's finished model passes (`docs/requirements.md` is cited; `README.md` and `AGENTS.md`
  are stated with `@Mage::NoRequirements`);
- removing `README.md`'s statement leaves it `document-unaccounted`;
- restoring `@Mage::NoRequirements` with a reason clears it, while an empty or blank reason does
  not;
- citing `README.md` in a requirement clears `document-unaccounted` without any statement;
- keeping `@Mage::NoRequirements` for a document that IS cited (`docs/requirements.md`) is
  `statement-unneeded`.
"""

import pytest
from mage_infra.testing.toy_model import Model, Toy, edited, held_in, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = held_in("requirements")
REQUIREMENTS_FILE = "Bookshop/Requirements.sysml"
README = "README.md"
DOCS_REQ = "docs/requirements.md"
UNACCOUNTED = [("document-unaccounted", README)]
UNNEEDED = [("statement-unneeded", "BookshopRequirements")]
REASON = "Its overview restates what docs/requirements.md states as requirements."

README_STATEMENT = (
    '    @Mage::NoRequirements { path = "README.md"; '
    'reason = "Its one-sentence overview of charging through the card provider and invoicing '
    'restates what docs/requirements.md states as requirements."; }\n'
)


def without_readme_statement(model: Model) -> Model:
    return edited(model, REQUIREMENTS_FILE, README_STATEMENT, "")


async def test_the_toys_finished_model_accounts_for_every_document(toy: Toy) -> None:
    assert await toy.problems(the_toys_finished_model(), toy.graph, held=HELD) == []


async def test_a_document_with_neither_requirement_nor_statement_is_unaccounted(toy: Toy) -> None:
    model = without_readme_statement(the_toys_finished_model())

    assert await toy.problems(model, toy.graph, held=HELD) == UNACCOUNTED


async def test_a_stated_reason_clears_the_unaccounted_document_and_an_empty_one_does_not(
    toy: Toy,
) -> None:
    def stated(reason: str) -> Model:
        line = f'    @Mage::NoRequirements {{ path = "{README}"; reason = "{reason}"; }}\n'
        return edited(the_toys_finished_model(), REQUIREMENTS_FILE, README_STATEMENT, line)

    assert await toy.problems(stated(REASON), toy.graph, held=HELD) == []
    assert await toy.problems(stated(""), toy.graph, held=HELD) == UNACCOUNTED
    assert await toy.problems(stated("   "), toy.graph, held=HELD) == UNACCOUNTED


async def test_citing_a_document_clears_it_and_stating_no_requirements_on_a_cited_one_is_unneeded(
    toy: Toy,
) -> None:
    cited_readme = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        README_STATEMENT,
        "    requirement def OrderIsChargedThenInvoiced {\n"
        "        doc /* The system shall charge the customer's card through the card provider "
        "and then ask billing for an invoice. */\n"
        '        @Mage::Source { path = "README.md"; quote = "When an order is placed, '
        "`payments` charges the customer's card through an external card provider and then "
        'asks `billing` to issue an invoice."; }\n'
        "    }\n"
        "    requirement orderIsChargedThenInvoiced : OrderIsChargedThenInvoiced;\n",
    )
    assert await toy.problems(cited_readme, toy.graph, held=HELD) == []

    on_cited = edited(
        the_toys_finished_model(),
        REQUIREMENTS_FILE,
        README_STATEMENT,
        README_STATEMENT
        + f'    @Mage::NoRequirements {{ path = "{DOCS_REQ}"; reason = "Also cited."; }}\n',
    )
    assert await toy.problems(on_cited, toy.graph, held=HELD) == UNNEEDED
