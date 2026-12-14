"""The `structure` stage (spec section 11): a part's inside, cut into pieces, then connected."""

from mage_modeling.recipe import EvidenceKind, PartRef, Stage, Turn, TurnFacts
from mage_modeling.scaffolds.joins import joins_scaffold
from mage_modeling.scaffolds.pieces import pieces_scaffold
from mage_modeling.scaffolds.ports import ports_refusal, ports_scaffold
from mage_modeling.stages.common import (
    evidence,
    instructions,
    listing,
    message,
    model_files,
    name_of,
)
from mage_modeling.stages.prompts import prompt
from mage_modeling.stages.prompts.catalog import STRUCTURE_NOTES
from mage_modeling.stages.results import ConnectResult, CutResult

_CUT_EVIDENCE: tuple[EvidenceKind, ...] = ("boundary", "shape", "pieces")
_CONNECT_EVIDENCE: tuple[EvidenceKind, ...] = ("pieces",)

_NOTES = STRUCTURE_NOTES

_CUT_INTRO = prompt("structure-cut-intro")

_CUT_TASK = prompt("structure-cut-task")

_CUT_RUBRIC = prompt("structure-cut-rubric")

_CONNECT_INTRO = prompt("structure-connect-intro")

_CONNECT_TASK = prompt("structure-connect-task")

_CONNECT_RUBRIC = prompt("structure-connect-rubric")


def _own_file_and_pieces(part: PartRef) -> tuple[str, ...]:
    # the part's own file, and the files of its pieces, `<part path>/<Piece>.sysml`
    return (f"/{part.file}", f"/{part.path}/*.sysml")


def _own_file(part: PartRef) -> tuple[str, ...]:
    return (f"/{part.file}",)


def _cut_message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    name = name_of(part)
    return message(
        instruction,
        f"Model the inside of your part, `{name}`. Its file is `/{part.file}` and its definition "
        f"is `{name}::{name}`. A piece you hand to an agent of its own gets the file "
        f"`/{part.path}/<Piece>.sysml`.\n",
        *evidence(facts),
        model_files(facts),
    )


def _connect_message(part: PartRef, facts: TurnFacts, instruction: str) -> str:
    task = (
        f"Connect your part's pieces, in `/{part.file}`. The pieces with agents of their own have "
        f"finished, and their files are directly under `/{part.path}/`."
    )
    if part.is_root:
        task += (
            " Your part is the system itself, so what connects it to its outside is yours as "
            f"well: in the context package in `/{part.file}`, connect the system to the outside "
            "services (give each connection a name), through ports on the system that its main "
            "parts' ports reach by `bind`."
        )
    return message(
        instruction,
        f"{task}\n",
        listing("The pieces with agents of their own:", facts.pieces),
        *evidence(facts),
        model_files(facts),
    )


STRUCTURE = Stage(
    name="structure",
    needs=frozenset({"parts"}),
    gives=frozenset({"structure"}),
    before=Turn(
        instructions=instructions(_CUT_INTRO, _CUT_TASK, _CUT_EVIDENCE),
        rubric=_CUT_RUBRIC,
        result_type=CutResult,
        writable=_own_file_and_pieces,
        message=_cut_message,
        evidence=_CUT_EVIDENCE,
        scaffolds=(pieces_scaffold, ports_scaffold),
        refusals=(ports_refusal,),
    ),
    after=Turn(
        instructions=instructions(_CONNECT_INTRO, _CONNECT_TASK, _CONNECT_EVIDENCE),
        rubric=_CONNECT_RUBRIC,
        result_type=ConnectResult,
        writable=_own_file,
        message=_connect_message,
        evidence=_CONNECT_EVIDENCE,
        ties=True,
        runs_when="the part has pieces",
        scaffolds=(joins_scaffold,),
    ),
)
