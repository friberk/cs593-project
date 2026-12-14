"""The `specification` stage (plan "Taming the turns", group 4): a TLA+ specification of what each
part does, derived MAGE's way and traced to the model and to the code.

One turn per part, after its pieces (the pass runs in waves, so a composition finds its pieces'
specifications written). Code writes everything it can decide from the model, before the agent's
round and after it (`_generates`, over `specs.generate`): for the part, and for each piece it
models in place in its file, the generated state, one action per accept and send of the model's
behavior, the environment, the hold and the cfgs, or, for a part with pieces, the composition of
its leaves. The agent writes only what needs reading the code, in one `<N>Fill.tla` per module:
its own state and the steps the model does not show, each generated action's guard and effect,
the bounds and the assumptions, the properties and the outcomes of the part's tests, each tied
to the model and to the code by a tag. Code holds the result; the repository's code is never run.
The agent writes no SysML: the computed `verdicts` pass writes the specification into the model.

Before it writes, the agent decides what of its part is worth specifying, and writes each decision
as a tag of its `Fill`. The turn lists two canonical packaged derivation skills (ADR 0050,
ADR 0065, ADR 0068) as reference; its own text governs where they differ.
"""

from mage_core.specs import SpecFile

from mage_modeling.problems import ProblemCode
from mage_modeling.recipe import EvidenceKind, GenerateInput, PartRef, Stage, Turn, TurnFacts
from mage_modeling.specs.generate import generated_files
from mage_modeling.specs.layout import FILL, spec_folder
from mage_modeling.stages.common import (
    GRAPH_EVIDENCE,
    WORKING_TOOLS,
    WORKSPACE,
    evidence,
    message,
    model_files,
    name_of,
)
from mage_modeling.stages.prompts import prompt
from mage_modeling.stages.results import SpecificationResult

_EVIDENCE: tuple[EvidenceKind, ...] = ("specification", "exits")
# Canonical packaged derivation skills (ADR 0050, ADR 0065, ADR 0068): how to write a
# specification from the code, and how to decide what to model. Validated against injected skills
# at recipe check.
_SKILLS = ("mage-spec-generation", "mage-code-analysis")
_POINTERS: tuple[tuple[ProblemCode, str], ...] = (
    ("spec-premise-unreached", "mage-spec-generation/references/properties.md"),
    ("spec-step-unreached", "mage-spec-generation/references/properties.md"),
    ("spec-check-incomplete", "mage-spec-generation/references/faults-and-bounds.md"),
    ("spec-check-unfinished", "mage-spec-generation/references/faults-and-bounds.md"),
)

_INTRO = prompt("specification-intro")

_LANGUAGE = prompt("specification-language")

# The one TLA+ module the texts show: the agent's file of the toy's Billing, beside the modules
# code writes for it (held to the real SANY and TLC by a test, with the generated `BillingState`
# and `Billing` of the toy's skeleton).
FORM = prompt("specification-form")

DECISION_FORM = prompt("specification-decision-form")
"""The worked example of setting the attributes decisions read, for `UpdateAccount` (`first
validation if hasErrors then showForm;`, `first identity if idMatches then save;`): the form's
errors and the account's id come from the request, from outside the part, so each is chosen once,
where the code tests it."""

_TASK = prompt("specification-task")

_WORKING = prompt("specification-working")

_RUBRIC = prompt("specification-rubric")


def definition_of(part: PartRef) -> str:
    """The part's definition, as every part's file declares it: `<Name>::<Name>`."""
    name = name_of(part)
    return f"{name}::{name}"


def spec_files_of(part: PartRef) -> str:
    """The folder of the part's specification files, inside the checkout."""
    return f"/{spec_folder(part.file)}"


def _writable(part: PartRef) -> tuple[str, ...]:
    return (f"{spec_files_of(part)}/*{FILL}",)


def _message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    name = name_of(part)
    folder = spec_files_of(part)
    task = (
        f"Write the specification of your part, `{name}`, in `{folder}/{name}{FILL}`, and of each "
        f"piece modelled in place in your part's file that performs an action, in "
        f"`{folder}/<Piece>{FILL}`. MAGE has written there the rest of each module it generates: "
        "the evidence shows each one, or says why MAGE generates none."
    )
    if part.is_root:
        task += " Your part is the system itself."
    return message(
        instruction,
        f"{task}\n",
        *evidence(facts),
        model_files(facts),
    )


def _generates(given: GenerateInput) -> tuple[SpecFile, ...]:
    return generated_files(definition_of(given.part), given.facts, given.files, given.readings)


SPECIFICATION = Stage(
    name="specification",
    needs=frozenset({"requirements"}),
    gives=frozenset({"specification"}),
    before=None,
    after=Turn(
        instructions="\n".join(
            (_INTRO, WORKSPACE, _LANGUAGE, _TASK, WORKING_TOOLS, GRAPH_EVIDENCE, _WORKING)
        ),
        rubric=_RUBRIC,
        result_type=SpecificationResult,
        writable=_writable,
        message=_message,
        evidence=_EVIDENCE,
        reads=("own tests",),
        generates=_generates,
        skills=_SKILLS,
        pointers=_POINTERS,
        runs_when="MAGE generates a module",
    ),
)
