"""Ids are held to the run's last published version (ADR 0041's gate, the form rules): MAGE alone
writes an `ElementId`, after a pass, and an id stays on its element.

The toy's model as the structure pass leaves it gets its ids from the real `add_ids`, and those are
the ids of the version the run published last. Each alteration of a copy of that model, made in
the test, gives exactly the codes it breaks, at its place; the real OpenSysML tool reads the facts.
Code writes into a model too (scaffolds, through the tool's editor): the last tests show that what
the editor adds to a model that has ids is neither written nor moved.
"""

from collections.abc import Mapping

import pytest
from mage_core.sysml import AddPart, AddPort, SysmlDocument
from mage_core.testing.sysml import Ids
from mage_infra.testing.toy_model import Model, Toy, edited, the_toys_model

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

PROJECT = "repo_toy"
BILLING_FILE = "Bookshop/Billing.sysml"
BOOKSHOP_FILE = "Bookshop.sysml"


def the_documents(files: Mapping[str, str]) -> list[SysmlDocument]:
    return [SysmlDocument(path, files[path]) for path in sorted(files)]


async def with_ids(toy: Toy) -> tuple[Model, dict[str, str]]:
    """The toy's structure model as MAGE leaves it after the pass (`add_ids`), and each id with
    the name of the element that has it: what the run's last published version holds."""
    identified = await toy.tool.add_ids(
        the_documents(the_toys_model()), project_id=PROJECT, new_id=Ids()
    )
    files = {document.path: document.text for document in identified}
    return files, await ids_of(toy, files)


async def ids_of(toy: Toy, files: Mapping[str, str]) -> dict[str, str]:
    facts = await toy.tool.facts(the_documents(files))
    return {e.element_id: e.qualified_name for e in facts.elements if e.element_id is not None}


async def codes(
    toy: Toy, files: Mapping[str, str], before: Mapping[str, str]
) -> list[tuple[str, str]]:
    found = await toy.problems(files, toy.graph, ids_before=before)
    return [problem for problem in found if problem[0].startswith("id-")]


def id_of(before: Mapping[str, str], name: str) -> str:
    """The id that the element `name` has in the version the run published last."""
    (found,) = [element_id for element_id, named in before.items() if named == name]
    return found


async def test_the_toys_model_after_the_structure_passs_ids_has_no_id_problem(toy: Toy) -> None:
    files, before = await with_ids(toy)

    assert len(before) > 5  # the pass gave ids to definitions and usages
    assert await toy.problems(files, toy.graph, ids_before=before) == []


async def test_an_id_an_agent_writes_on_a_new_element_is_id_written_and_gone_when_undone(
    toy: Toy,
) -> None:
    files, before = await with_ids(toy)
    package = "package Billing {\n"
    extra = (
        "    port def ExtraPort {\n        doc /* An extra port. */\n"
        '        @IdentityMetadata::ElementId { id = "x"; }\n    }\n\n'
    )
    written = edited(files, BILLING_FILE, package, package + extra)

    assert await codes(toy, written, before) == [("id-written", "x")]
    assert await codes(toy, files, before) == []


async def test_billings_id_on_a_second_element_while_billing_keeps_it_is_refused_by_opensysml(
    toy: Toy,
) -> None:
    """A copy of an id is not `id-moved`: the real tool refuses a model that has one id twice, so
    the exact checks never see it (the rule is held to it by its unit tests)."""
    files, before = await with_ids(toy)
    billing, invoice = id_of(before, "Billing::Billing"), id_of(before, "Billing::Invoice")

    copied = edited(files, BILLING_FILE, f'id = "{invoice}"', f'id = "{billing}"')

    problems = await toy.tool.check(the_documents(copied))
    assert [p.message for p in problems if "duplicate element id" in p.message]


async def test_billings_id_moved_off_billing_onto_invoice_is_id_moved(toy: Toy) -> None:
    files, before = await with_ids(toy)
    billing, invoice = id_of(before, "Billing::Billing"), id_of(before, "Billing::Invoice")
    annotation = f'        @IdentityMetadata::ElementId {{ id = "{billing}"; }}\n'
    moved = edited(edited(files, BILLING_FILE, annotation, ""), BILLING_FILE, invoice, billing)

    assert await codes(toy, moved, before) == [("id-moved", billing), ("id-removed", invoice)]


async def test_an_element_renamed_with_its_id_has_no_id_problem(toy: Toy) -> None:
    files, before = await with_ids(toy)
    renamed = {path: text.replace("InvoicePort", "InvoiceExit") for path, text in files.items()}
    assert renamed != files

    assert await codes(toy, renamed, before) == []
    assert (await ids_of(toy, renamed))[id_of(before, "Billing::InvoicePort")] == (
        "Billing::InvoiceExit"
    )


async def test_what_code_adds_through_the_editor_to_a_model_with_ids_is_neither_written_nor_moved(
    toy: Toy,
) -> None:
    files, before = await with_ids(toy)
    edits = (
        AddPart(BOOKSHOP_FILE, "Bookshop::Bookshop", "secondBilling", "Billing::Billing"),
        AddPort(BILLING_FILE, "Billing::Billing", "refunds", "InvoicePort", conjugated=True),
    )

    completed = await toy.tool.edit(the_documents(files), edits)
    scaffolded = {document.path: document.text for document in completed}

    assert scaffolded != files
    after = await ids_of(toy, scaffolded)
    assert all(after[element_id] == name for element_id, name in before.items())
    assert set(after) == set(before)  # the editor gave the new elements no id
    assert await codes(toy, scaffolded, before) == []
