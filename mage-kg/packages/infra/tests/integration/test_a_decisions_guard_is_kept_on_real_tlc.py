"""A decision's guard is kept in the specification (`mtk-dq6.37`), on the real OpenSysML, SANY
and TLC (the TLA+ tools ship with `mage_infra`).

`UpdateOwner` is copied by hand from the first spring-petclinic model that reached the
specification pass (`OwnerCare.sysml`): a submitted owner goes back to its form when validation
found errors, back to the edit page when its id differs from the route's, and is saved only
otherwise. The Fill is the stub with one hook written: `validateOwner`'s Effect chooses
`hasErrors` and `idMatchesRoute` (the code reads both from outside the part: the binding result
and the route), before `UNCHANGED agentVars` (TLC 1.7.4, for which the skeleton was written,
refused that of an empty tuple while a variable was still unassigned). The property "a save is
only reached when the validation passed and the id matched" holds with the guards the generator
now reads, and is violated when the guards are free choices again, as the generator wrote them
before.
"""

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.specs import SpecRun
from mage_core.sysml import ModelFacts, SysmlDocument
from mage_infra.specs import TlcSpecChecker, default_jar
from mage_infra.sysml import OpenSysmlTool
from mage_modeling.specs import PartSpec
from mage_modeling.specs.configs import configs
from mage_modeling.specs.generate import chained
from mage_modeling.specs.skeleton import leaf_files, not_followed
from mage_modeling.specs.tags import read_tags
from mage_modeling.specs.verdicts import run_problems

JAR = default_jar()
REPOSITORY = Path(__file__).resolve().parents[4]
PART = "OwnerCare::OwnerCare"
UPDATE = "OwnerCare::UpdateOwner"

MODEL = """\
package OwnerCare {
    private import ScalarValues::*;

    item def OwnerWebRequest;
    item def WebResponse {
        attribute outcome : ScalarValues::String;
    }
    port def OwnerWebPort {
        doc /* Owner requests in, web responses out. */
        in item request : OwnerWebRequest;
        out item response : WebResponse;
    }

    action def UpdateOwner {
        doc /* Way in: a submitted owner update at the owner web port. */
        in port requests : OwnerWebPort;
        action takeRequest accept request : OwnerWebRequest via requests;
        attribute hasErrors : ScalarValues::Boolean;
        attribute idMatchesRoute : ScalarValues::Boolean;
        action validateOwner;
        decide validation;
        decide routeIdentifier;
        action returnForm send new WebResponse(outcome = "owner-form") via requests;
        action returnEditRedirect send new WebResponse(outcome = "owner-edit-redirect")
            via requests;
        action setRouteIdAndSave;
        action returnDetailsRedirect send new WebResponse(outcome = "owner-details-redirect")
            via requests;
        first start then takeRequest;
        first takeRequest then validateOwner;
        first validateOwner then validation;
        first validation if hasErrors then returnForm;
        first validation if not hasErrors then routeIdentifier;
        first routeIdentifier if not idMatchesRoute then returnEditRedirect;
        first routeIdentifier if idMatchesRoute then setRouteIdAndSave;
        first returnForm then takeRequest;
        first returnEditRedirect then takeRequest;
        first setRouteIdAndSave then returnDetailsRedirect;
        first returnDetailsRedirect then takeRequest;
    }

    part def OwnerCare {
        doc /* Owners, as the web pages keep them. */
        port ownerRequests : OwnerWebPort;
        perform action updateOwner : UpdateOwner {
            in port requests = OwnerCare::ownerRequests;
        }
    }
}
"""

VALIDATE_STUB = (
    "UpdateOwner_validateOwner_Effect(p) ==\n"
    "    /\\ \\E v \\in BOOLEAN : attr_UpdateOwner_hasErrors' = "
    "[attr_UpdateOwner_hasErrors EXCEPT ![p] = v]\n"
    "    /\\ \\E v \\in BOOLEAN : attr_UpdateOwner_idMatchesRoute' = "
    "[attr_UpdateOwner_idMatchesRoute EXCEPT ![p] = v]\n"
    "    /\\ UNCHANGED agentVars\n"
)
"""The stub's hook: it chooses both attributes freely (`mtk-dq6.49`)."""
UNSET = "UpdateOwner_validateOwner_Effect(p) == UNCHANGED agentVars\n"
"""A hook that sets neither attribute, as the stub's did before `mtk-dq6.49`."""
VALIDATE = """\
UpdateOwner_validateOwner_Effect(p) ==
    /\\ \\E e \\in BOOLEAN :
        attr_UpdateOwner_hasErrors' = [attr_UpdateOwner_hasErrors EXCEPT ![p] = e]
    /\\ \\E m \\in BOOLEAN :
        attr_UpdateOwner_idMatchesRoute' = [attr_UpdateOwner_idMatchesRoute EXCEPT ![p] = m]
    /\\ UNCHANGED agentVars
"""
PROPERTY = """\
\\* @model SaveOnlyWhenValid OwnerCare::UpdateOwner
\\* @unstated SaveOnlyWhenValid "OwnerController saves only a valid owner whose id is the route's."
SaveOnlyWhenValid ==
    \\A p \\in UpdateOwnerInst :
        step_UpdateOwner[p] = "setRouteIdAndSave" =>
            ~attr_UpdateOwner_hasErrors[p] /\\ attr_UpdateOwner_idMatchesRoute[p]
====
"""


def _java() -> Path:
    found = subprocess.run(
        ["mise", "which", "java"], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )
    if found.returncode != 0 or not JAR.is_file():
        pytest.fail("Java for the TLA+ tools is missing: run `mise install` once")
    return Path(found.stdout.strip())


@pytest.fixture
async def facts() -> ModelFacts:
    tool = await OpenSysmlTool.start()
    try:
        documents = [SysmlDocument("PetClinic/OwnerCare.sysml", MODEL)]
        assert await tool.check(documents) == (), "the model is valid SysML"
        return await tool.facts(documents)
    finally:
        await tool.close()


def free_guards(facts: ModelFacts) -> ModelFacts:
    """The facts with every guard unread, as the generator took a guard over an attribute
    before: each guarded succession a free choice."""
    return replace(
        facts,
        successions=tuple(replace(s, guard=None) if s.guarded else s for s in facts.successions),
    )


async def check(facts: ModelFacts, tmp_path: Path, validate: str = VALIDATE) -> SpecRun:
    """The base cfg's run of the generated modules, with the stub as the Fill but for
    `validateOwner`'s Effect (`validate`) and the property."""
    assert not_followed(PART, facts) == ()
    generated = leaf_files(PART, facts)
    # with no guard read, the hook sets no attribute and the stub chooses none
    stub = VALIDATE_STUB if VALIDATE_STUB in generated.stub.text else UNSET
    assert stub in generated.stub.text
    fill = generated.stub.text.replace(stub, validate).replace("====\n", PROPERTY)
    files = (
        generated.state,
        SysmlDocument(generated.stub.path, fill),
        generated.run,
    )
    tlc = TlcSpecChecker(java=_java(), jar=JAR, work=tmp_path / "work")
    readings = {
        module: await tlc.read(files, module)
        for module in ("OwnerCareState", "OwnerCareFill", "OwnerCare")
    }
    reading = chained("OwnerCare", readings)
    assert reading is not None
    base = next(
        c for c in configs("OwnerCare", reading, read_tags(fill, "f")) if c.name == "OwnerCare"
    )
    assert "SaveOnlyWhenValid" in base.text
    return await tlc.check(files, "OwnerCare", base, deadline_s=120.0)


async def test_the_real_tool_reads_each_guard_over_an_attribute_of_the_action(
    facts: ModelFacts,
) -> None:
    guards = {
        (s.source, s.target): s.guard for s in facts.successions if s.action == UPDATE and s.guarded
    }
    assert {k: (g.reads, g.negated) for k, g in guards.items() if g is not None} == {
        ("validation", "returnForm"): (("", "hasErrors"), False),
        ("validation", "routeIdentifier"): (("", "hasErrors"), True),
        ("routeIdentifier", "returnEditRedirect"): (("", "idMatchesRoute"), True),
        ("routeIdentifier", "setRouteIdAndSave"): (("", "idMatchesRoute"), False),
    }


async def test_a_save_after_a_failed_validation_is_unreachable_with_the_guards_read(
    facts: ModelFacts, tmp_path: Path
) -> None:
    run = await check(facts, tmp_path)

    assert run.outcome == "holds", run.message
    assert run.coverage["UpdateOwner_setRouteIdAndSave"] > 0
    assert run.coverage["UpdateOwner_returnForm"] > 0
    assert run.coverage["UpdateOwner_returnEditRedirect"] > 0


async def test_with_the_guards_free_choices_again_a_save_after_a_failed_validation_is_reached(
    facts: ModelFacts, tmp_path: Path
) -> None:
    run = await check(free_guards(facts), tmp_path)

    assert run.outcome == "violated"
    assert run.violated == "SaveOnlyWhenValid"


# --- what holds the assignment of an attribute a decision reads -------------------------------


def judged(run: SpecRun) -> list[tuple[str, str]]:
    """What the run fails the turn for, as `(code, message)`, with each step's `@model`."""
    spec = PartSpec(PART, "OwnerCare", (), None, (), (run,))
    models = {
        name: f"{UPDATE}::{name.removeprefix('UpdateOwner_')}"
        for name in run.coverage
        if name.startswith("UpdateOwner_")
    }
    return [(p.code, p.message) for p in run_problems(spec, models, deadline_s=120.0)]


async def test_an_effect_that_leaves_the_attribute_unset_is_a_tlc_error_that_names_it(
    facts: ModelFacts, tmp_path: Path
) -> None:
    """Left as the stub has it, the Effect sets nothing: TLC refuses the step, which the existing
    rule reports as the check's error, after a run, in TLC's words. TLC 1.8's words name the
    attribute left unset and the action that left it (1.7.4's named `UNCHANGED agentVars`)."""
    run = await check(facts, tmp_path, UNSET)

    assert run.outcome == "error"
    [(code, message)] = judged(run)
    assert code == "spec-check-error"
    assert "attr_UpdateOwner_hasErrors" in message
    assert "UpdateOwner_validateOwner" in message


async def test_an_attribute_set_to_one_value_leaves_a_branch_unreached(
    facts: ModelFacts, tmp_path: Path
) -> None:
    """Set to one value, the decision never takes its other way: the existing coverage rule
    holds both branches of a decision (a generated step not taken in the base run)."""
    never = """\
UpdateOwner_validateOwner_Effect(p) ==
    /\\ attr_UpdateOwner_hasErrors' = [attr_UpdateOwner_hasErrors EXCEPT ![p] = FALSE]
    /\\ attr_UpdateOwner_idMatchesRoute' = [attr_UpdateOwner_idMatchesRoute EXCEPT ![p] = TRUE]
    /\\ UNCHANGED agentVars
"""
    run = await check(facts, tmp_path, never)

    assert run.outcome == "holds"
    unreached = [message for code, message in judged(run) if code == "spec-step-unreached"]
    assert [m.split(" is never")[0] for m in unreached] == [
        "the action UpdateOwner_returnEditRedirect",
        "the action UpdateOwner_returnForm",
    ]
