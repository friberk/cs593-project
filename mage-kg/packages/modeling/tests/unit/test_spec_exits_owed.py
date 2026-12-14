"""Every exit of a way in is owed (`mtk-dq6.45`): each exit of a code symbol that a Fill's `@code`
ties cite for an action's steps is quoted by a tie of that action's, or stated as not modelled
(`@exit-not-modelled`), or the Fill is `spec-exit-unaccounted`.

The Fill is petclinic-4's kept `OwnersFill.tla`, the lines of `ProcessPetCreation` and
`ProcessPetEdit` copied by hand (`tests/data/exits/OwnersFill-pets.tla.txt`); the code is
`PetController.java` from its line 107, at its own lines."""

from dataclasses import replace
from pathlib import Path

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeExit
from mage_core.sysml import (
    ExitLeftOut,
    ExitTie,
    ModelElement,
    ModelFacts,
    Perform,
    SysmlDocument,
    WayInTie,
)
from mage_modeling.findings import ExitNotModelled, findings, render_findings
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import spec_problems
from mage_modeling.specs.owed_exits import (
    exit_problems,
    exits_not_modelled,
    fill_exits_not_modelled,
)
from mage_modeling.specs.tags import read_tags
from mage_modeling.stages.verdicts import specification_findings

DATA = Path(__file__).parents[1] / "data" / "exits"
PETS_FILE = "src/main/java/org/springframework/samples/petclinic/owner/PetController.java"
PETS_TEXT = "\n" * 106 + (DATA / "PetController.java.txt").read_text(encoding="utf-8")
FILL_PATH = "PetClinic/Owners/OwnersFill.tla"
FILL = (DATA / "OwnersFill-pets.tla.txt").read_text(encoding="utf-8")
PART = "Owners::Owners"


def node(
    id_: str,
    label: str,
    line: int | None,
    *,
    end_line: int | None = None,
    exits: tuple[NodeExit, ...] = (),
) -> GraphNode:
    return GraphNode(
        id_,
        label,
        "file" if line is None else "function",
        "java",
        PETS_FILE,
        line,
        end_line=end_line,
        exits=exits,
    )


GRAPH = CodeGraph(
    (
        node("pets", "PetController.java", None),
        node(
            "create",
            ".processCreationForm()",
            108,
            end_line=137,
            exits=(
                NodeExit(121, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
                NodeExit(128, "catch", "catch (DataIntegrityViolationException ex) {"),
                NodeExit(130, "throw", "throw ex;"),
                NodeExit(133, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
                NodeExit(136, "return", 'return "redirect:/owners/{ownerId}";'),
            ),
        ),
        node(
            "initEdit",
            ".initUpdateForm()",
            140,
            end_line=142,
            exits=(NodeExit(141, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),),
        ),
        node(
            "update",
            ".processUpdateForm()",
            145,
            end_line=179,
            exits=(
                NodeExit(164, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
                NodeExit(170, "catch", "catch (DataIntegrityViolationException ex) {"),
                NodeExit(172, "throw", "throw ex;"),
                NodeExit(175, "return", "return VIEWS_PETS_CREATE_OR_UPDATE_FORM;"),
                NodeExit(178, "return", 'return "redirect:/owners/{ownerId}";'),
            ),
        ),
        node(
            "details",
            ".updatePetDetails()",
            186,
            end_line=200,
            exits=(NodeExit(199, "end", "this.owners.saveAndFlush(owner);"),),
        ),
        node(
            "duplicate",
            ".isDuplicatePetNameViolation()",
            202,
            end_line=205,
            exits=(
                NodeExit(
                    204,
                    "return",
                    "return message != null && "
                    'message.toLowerCase().contains("unique_owner_pet_name");',
                ),
            ),
        ),
    ),
    (GraphRelation("update", "details", "calls"),),
)
FACTS = ModelFacts(
    elements=(ModelElement(PART, "part def", "PetClinic/Owners.sysml", None, None, (), ()),),
    libraries=frozenset(),
    performs=(
        Perform(PART, f"{PART}::processPetCreation", "Owners::ProcessPetCreation", ()),
        Perform(PART, f"{PART}::processPetEdit", "Owners::ProcessPetEdit", ()),
    ),
)


def spec(fill: str) -> PartSpec:
    return PartSpec(PART, "Owners", (SysmlDocument(FILL_PATH, fill),), None, (), ())


def owed(fill: str) -> list[tuple[str, str]]:
    return [
        (p.where, p.message)
        for p in exit_problems(spec(fill), FACTS, GRAPH, {PETS_FILE: PETS_TEXT})
    ]


def test_a_handler_s_catch_and_rethrow_no_tie_quotes_are_refused() -> None:
    found = owed(FILL)

    assert [message.split(", which")[0] for _, message in found] == [
        f"ProcessPetCreation's steps are tied to processCreationForm in {PETS_FILE}",
        f"ProcessPetEdit's steps are tied to processUpdateForm in {PETS_FILE}",
    ]
    where, creation = found[0]
    assert where == FILL_PATH
    # a catch is no exit the specification owes, as the behavior owes none (`mtk-dq6.55`)
    assert "line 128" not in creation
    assert "line 130 (throw: `throw ex;`)" in creation
    assert "line 121" not in creation  # quoted: `return VIEWS_PETS_CREATE_OR_UPDATE_FORM;`
    assert "line 136" not in creation  # quoted: the redirect
    assert "On which path does the code leave here, and what does it answer?" in creation
    assert '@exit-not-modelled <path> <symbol> "<the line>" "<why>"' in creation


TIED = FILL.replace(
    "====\n",
    f"\\* @code ProcessPetCreation_saveFailed {PETS_FILE} processCreationForm "
    '"catch (DataIntegrityViolationException ex) {"\n'
    f'\\* @exit-not-modelled {PETS_FILE} processCreationForm "throw ex;" '
    '"any other integrity error is the framework\'s to answer with an error page"\n'
    f"\\* @code ProcessPetEdit_saveFailed {PETS_FILE} processUpdateForm "
    '"catch (DataIntegrityViolationException ex) {"\n'
    f'\\* @exit-not-modelled {PETS_FILE} processUpdateForm "throw ex;" '
    '"any other integrity error is the framework\'s to answer with an error page"\n'
    "====\n",
)


CREATION = "Owners::ProcessPetCreation"


def answered_by_the_behavior(*statements: ExitTie | ExitLeftOut) -> ModelFacts:
    """`FACTS` with the behavior's statements of `ProcessPetCreation`, whose way in is
    `processCreationForm`."""
    return replace(
        FACTS,
        way_ins=(WayInTie(CREATION, PETS_FILE, "processCreationForm"),),
        exit_ties=tuple(s for s in statements if isinstance(s, ExitTie)),
        exits_not_modelled=tuple(s for s in statements if isinstance(s, ExitLeftOut)),
    )


def test_an_exit_the_behavior_answers_is_accounted_for_and_one_it_left_open_is_owed() -> None:
    """`mtk-dq6.55`: the behavior's `@Mage::Exit` or `@Mage::ExitNotModelled` (with a reason)
    of a way in, by its line, accounts for that exit in the specification too."""
    facts = answered_by_the_behavior(
        ExitTie(CREATION, 130, "saveFailed", "processCreationForm"),
    )

    found = exit_problems(spec(FILL), facts, GRAPH, {PETS_FILE: PETS_TEXT})

    assert [p.message.split(", which")[0] for p in found] == [
        f"ProcessPetEdit's steps are tied to processUpdateForm in {PETS_FILE}",
    ]


def test_a_behavior_statement_with_no_reason_accounts_for_nothing() -> None:
    facts = answered_by_the_behavior(ExitLeftOut(CREATION, 130, " ", "processCreationForm"))

    found = exit_problems(spec(FILL), facts, GRAPH, {PETS_FILE: PETS_TEXT})

    assert any("line 130 (throw: `throw ex;`)" in p.message for p in found)


def test_a_tie_or_a_stated_reason_accounts_for_each_exit() -> None:
    assert owed(TIED) == []


def test_a_statement_with_no_reason_accounts_for_nothing() -> None:
    unreasoned = TIED.replace(
        '"any other integrity error is the framework\'s to answer with an error page"', '""', 1
    )
    (found,) = owed(unreasoned)
    assert "line 130 (throw: `throw ex;`)" in found[1]


def test_a_statement_whose_quote_is_no_exit_of_its_symbol_is_refused() -> None:
    wrong = TIED.replace(
        'processCreationForm "throw ex;"', 'processCreationForm "owner.addPet(pet);"'
    )
    found = owed(wrong)
    assert any(
        "@exit-not-modelled" in message and "is no exit of processCreationForm" in message
        for _, message in found
    )


def test_the_exact_checks_hold_it() -> None:
    specs = SpecInputs((spec(FILL),), GRAPH, {PETS_FILE: PETS_TEXT}, {})
    codes = [p.code for p in spec_problems(specs, FACTS, frozenset(), frozenset({"specification"}))]
    assert codes.count("spec-exit-unaccounted") == 2


def test_the_exits_stated_as_not_modelled_are_listed_per_way_in() -> None:
    assert exits_not_modelled(read_tags(TIED, FILL_PATH)) == (
        (
            PETS_FILE,
            "processCreationForm",
            "throw ex;",
            "any other integrity error is the framework's to answer with an error page",
        ),
        (
            PETS_FILE,
            "processUpdateForm",
            "throw ex;",
            "any other integrity error is the framework's to answer with an error page",
        ),
    )


# --- the findings ------------------------------------------------------------------------------

STATED = ExitNotModelled(
    "Owners",
    PETS_FILE,
    "processCreationForm",
    "throw ex;",
    "any other integrity error is the framework's to answer with an error page",
)


def test_the_exits_a_specification_leaves_out_are_read_from_its_fill_files() -> None:
    files = (
        SysmlDocument(FILL_PATH, TIED),
        SysmlDocument("PetClinic/Owners/Owners.tla", '\\* @exit-not-modelled a b "c" "d"\n'),
    )
    found = fill_exits_not_modelled(files)
    assert found[0] == STATED
    assert [f.symbol for f in found] == ["processCreationForm", "processUpdateForm"]


def test_the_findings_list_the_exits_stated_as_not_modelled_per_way_in() -> None:
    found = findings(FACTS, frozenset(), {}, exits_not_modelled=(STATED,))

    assert found.exits_not_modelled == (STATED,)
    assert (
        "Exits of ways in the specifications do not model (1):\n"
        f"- Owners: {PETS_FILE} processCreationForm `throw ex;`: any other integrity error is "
        "the framework's to answer with an error page"
    ) in render_findings(found)
    assert "Exits of ways in" not in render_findings(findings(FACTS, frozenset(), {}))


def test_the_specification_findings_carry_them() -> None:
    specs = SpecInputs((spec(TIED),), GRAPH, {}, {})
    documents = [SysmlDocument("PetClinic.sysml", ""), SysmlDocument("PetClinic/Owners.sysml", "")]
    found = specification_findings(FACTS, documents, specs)
    assert found.exits_not_modelled[0] == STATED
