"""The SysML the agents' texts show, held to the real OpenSysML tool (never a rule of our own)."""

from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.stages import STRUCTURE, SYSTEM
from mage_modeling.ties import PartPairs, ties

TEMPLATE = """\
package Shop {{
    private import ScalarValues::*;
    item def Order {{ }}
    port def ChargePort {{ in item order : Order; }}
    interface def Charging {{ end payer : ChargePort; end payee : ~ChargePort; }}
    part def Checkout {{ port payments : ChargePort; }}
    part def Gateway {{ port charges : ~ChargePort; }}
    part def Shop {{
        part checkout : Checkout;
        part gateway : Gateway;
        {usage}
    }}
}}
"""

NAMED_CONNECTION = "connection pays connect checkout.payments to gateway.charges;"
NAMED_INTERFACE = "interface charging : Charging connect checkout.payments to gateway.charges;"
UNNAMED_CONNECTION = "connect checkout.payments to gateway.charges;"
UNNAMED_INTERFACE = "interface : Charging connect checkout.payments to gateway.charges;"

CONNECTION = TEMPLATE.format(usage=NAMED_CONNECTION)

BARE_IMPORT = "package Shop { import ScalarValues::*; }\n"


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


async def test_the_texts_import_and_named_connection_examples_are_valid(tool: OpenSysmlTool):
    assert await tool.check([SysmlDocument("Shop.sysml", CONNECTION)]) == ()


async def test_a_bare_import_is_refused_which_is_why_the_texts_demand_a_visibility(
    tool: OpenSysmlTool,
):
    problems = await tool.check([SysmlDocument("Shop.sysml", BARE_IMPORT)])
    assert any("visibility" in problem.message for problem in problems)


async def _kinds_with_ids(tool: OpenSysmlTool, usage: str) -> set[str]:
    ids = iter(f"id-{n}" for n in range(100))
    (out,) = await tool.add_ids(
        [SysmlDocument("Shop.sysml", TEMPLATE.format(usage=usage))],
        project_id="p",
        new_id=lambda: next(ids),
    )
    facts = await tool.facts([out])
    return {
        element.kind
        for element in facts.elements
        if element.kind in ("connection", "interface") and element.element_id is not None
    }


@pytest.mark.parametrize(
    ("usage", "kind"), [(NAMED_CONNECTION, "connection"), (NAMED_INTERFACE, "interface")]
)
async def test_a_named_usage_is_valid_and_gets_an_id(tool: OpenSysmlTool, usage: str, kind: str):
    assert await tool.check([SysmlDocument("Shop.sysml", TEMPLATE.format(usage=usage))]) == ()
    assert await _kinds_with_ids(tool, usage) == {kind}


@pytest.mark.parametrize("usage", [UNNAMED_CONNECTION, UNNAMED_INTERFACE])
async def test_an_unnamed_usage_is_valid_but_gets_no_id(tool: OpenSysmlTool, usage: str):
    assert await tool.check([SysmlDocument("Shop.sysml", TEMPLATE.format(usage=usage))]) == ()
    assert await _kinds_with_ids(tool, usage) == set()


# The forms the connecting turn's texts show for tying two pieces and for stating why not.
NOT_CONNECTED = (
    '@Mage::NotConnected { one = "Checkout"; other = "Gateway"; reason = "the two never meet"; }'
)
NOT_IN_GRAPH = (
    "connection pays connect checkout.payments to gateway.charges "
    '{ @Mage::NotInGraph { reason = "a framework wires them"; } }'
)
BILLING = "package Billing { part def Billing { } }\n"
DEPENDENCY = """\
package Shop {
    part def BillingTests { }
    dependency testsBilling from BillingTests to Billing::Billing;
}
"""


def _with_library(*documents: SysmlDocument) -> list[SysmlDocument]:
    return [SysmlDocument(MAGE_FILE, MAGE_SYSML), *documents]


async def test_a_dependency_between_two_pieces_definitions_is_valid_and_survives_adding_ids(
    tool: OpenSysmlTool,
):
    # MAGE gives a dependency no id of its own, as it gives none to a `bind`; adding the ids of
    # the definitions around it leaves it as written
    documents = _with_library(
        SysmlDocument("Billing.sysml", BILLING), SysmlDocument("Shop.sysml", DEPENDENCY)
    )
    assert await tool.check(documents) == ()
    ids = iter(f"id-{n}" for n in range(100))
    identified = await tool.add_ids(documents, project_id="p", new_id=lambda: next(ids))
    facts = await tool.facts(identified)
    assert [(d.client, d.supplier) for d in facts.dependencies] == [
        ("Shop::BillingTests", "Billing::Billing")
    ]


async def test_a_dependency_between_the_parts_usages_ties_their_pieces_also_after_ids_are_added(
    tool: OpenSysmlTool,
):
    # written inside the part's definition, between its usages of the two pieces: the form the
    # `relation-untied` message offers beside the one at package level
    documents = _with_library(
        SysmlDocument(
            "Shop.sysml", TEMPLATE.format(usage="dependency uses from checkout to gateway;")
        )
    )
    part = PartPairs("Shop::Shop", ("Shop::Checkout", "Shop::Gateway"), ())
    assert await tool.check(documents) == ()
    expected = ("dependency Shop::Shop::uses",)
    assert ties(await tool.facts(documents), part, "Shop::Checkout", "Shop::Gateway") == expected
    ids = iter(f"id-{n}" for n in range(100))
    identified = await tool.add_ids(documents, project_id="p", new_id=lambda: next(ids))
    assert ties(await tool.facts(identified), part, "Shop::Checkout", "Shop::Gateway") == expected


async def test_a_dependency_at_package_level_naming_the_parts_usages_is_refused(
    tool: OpenSysmlTool,
):
    # which is why the `relation-untied` message puts the form with the usages inside the part
    documents = _with_library(
        SysmlDocument(
            "Shop.sysml",
            TEMPLATE.format(usage="").replace(
                "\n}\n",
                "\n    dependency uses from Shop::Shop::checkout to Shop::Shop::gateway;\n}\n",
            ),
        )
    )
    problems = await tool.check(documents)
    assert [p.message for p in problems] == [
        "unresolved reference: Shop::Shop::checkout",
        "unresolved reference: Shop::Shop::gateway",
    ]


async def test_a_not_connected_statement_in_the_parts_definition_is_valid_and_read(
    tool: OpenSysmlTool,
):
    documents = _with_library(SysmlDocument("Shop.sysml", TEMPLATE.format(usage=NOT_CONNECTED)))
    assert await tool.check(documents) == ()
    facts = await tool.facts(documents)
    assert [(s.owner, s.one, s.other, s.reason) for s in facts.not_connected] == [
        ("Shop::Shop", "Checkout", "Gateway", "the two never meet")
    ]


async def _identified(tool: OpenSysmlTool, usage: str) -> list[SysmlDocument]:
    ids = iter(f"id-{n}" for n in range(100))
    documents = _with_library(SysmlDocument("Shop.sysml", TEMPLATE.format(usage=usage)))
    return list(await tool.add_ids(documents, project_id="p", new_id=lambda: next(ids)))


async def test_a_not_connected_statement_stays_valid_and_read_after_ids_are_added(
    tool: OpenSysmlTool,
):
    identified = await _identified(tool, NOT_CONNECTED)
    assert await tool.check(identified) == ()
    facts = await tool.facts(identified)
    assert [(s.owner, s.one, s.other, s.reason) for s in facts.not_connected] == [
        ("Shop::Shop", "Checkout", "Gateway", "the two never meet")
    ]


async def test_a_connection_keeps_its_not_in_graph_statement_and_gets_its_id_when_ids_are_added(
    tool: OpenSysmlTool,
):
    identified = await _identified(tool, NOT_IN_GRAPH)
    assert await tool.check(identified) == ()
    facts = await tool.facts(identified)
    assert [(j.qualified_name, j.not_in_graph) for j in facts.joinings] == [
        ("Shop::Shop::pays", "a framework wires them")
    ]
    (connection,) = [e for e in facts.elements if e.qualified_name == "Shop::Shop::pays"]
    assert connection.element_id is not None


# The forms the cutting turn's texts show for answering what crosses a part's boundary, each taken
# from the text as written: a port Billing offers and Payments uses, conjugated; a reference to a
# shared part's definition; and a port definition of Payments' own while Billing's is not there.
OFFERED_PORT = "port invoices : InvoicePort;"
OFFERED_PORT_DEF = (
    "port def InvoicePort { doc /* Takes a paid order and gives back its invoice. */ "
    "in item order : Order; out item invoice : Invoice; }"
)
USED_PORT = "port invoices : ~Billing::InvoicePort;"
REFERENCE = "part def Gateway :> Shared::Provider;"
OWN_PORT = "port invoices : Invoicing;"
OWN_PORT_DEF = (
    "port def Invoicing { doc /* Hands Billing a paid order and takes back its invoice. */ "
    "out item order : Order; in item invoice : Invoice; }"
)


def test_every_port_definition_the_cutting_texts_show_has_its_doc():
    # the exact checks report a `port def` without a `doc`, so an example copied must have one
    for example in (OFFERED_PORT_DEF, OWN_PORT_DEF):
        assert example.startswith("port def ")
        assert " { doc /* " in example


OFFERING = f"""\
package Billing {{
    item def Order {{ }}
    item def Invoice {{ }}
    {OFFERED_PORT_DEF}
    part def Billing {{ {OFFERED_PORT} }}
}}
"""
USING = f"""\
package Payments {{
    part def Payments {{ {USED_PORT} }}
    {REFERENCE}
}}
"""
SHARED = "package Shared { part def Provider { } }\n"
WAITING = f"""\
package Payments {{
    item def Order {{ }}
    item def Invoice {{ }}
    {OWN_PORT_DEF}
    part def Payments {{ {OWN_PORT} }}
}}
"""


def test_the_cutting_texts_show_these_boundary_examples():
    text = _cut_instructions()
    for example in (
        OFFERED_PORT,
        OFFERED_PORT_DEF,
        USED_PORT,
        REFERENCE,
        OWN_PORT,
        OWN_PORT_DEF,
    ):
        assert f"`{example}`" in text


def _cut_instructions() -> str:
    assert STRUCTURE.before is not None
    return STRUCTURE.before.instructions


async def test_an_offered_port_its_conjugated_use_and_a_reference_are_valid(tool: OpenSysmlTool):
    documents = [
        SysmlDocument("Bookshop/Billing.sysml", OFFERING),
        SysmlDocument("Bookshop/Payments.sysml", USING),
        SysmlDocument("Bookshop/Shared.sysml", SHARED),
    ]
    assert await tool.check(documents) == ()


async def test_a_port_definition_of_the_parts_own_for_now_is_valid(tool: OpenSysmlTool):
    assert await tool.check([SysmlDocument("Bookshop/Payments.sysml", WAITING)]) == ()


async def test_a_not_in_graph_statement_inside_a_connection_is_valid_and_read(tool: OpenSysmlTool):
    documents = _with_library(SysmlDocument("Shop.sysml", TEMPLATE.format(usage=NOT_IN_GRAPH)))
    assert await tool.check(documents) == ()
    facts = await tool.facts(documents)
    assert [(j.qualified_name, j.not_in_graph) for j in facts.joinings] == [
        ("Shop::Shop::pays", "a framework wires them")
    ]


# The form the behavior turn's texts show for a piece's port that the part offers as its own: bound
# to a port on the part's own definition, so that what arrives there reaches the piece.
BIND = "bind gateway.charges = charges;"
BOUND = TEMPLATE.format(usage=f"port charges : ~ChargePort; {BIND}")


async def test_a_pieces_port_bound_to_the_parts_own_port_is_valid(tool: OpenSysmlTool):
    assert await tool.check([SysmlDocument("Shop.sysml", BOUND)]) == ()


# The statements the cutting and system texts ask for, each exactly as the text shows it. The
# angle-bracket words are placeholders the agent fills; to OpenSysML they are strings like any.
CROSSING_BY_A_PORT = (
    '@Mage::Crossing { other = "<as listed>"; direction = "in"; through = "<port>"; '
    'definition = "<PortDef>"; }'
)
CROSSING_BY_A_REASON = (
    '@Mage::Crossing { other = "<as listed>"; direction = "<as listed>"; reason = "<why>"; }'
)
CROSSING_IN = (
    '@Mage::Crossing { other = "Payments::Payments"; direction = "in"; through = "invoices"; '
    'definition = "Billing::InvoicePort"; }'
)
CROSSING_OUT = (
    '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; through = "invoices"; '
    'definition = "Billing::InvoicePort"; }'
)
CROSSING_OF_A_SCRIPT = (
    '@Mage::Crossing { other = "code in no part"; direction = "in"; reason = "seed.py, a '
    "script in no part, imports our charge_order to fill a test shop with orders; it is no "
    'part of the running system"; }'
)
CROSSING_WAITING_FOR_A_PORT = (
    '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; through = "invoices"; '
    'reason = "waits for Billing\'s port definition for invoices"; }'
)
CROSSING_WAITING_FOR_A_REFERENCE = (
    '@Mage::Crossing { other = "Billing::Billing"; direction = "out"; '
    'reason = "waits for Billing\'s part definition to specialize"; }'
)
SEPARATE = '@Mage::Separate { one = "<piece>"; other = "<piece>"; reason = "<why>"; }'
SEPARATE_OF_THE_SHOP = (
    '@Mage::Separate { one = "Checkout"; other = "Gateway"; reason = "Checkout decides what to '
    'charge and Gateway talks to the card provider"; }'
)

CROSSING_FORMS = [
    CROSSING_BY_A_PORT,
    CROSSING_BY_A_REASON,
    CROSSING_IN,
    CROSSING_OUT,
    CROSSING_OF_A_SCRIPT,
    CROSSING_WAITING_FOR_A_PORT,
    CROSSING_WAITING_FOR_A_REFERENCE,
]


def test_the_cutting_texts_show_these_statements():
    text = _cut_instructions()
    for statement in (
        CROSSING_BY_A_PORT,
        CROSSING_BY_A_REASON,
        CROSSING_IN,
        CROSSING_OUT,
        CROSSING_OF_A_SCRIPT,
        SEPARATE,
    ):
        assert f"`{statement}`" in text, statement
    # the waits are shown in the form of the text, with its quote: `through` names the port
    assert 'through = "invoices"; reason = "waits for Billing\'s port definition' in text
    assert SYSTEM.before is not None
    assert f"`{SEPARATE}`" in SYSTEM.before.instructions


@pytest.mark.parametrize("statement", CROSSING_FORMS)
async def test_a_crossing_statement_is_valid_and_read_as_written(
    tool: OpenSysmlTool, statement: str
):
    documents = _with_library(SysmlDocument("Shop.sysml", TEMPLATE.format(usage=statement)))
    assert await tool.check(documents) == ()
    facts = await tool.facts(documents)
    (answer,) = facts.crossing_answers
    assert answer.owner == "Shop::Shop"
    assert statement.count(f'other = "{answer.other}"') == 1
    assert statement.count(f'direction = "{answer.direction}"') == 1
    for value in (answer.port, answer.definition, answer.reason):
        assert value == "" or f'"{value}"' in statement


async def test_a_crossing_statement_names_its_port_through_and_a_port_attribute_is_refused(
    tool: OpenSysmlTool,
):
    # `port` is a keyword of SysML: which is why the texts say `through`
    refused = CROSSING_IN.replace("through =", "port =")
    problems = await tool.check(
        _with_library(SysmlDocument("Shop.sysml", TEMPLATE.format(usage=refused)))
    )
    assert problems


@pytest.mark.parametrize("statement", [SEPARATE, SEPARATE_OF_THE_SHOP])
async def test_a_separate_statement_is_valid_and_read_as_written(
    tool: OpenSysmlTool, statement: str
):
    documents = _with_library(SysmlDocument("Shop.sysml", TEMPLATE.format(usage=statement)))
    assert await tool.check(documents) == ()
    facts = await tool.facts(documents)
    (stated,) = facts.separations
    assert stated.owner == "Shop::Shop"
    assert statement.count(f'one = "{stated.one}"') == 1
    assert statement.count(f'other = "{stated.other}"') == 1
    assert statement.count(f'reason = "{stated.reason}"') == 1
