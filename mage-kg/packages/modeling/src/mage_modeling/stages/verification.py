"""The `verification` stage (requirements and views design, section 4.2): what each part's tests
check, as verification cases.

One turn per part, after its pieces: the part's agent writes one verification case for each group
of its own test files that checks one thing, with what those tests reach most as its subject (the
part, or a piece modelled in place in its file) and the test files as its realization, and states
each of its test files that checks nothing. What a case says is observed: MAGE holds each test
file to its subject through the code graph.
"""

from mage_modeling.recipe import EvidenceKind, PartRef, Stage, Turn, TurnFacts
from mage_modeling.scaffolds.packages import verification_package
from mage_modeling.stages.common import (
    evidence,
    instructions,
    language,
    message,
    model_files,
    name_of,
)
from mage_modeling.stages.prompts import prompt
from mage_modeling.stages.results import VerificationResult

_EVIDENCE: tuple[EvidenceKind, ...] = ("tests",)

_INTRO = prompt("verification-intro")

_CASES_ONLY = prompt("verification-cases-only")

LIBRARIES = """\
Use only the standard libraries (`ScalarValues`, `ISQ`, `SI`, `Collections`, `Base`), the model's \
own packages and `Mage`. The exact checks refuse any other library.
"""

# The one block of SysML the texts show (held to the real OpenSysML by a test, with `Mage.sysml`
# and the packages it names beside it).
FORM = prompt("verification-form")

# The system's case of a test file the code graph relates to no code (held to the real OpenSysML
# by the same test as `FORM`).
SYSTEM_FORM = prompt("verification-system-form")

_TASK = prompt("verification-task")

_RUBRIC = prompt("verification-rubric")


def system_of(part: PartRef) -> str:
    """The system's name: the first segment of a part's path."""
    return part.path.split("/", 1)[0]


def verification_file(part: PartRef) -> str:
    """The one file of a part's verification cases, inside the checkout."""
    return f"/{system_of(part)}/{name_of(part)}Verification.sysml"


def _writable(part: PartRef) -> tuple[str, ...]:
    return (verification_file(part),)


def _message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    name = name_of(part)
    task = (
        f"Write the verification cases of your part, `{name}`, in `{verification_file(part)}`, "
        f"as the package `{name}Verification`."
    )
    if part.is_root:
        task += " Your part is the system itself: your test files are those that reach no part."
    return message(
        instruction,
        f"{task}\n",
        *evidence(facts),
        model_files(facts),
    )


VERIFICATION = Stage(
    name="verification",
    needs=frozenset({"behavior"}),
    gives=frozenset({"verification"}),
    before=None,
    after=Turn(
        instructions=instructions(
            _INTRO, _TASK, _EVIDENCE, language=language(_CASES_ONLY, LIBRARIES)
        ),
        rubric=_RUBRIC,
        result_type=VerificationResult,
        writable=_writable,
        message=_message,
        evidence=_EVIDENCE,
        reads=("own tests",),
        runs_when="the part has test files",
        prepare=(verification_package,),
    ),
)
