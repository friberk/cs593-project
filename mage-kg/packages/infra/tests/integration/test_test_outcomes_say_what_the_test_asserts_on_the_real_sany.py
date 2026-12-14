"""A test's outcome says what the test asserts (`mtk-dq6.42`), on the real SANY's reading of the
outcomes a real run kept.

The run `petclinic-3` (2026-11-30) wrote, in `OwnerCareFill.tla`, outcomes that only say a
generated step was reached: arrival at `validatePet` for `assertFalse(errors.hasErrors())`,
arrival at `addPetAndSave` for `assertEquals(1, owner.getPets().size())`, and arrival at
`addVisitAndSave` for the JPA visit assertion. The answer key's adjudication
(`petclinic-key/adjudication-petclinic-3.md`) found the three contradictions. They are copied here
by hand from `runs/petclinic-3/model-full/PetClinic/OwnerCare/OwnerCareFill.tla` (lines 270 to
284), with the run's one outcome that reads its own state (`successfulPetRequests`), over an
`OwnerCareState` cut down to what they name. An outcome of the validator's test that reads the
attribute its step sets (`attr_CreatePet_hasErrors`) says what the test asserts.
"""

import subprocess
from pathlib import Path

import pytest
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import merged_reading
from mage_modeling.specs.obligations import outcome_problems
from mage_modeling.specs.tags import read_tags

REPOSITORY = Path(__file__).resolve().parents[4]
OWNERS = "OwnerCare::OwnerCare"
FILL = "PetClinic/OwnerCare/OwnerCareFill.tla"
TESTS = "src/test/java/org/springframework/samples/petclinic"

STATE = """\
---- MODULE OwnerCareState ----
EXTENDS Naturals, FiniteSets
CONSTANTS Req, BookVisitInst, CreatePetInst
VARIABLES step_BookVisit, cur_BookVisit, step_CreatePet, cur_CreatePet, attr_CreatePet_hasErrors
====
"""


def _test(outcome: str, path: str, symbol: str, quote: str) -> str:
    return f'\\* @test {outcome} {TESTS}/{path} {symbol} "{quote}"'


KEPT = "\n".join(
    [
        "---- MODULE OwnerCareFill ----",
        "EXTENDS OwnerCareState, Naturals, FiniteSets",
        "VARIABLES successfulPetRequests",
        "agentVars == <<successfulPetRequests>>",
        "AgentInit == successfulPetRequests = {}",
        _test(
            "OwnerPetCollectionAddsOnce",
            "owner/OwnerTests.java",
            "addPetDoesNotAddDuplicatePet",
            "assertEquals(1, owner.getPets().size())",
        ),
        "Outcome_OwnerPetCollectionAddsOnce == "
        '\\E p \\in CreatePetInst : step_CreatePet[p] = "addPetAndSave"',
        _test(
            "PetValidationStepReached",
            "owner/PetValidatorTests.java",
            "validate",
            "assertFalse(errors.hasErrors())",
        ),
        "Outcome_PetValidationStepReached == "
        '\\E p \\in CreatePetInst : step_CreatePet[p] = "validatePet"',
        _test(
            "VisitSaveStepReached",
            "service/ClinicServiceTests.java",
            "shouldAddNewVisitForPet",
            "this.owners.save(owner6)",
        ),
        "Outcome_VisitSaveStepReached == "
        '\\E p \\in BookVisitInst : step_BookVisit[p] = "addVisitAndSave"',
        _test(
            "ConcurrentPetNameRequestAcceptedOnce",
            "PetClinicConcurrencyTests.java",
            "testDuplicatePetNameRaceConditionIsBlocked",
            "assertThat(countWithDuplicateName).isEqualTo(1)",
        ),
        "Outcome_ConcurrentPetNameRequestAcceptedOnce == Cardinality(successfulPetRequests) = 1",
        "====",
        "",
    ]
)

VALIDATED = KEPT.replace(
    """step_CreatePet[p] = "validatePet"
""",
    """step_CreatePet[p] = "validatePet" /\\ ~attr_CreatePet_hasErrors[p]
""",
)


def _checker(tmp_path: Path) -> TlcSpecChecker:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not default_jar().is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    work = tmp_path / "work"
    work.mkdir()
    return TlcSpecChecker(Path(found.stdout.strip()), default_jar(), work)


async def _refused(tmp_path: Path, fill: str) -> list[str]:
    files = (
        SysmlDocument("PetClinic/OwnerCare/OwnerCareState.tla", STATE),
        SysmlDocument(FILL, fill),
    )
    checker = _checker(tmp_path)
    readings = {m: await checker.read(files, m) for m in ("OwnerCareFill", "OwnerCareState")}
    spec = PartSpec(
        OWNERS, "OwnerCareFill", files, merged_reading("OwnerCareFill", readings), (), ()
    )
    found = outcome_problems((spec,), {OWNERS: read_tags(fill, FILL)}, ModelFacts((), frozenset()))
    assert all(p.code == "spec-test-outcome-unasserted" for p in found)
    return [p.message.split(" ", 1)[0] for p in found]


async def test_the_three_outcomes_that_only_reach_a_step_are_refused(tmp_path: Path) -> None:
    assert sorted(await _refused(tmp_path, KEPT)) == [
        "Outcome_OwnerPetCollectionAddsOnce",
        "Outcome_PetValidationStepReached",
        "Outcome_VisitSaveStepReached",
    ]


async def test_an_outcome_that_reads_the_value_its_assertion_is_about_is_not(
    tmp_path: Path,
) -> None:
    refused = await _refused(tmp_path, VALIDATED)

    assert "Outcome_PetValidationStepReached" not in refused
    assert "Outcome_ConcurrentPetNameRequestAcceptedOnce" not in refused
