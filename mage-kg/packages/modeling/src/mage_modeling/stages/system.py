"""The `system` stage (spec section 10): the system, its outside and its main parts, at the root."""

from mage_modeling.recipe import EvidenceKind, PartRef, Stage, Turn, TurnFacts
from mage_modeling.scaffolds.system import system_scaffold
from mage_modeling.stages.common import (
    evidence,
    instructions,
    message,
    model_files,
)
from mage_modeling.stages.prompts import prompt
from mage_modeling.stages.results import SystemResult

_EVIDENCE: tuple[EvidenceKind, ...] = ("folders", "shape", "pieces")

_INTRO = prompt("system-intro")

_TASK = prompt("system-task")

_RUBRIC = prompt("system-rubric")


def _writable(part: PartRef) -> tuple[str, ...]:
    # the system's file, `<System>.sysml`, and one file per main part, `<System>/<Part>.sysml`
    return ("/*.sysml", "/*/*.sysml")


def _message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    return message(
        instruction,
        "Write the system, its outside and its main parts, from the repository.\n",
        *evidence(facts),
        model_files(facts),
    )


SYSTEM = Stage(
    name="system",
    needs=frozenset(),
    gives=frozenset({"parts"}),
    before=Turn(
        instructions=instructions(_INTRO, _TASK, _EVIDENCE),
        rubric=_RUBRIC,
        result_type=SystemResult,
        writable=_writable,
        message=_message,
        evidence=_EVIDENCE,
        scaffolds=(system_scaffold,),
    ),
    after=None,
)
