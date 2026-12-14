"""The `behavior` stage (spec 2026-11-25, section 6): what each part does at its ports.

One turn per part, after its pieces: the part's agent writes an action for each way into the
part, adds a port its behavior needs on its own side, carries its pieces' open ports up, and asks
another part for an item through its result.
"""

from mage_core.sysml import ElementKind

from mage_modeling.recipe import EvidenceKind, PartRef, Stage, Turn, TurnFacts
from mage_modeling.requests import answer_refusal, request_refusal
from mage_modeling.scaffolds.joins import joins_scaffold
from mage_modeling.scaffolds.performs import performs_scaffold
from mage_modeling.stages.common import (
    evidence,
    instructions,
    language,
    listing,
    message,
    model_files,
    name_of,
)
from mage_modeling.stages.prompts import prompt
from mage_modeling.stages.results import BehaviorResult

_EVIDENCE: tuple[EvidenceKind, ...] = ("boundary", "pieces", "owed exits")

_INTRO = prompt("behavior-intro")

_BEHAVIOR_ONLY = prompt("behavior-behavior-only")

_LIBRARIES = prompt("behavior-libraries")

# The one block of SysML the texts show (spec 6.2: held to the real OpenSysML by a test).
FORM = prompt("behavior-form")

_TASK = prompt("behavior-task")

_RUBRIC = prompt("behavior-rubric")


def _own_file(part: PartRef) -> tuple[str, ...]:
    return (f"/{part.file}",)


def _notes_file(part: PartRef) -> str:
    return "AGENTS.md" if part.is_root else f"{part.path}.md"


def _message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    task = (
        f"Write the behavior of your part, `{name_of(part)}`, in `/{part.file}`. Your notes file "
        f"is `{_notes_file(part)}`, which you write with `notes`."
    )
    if part.is_root:
        task += " Your part is the system itself: it has no boundary in the code."
    return message(
        instruction,
        f"{task}\n",
        listing("The pieces with agents of their own:", facts.pieces),
        *evidence(facts),
        model_files(facts),
    )


# What a behavior turn may add to the files the structure pass published (`kept`): the behavior
# forms of `_BEHAVIOR_ONLY` and `FORM`, and the ports, items and connections they need; nothing it
# published may change.
KEEPS: frozenset[ElementKind] = frozenset(
    {
        "port def",
        "port",
        "item def",
        "item",
        "attribute",
        "action def",
        "action",
        "accept",
        "send",
        "reference",
        "perform",
        "succession",
        "decision",
        "state def",
        "state",
        "transition",
        "connection",
        "interface",
    }
)

BEHAVIOR = Stage(
    name="behavior",
    needs=frozenset({"structure"}),
    gives=frozenset({"behavior"}),
    before=None,
    after=Turn(
        instructions=instructions(
            _INTRO, _TASK, _EVIDENCE, language=language(_BEHAVIOR_ONLY, _LIBRARIES)
        ),
        rubric=_RUBRIC,
        result_type=BehaviorResult,
        writable=_own_file,
        message=_message,
        evidence=_EVIDENCE,
        ties=True,
        keeps=KEEPS,
        scaffolds=(joins_scaffold, performs_scaffold),
        refusals=(request_refusal, answer_refusal),
    ),
)
