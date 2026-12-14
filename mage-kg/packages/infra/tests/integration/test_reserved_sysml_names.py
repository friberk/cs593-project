"""Generated names must survive the pinned OpenSysML parser and facts reader."""

from collections.abc import AsyncIterator

import pytest
from mage_core.sysml import SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.names import RESERVED_WORDS
from mage_modeling.pieces import piece_problems
from mage_modeling.recipe import PartRef, ScaffoldInput
from mage_modeling.scaffolds import free_name
from mage_modeling.scaffolds.performs import performs_scaffold
from mage_modeling.scaffolds.pieces import pieces_scaffold
from mage_modeling.scaffolds.requirements import requirement_usages
from mage_modeling.scaffolds.system import system_scaffold
from mage_modeling.specs.compose import leaves_under
from mage_modeling.views import views_documents


@pytest.fixture
async def tool() -> AsyncIterator[OpenSysmlTool]:
    tool = await OpenSysmlTool.start()
    try:
        yield tool
    finally:
        await tool.close()


@pytest.mark.parametrize("definition", ["Action", "State", "Port"])
async def test_a_piece_whose_lowered_name_is_reserved_is_valid_after_scaffolding(
    tool: OpenSysmlTool, definition: str
) -> None:
    documents = (
        SysmlDocument(
            "Lantern/Controller.sysml",
            f"package Controller {{ part def Controller; part def {definition}; }}",
        ),
    )
    facts = await tool.facts(documents)
    given = ScaffoldInput(
        PartRef("Lantern/Controller", documents[0].path, False),
        facts,
        documents,
        frozenset(),
        None,
        None,
        {},
    )

    edited = await tool.edit(documents, pieces_scaffold(given))

    assert await tool.check(edited) == ()
    read_back = await tool.facts(edited)
    assert (f"Controller::Controller::{definition.lower()}2", f"Controller::{definition}") in (
        read_back.references
    )
    assert (
        piece_problems(read_back, frozenset({documents[0].path}), "Controller::Controller", None)
        == []
    )
    assert leaves_under("Controller::Controller", read_back) == (f"Controller::{definition}",)
    assert (
        pieces_scaffold(
            ScaffoldInput(
                given.part,
                read_back,
                edited,
                frozenset(),
                None,
                None,
                {},
            )
        )
        == ()
    )


async def test_every_reserved_word_is_refused_and_its_generated_name_round_trips(
    tool: OpenSysmlTool,
) -> None:
    seed = (SysmlDocument("Lantern.sysml", "package Lantern { part def Beacon; }"),)
    facts = await tool.facts(seed)
    for word in sorted(RESERVED_WORDS):
        invalid = (
            SysmlDocument(
                "Lantern.sysml", f"package Lantern {{ part def Beacon; part {word} : Beacon; }}"
            ),
        )
        errors = await tool.check(invalid)
        assert errors, f"{word} was accepted as a basic name"
        checks = exact_checks(
            CheckInput(
                errors,
                None,
                frozenset(),
                frozenset(),
                {},
                None,
                frozenset(),
                frozenset({"Lantern.sysml"}),
                documents=invalid,
            )
        )
        assert checks[0].code == "identifier-reserved", word
        assert f"write `{word}2`" in checks[0].message, word
        written = free_name(facts, "Lantern", word)
        valid = (
            SysmlDocument(
                "Lantern.sysml", f"package Lantern {{ part def Beacon; part {written} : Beacon; }}"
            ),
        )
        assert await tool.check(valid) == (), word
        assert (f"Lantern::{written}", "Lantern::Beacon") in (await tool.facts(valid)).references


@pytest.mark.parametrize(
    ("declaration", "repaired"),
    [
        ("part def action;", "part def action2;"),
        (
            "action action accept signal : Signal via signals;",
            "action action2 accept signal : Signal via signals;",
        ),
        (
            "action take accept port : Signal via signals;",
            "action take accept port2 : Signal via signals;",
        ),
        ("in about : ScalarValues::Boolean;", "in about2 : ScalarValues::Boolean;"),
        ("alias port for Beacon;", "alias port2 for Beacon;"),
    ],
)
async def test_reserved_agent_declarations_are_held_to_the_real_parser(
    tool: OpenSysmlTool,
    declaration: str,
    repaired: str,
) -> None:
    def documents(statement: str) -> tuple[SysmlDocument, ...]:
        return (
            SysmlDocument(
                "Lantern.sysml",
                """
            package Lantern {
                item def Signal;
                port def SignalPort { in item signal : Signal; }
                part def Beacon;
                action def Pulse { in port signals : SignalPort;
        """
                + statement
                + "} }",
            ),
        )

    invalid = documents(declaration)
    errors = await tool.check(invalid)
    assert errors
    checks = exact_checks(
        CheckInput(
            errors,
            None,
            frozenset(),
            frozenset(),
            {},
            None,
            frozenset(),
            frozenset({"Lantern.sysml"}),
            documents=invalid,
        )
    )
    assert checks[0].code == "identifier-reserved"
    assert await tool.check(documents(repaired)) == ()


async def test_other_scaffolds_and_views_read_the_suffixed_usages_back(tool: OpenSysmlTool) -> None:
    documents = (
        SysmlDocument("Lantern.sysml", "package Lantern { part def Lantern; }"),
        SysmlDocument(
            "Lantern/Action.sysml", "package Action { part def Action; action def State; }"
        ),
        SysmlDocument(
            "Lantern/Requirements.sysml", "package LanternRequirements { requirement def Port; }"
        ),
    )
    root = PartRef("Lantern", "Lantern.sysml", True)
    for scaffold, part in (
        (system_scaffold, root),
        (performs_scaffold, PartRef("Lantern/Action", "Lantern/Action.sysml", False)),
        (requirement_usages, root),
    ):
        facts = await tool.facts(documents)
        edits = scaffold(ScaffoldInput(part, facts, documents, frozenset(), None, None, {}))
        assert edits
        documents = await tool.edit(documents, edits)
    facts = await tool.facts(documents)
    assert ("Lantern::Lantern::action2", "Action::Action") in facts.references
    assert ("LanternRequirements::port2", "LanternRequirements::Port") in facts.references
    assert any(p.name == "Action::Action::state2" for p in facts.performs)
    views = views_documents(facts, documents)
    combined = (*documents, *views)
    assert await tool.check(combined) == ()
    for view in (e for e in (await tool.facts(combined)).elements if e.kind == "view"):
        rendered = await tool.render(combined, view.qualified_name)
        assert rendered.nodes or rendered.rows
