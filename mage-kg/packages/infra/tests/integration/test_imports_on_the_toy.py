"""The exact checks hold the toy's imports (task g1.16): none of a package of the model with a
wildcard, and every one private.

The toy's finished model has no import at all: it names every element it reaches by its qualified
name (`ScalarValues::Real`, `Billing::InvoicePort`). Each test adds one import to a copy of it,
read by the real OpenSysML tool, and the real exact checks give the code that import breaks, at
the package it is written in.

Whether any import of a derived model must be public or protected: none. The real tool resolves
a name reached through another package with a private import too (the last test), and the texts
tell an agent to name another part's element by its qualified name, so nothing is reached through
an import. The forms the texts show (a private wildcard of a library, a private import of one
element of another package) pass on the toy; a public or protected one is refused with no name
lost. A wildcard of a package of the model is worse than refused: `private import Billing::*;`
written in Payments makes the real tool refuse `Billing::InvoicePort` there (the package and its
part share a name), which is what `import-wildcard` guards.
"""

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_finished_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HELD = frozenset({"parts", "structure", "behavior", "verification", "requirements"})
PAYMENTS_FILE = "Bookshop/Payments.sysml"
BILLING_FILE = "Bookshop/Billing.sysml"
PAYMENTS_OPENING = "package Payments {\n"
BILLING_OPENING = "package Billing {\n"


def with_an_import(files: Model, file: str, opening: str, statement: str) -> Model:
    return edited(files, file, opening, f"{opening}    {statement}\n")


async def problems_with(toy: Toy, file: str, opening: str, statement: str) -> list[tuple[str, str]]:
    model = with_an_import(the_toys_finished_model(), file, opening, statement)
    return await toy.problems(model, toy.graph, held=HELD)


async def test_the_toy_has_no_import_and_no_import_problem(toy: Toy) -> None:
    assert await toy.problems(the_toys_finished_model(), toy.graph, held=HELD) == []


async def test_a_private_wildcard_of_the_model_s_own_package_is_refused(toy: Toy) -> None:
    found = await problems_with(toy, BILLING_FILE, BILLING_OPENING, "private import Gateway::*;")

    assert found == [("import-wildcard", "Billing")]


async def test_a_private_recursive_wildcard_of_the_model_s_own_package_is_refused(
    toy: Toy,
) -> None:
    found = await problems_with(toy, PAYMENTS_FILE, PAYMENTS_OPENING, "private import Billing::**;")

    assert found == [("import-wildcard", "Payments")]


async def test_a_public_wildcard_of_a_library_is_not_private(toy: Toy) -> None:
    found = await problems_with(
        toy, BILLING_FILE, BILLING_OPENING, "public import ScalarValues::*;"
    )

    assert found == [("import-not-private", "Billing")]


async def test_a_protected_import_of_one_element_is_not_private(toy: Toy) -> None:
    found = await problems_with(
        toy, PAYMENTS_FILE, PAYMENTS_OPENING, "protected import Billing::InvoicePort;"
    )

    assert found == [("import-not-private", "Payments")]


async def test_the_forms_the_agent_texts_show_pass_when_private(toy: Toy) -> None:
    assert (
        await problems_with(toy, BILLING_FILE, BILLING_OPENING, "private import ScalarValues::*;")
        == []
    )
    assert (
        await problems_with(
            toy, PAYMENTS_FILE, PAYMENTS_OPENING, "private import Billing::InvoicePort;"
        )
        == []
    )


async def test_a_private_import_of_one_library_member_passes(toy: Toy) -> None:
    assert (
        await problems_with(
            toy, BILLING_FILE, BILLING_OPENING, "private import ScalarValues::Real;"
        )
        == []
    )


SHOP = """\
package Billing {{
    port def InvoicePort {{
        doc /* What Billing hands out. */
    }}
}}
package Payments {{
    {visibility} import Billing::InvoicePort;
}}
package Gateway {{
    port def Reaches {{
        doc /* Reaches the port definition through Payments. */
        port through : Payments::InvoicePort;
    }}
}}
"""


@pytest.mark.parametrize("visibility", ["public", "private"])
async def test_the_real_tool_resolves_a_name_through_a_package_whatever_its_imports_visibility(
    toy: Toy, visibility: str
) -> None:
    """Measured on the real OpenSysML: a name reached through another package resolves with a
    private import too, so a public import adds nothing a derived model needs."""
    shop = SHOP.format(visibility=visibility)

    assert await toy.tool.check([SysmlDocument("Shop.sysml", shop)]) == ()
