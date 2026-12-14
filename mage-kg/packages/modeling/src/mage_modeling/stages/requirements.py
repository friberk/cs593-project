"""The `requirements` stage (requirements and views design, sections 4.3 and 4.4): what the
system is for, at the root.

One turn at the system: its agent writes the use cases, which are observed (each step is a way in
the behavior pass wrote, and every way in is a step or is stated as no use case), and the
requirements, which are stated (each quoted from one document or test of the repository). Its
result names each `satisfy` (a requirement and the part whose code does what it says) and each
`verify` (a case whose tests check a requirement), by their definitions; code writes the
requirement's one usage, each `satisfy` with the usage that names its part, and each `verify`
(`scaffolds.requirements`). A gap is left a gap: MAGE reports it as a finding.
"""

from mage_modeling.recipe import EvidenceKind, PartRef, Stage, Turn, TurnFacts
from mage_modeling.scaffolds.packages import requirements_package
from mage_modeling.scaffolds.requirements import (
    requirement_usages,
    requirements_refusal,
    satisfies_scaffold,
    verifies_scaffold,
)
from mage_modeling.scaffolds.verifies import quoted_verifies
from mage_modeling.stages.common import (
    evidence,
    instructions,
    language,
    message,
    model_files,
    name_of,
)
from mage_modeling.stages.prompts import catalog as _catalog
from mage_modeling.stages.prompts import prompt
from mage_modeling.stages.results import RequirementsResult
from mage_modeling.stages.verification import LIBRARIES, system_of

_EVIDENCE: tuple[EvidenceKind, ...] = ("ways in", "documents", "observations")

_INTRO = prompt("requirements-intro")

_WHAT = prompt("requirements-what")

# The forms the texts show inline: the entries of the result that name the example's `satisfy`
# and `verify`, and what MAGE writes from the first (held to the result type and, written by the
# scaffolds into the example, to the real OpenSysML, with `Mage.sysml` and the packages they name
# beside them). Defined in `stages/prompts/catalog.py`.
SATISFY_BY_MAIN_PART = _catalog.SATISFY_BY_MAIN_PART
SATISFY_BY_PIECE = _catalog.SATISFY_BY_PIECE
SATISFY_BY_SYSTEM = _catalog.SATISFY_BY_SYSTEM
WRITTEN_SATISFY = _catalog.WRITTEN_SATISFY
VERIFY = _catalog.VERIFY
ACTOR = _catalog.ACTOR

FORM = prompt("requirements-form")

_TASK = prompt("requirements-task")

_RUBRIC = prompt("requirements-rubric")


def requirements_file(part: PartRef) -> str:
    """The one file of the system's use cases and requirements, inside the checkout."""
    return f"/{system_of(part)}/Requirements.sysml"


def _writable(part: PartRef) -> tuple[str, ...]:
    return (
        requirements_file(part),
        f"/{part.file}",
        f"/{system_of(part)}/*Verification.sysml",
    )


def _message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    name = name_of(part)
    task = (
        f"Write the use cases and the requirements of the system, `{name}`, in "
        f"`{requirements_file(part)}`, as the package `{name}Requirements`."
    )
    return message(
        instruction,
        f"{task}\n",
        *evidence(facts),
        model_files(facts),
    )


REQUIREMENTS = Stage(
    name="requirements",
    needs=frozenset({"verification"}),
    gives=frozenset({"requirements"}),
    before=None,
    after=Turn(
        instructions=instructions(_INTRO, _TASK, _EVIDENCE, language=language(_WHAT, LIBRARIES)),
        rubric=_RUBRIC,
        result_type=RequirementsResult,
        writable=_writable,
        message=_message,
        evidence=_EVIDENCE,
        reads=("documents", "tests"),
        prepare=(requirements_package,),
        # it adds an actor's `part def` to the context, an outside part, and `verify`, no element
        keeps=frozenset(),
        runs_when="the model has ways in or documents",
        # the usages first, since the other three name them
        scaffolds=(requirement_usages, quoted_verifies, satisfies_scaffold, verifies_scaffold),
        refusals=(requirements_refusal,),
    ),
)
