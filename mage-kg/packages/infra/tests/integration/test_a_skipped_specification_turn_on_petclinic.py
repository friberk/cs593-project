"""The verdicts pass that ended the real run `petclinic-3` (2026-11-30, `spec-missing` of
`VeterinarianCare::FindAllVets` and `FindVetsPage`), from its kept model cut down by hand.

The shape (`petclinic_vets/`): `VeterinarianCare`, a part with a file of its own, models in that
file `VetController` and `VetRepository`, two parts with pieces that perform. `VetRepository`
holds `veterinarians : Vet` (`Vet` holds `Specialty`) and performs `FindAllVets` and
`FindVetsPage` at its own `queries` port, a form the generator follows (its own module,
`VetRepositoryOwn`). `VetController` and `VeterinarianCare` each reach `Specialty` twice, a form
the composition does not follow. The rest of the run's model (its other parts, items, documents,
annotations and ids) is left out: none of it takes part in the fault.

As it was, no turn held `VetRepository` (only a leaf modelled in place was held), so
`VeterinarianCare`'s turn generated nothing and was skipped, nothing specified `VetRepository`'s
ways in and no `@Mage::NotSpecified` named it. Read with the real OpenSysML.
"""

from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.sysml import OpenSysmlTool
from mage_infra.testing.toy_model import held_in
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.generate import generates_nothing, specified_here
from mage_modeling.stages.verdicts import verdicts_documents

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")

HERE = Path(__file__).parent / "petclinic_vets"
CARE = "VeterinarianCare::VeterinarianCare"
REPOSITORY = "VeterinarianCare::VetRepository"
CONTROLLER = "VeterinarianCare::VetController"
NO_SPECIFICATIONS = SpecInputs((), CodeGraph((), ()), {}, {})


def the_model() -> list[SysmlDocument]:
    files = {MAGE_FILE: MAGE_SYSML} | {
        path.relative_to(HERE).as_posix(): path.read_text() for path in HERE.rglob("*.sysml")
    }
    return [SysmlDocument(path, files[path]) for path in sorted(files)]


async def facts_of(tool: OpenSysmlTool, documents: list[SysmlDocument]) -> ModelFacts:
    assert await tool.check(documents) == (), "the model is valid SysML"
    return await tool.facts(documents)


def spec_missing(facts: ModelFacts, documents: list[SysmlDocument]) -> list[str]:
    """The ways in `spec-missing` names in the final checks of the verdicts pass."""
    found = exact_checks(
        CheckInput(
            problems=(),
            facts=facts,
            kept=frozenset(),
            code=frozenset(),
            ids_before={},
            part=None,
            own_agent_pieces=frozenset(),
            model_files=frozenset(d.path for d in documents),
            held=held_in("verdicts"),
            specifications=NO_SPECIFICATIONS,
        )
    )
    return [p.where for p in found if p.code == "spec-missing"]


@pytest.fixture
async def tool():
    started = await OpenSysmlTool.start()
    try:
        yield started
    finally:
        await started.close()


async def test_the_turn_of_a_part_holds_a_part_with_pieces_it_models_in_place_that_performs(
    tool: OpenSysmlTool,
) -> None:
    facts = await facts_of(tool, the_model())

    assert REPOSITORY in specified_here(CARE, facts)
    assert generates_nothing(CARE, facts) == ()  # VetRepository's modules are written


async def test_the_verdicts_pass_leaves_no_way_in_without_a_word_when_the_turn_is_skipped(
    tool: OpenSysmlTool,
) -> None:
    """Every way in ends specified or stated: here no turn wrote a Fill (as in the run, where the
    turn was skipped), so each performing part is stated with the generator's reason."""
    documents = the_model()
    facts = await facts_of(tool, documents)

    written = list(verdicts_documents(facts, documents, NO_SPECIFICATIONS))
    after = [*documents, *written]

    assert spec_missing(await facts_of(tool, after), after) == []
    (text,) = [d.text for d in written if d.path.endswith("Specifications.sysml")]
    assert f"@Mage::NotSpecified about {REPOSITORY}" in text
    assert f"@Mage::NotSpecified about {CONTROLLER}" in text
