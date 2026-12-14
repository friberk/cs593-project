"""The rules over pieces: what a piece file holds when a turn creates it, and that every piece has a
usage in its parent's definition. Pure, no IO.

A piece is a part definition one agent of its own, or the part's own agent, models: in the part's
own file, in a file directly under the part's folder, or (a main part) under the system's. The
spec's rule of pieces is in `ties.parts_with_pieces`, which this module reads them through.
"""

from collections.abc import Sequence
from pathlib import PurePosixPath

from mage_core.sysml import ModelElement, ModelFacts

from mage_modeling.cases import is_step_file, system_of
from mage_modeling.library import MAGE_FILE
from mage_modeling.problems import Problem
from mage_modeling.ties import parts_with_pieces

_SUFFIX = ".sysml"


def piece_problems(
    facts: ModelFacts,
    model_files: frozenset[str],
    part: str | None,
    writable: Sequence[str] | None,
) -> list[Problem]:
    """`piece-file-filled` (only with `writable`, the turn's patterns: a piece file the turn
    creates holds more than its package and its part definition) and `piece-unused` (a piece has
    no part usage in its parent's definition). `part` is the part under check, None for the
    whole model."""
    found: list[Problem] = []
    if writable is not None:
        found.extend(_filled(facts, model_files, part, writable))
    found.extend(_unused(facts, model_files, part))
    return found


def _writes(file: str, writable: Sequence[str]) -> bool:
    return any(PurePosixPath("/" + file).full_match(pattern) for pattern in writable)


def _filled(
    facts: ModelFacts, model_files: frozenset[str], part: str | None, writable: Sequence[str]
) -> list[Problem]:
    """The piece files this turn creates: files it may write that are not the system's file, the
    part's own file or a step file. Each holds only `package <N>` and `part def <N>`."""
    system = system_of(model_files)
    own = next((e.document for e in facts.elements if e.qualified_name == part), None)
    created = {
        file
        for file in model_files - {MAGE_FILE}
        if "/" in file
        and file.endswith(_SUFFIX)
        and file != own
        and not (system is not None and is_step_file(file, system))
        and _writes(file, writable)
    }
    found: list[Problem] = []
    for file in sorted(created):
        name = file.removesuffix(_SUFFIX).rsplit("/", 1)[-1]
        in_file = [e for e in facts.elements if e.document == file]
        allowed = _may_hold(in_file, name)
        refused = [e for e in in_file if e not in allowed]
        names = {e.qualified_name for e in refused}
        for element in refused:
            if any(element.qualified_name.startswith(f"{other}::") for other in names):
                continue  # inside a refused element: the outermost one is reported
            found.append(
                Problem(
                    "piece-file-filled",
                    element.qualified_name,
                    f"{file} is a piece file you create, so it holds only `package {name}` and "
                    f"`part def {name}`, with their doc and realizations: its own agent writes "
                    f"the rest. Remove {element.qualified_name}.",
                )
            )
    return found


def _may_hold(in_file: list[ModelElement], name: str) -> list[ModelElement]:
    """The elements a piece file named `name` may hold: its top-level packages, and the part
    definition `<name>` in each."""
    packages = {
        e.qualified_name for e in in_file if e.kind == "package" and "::" not in e.qualified_name
    }
    definitions = {f"{package}::{name}" for package in packages}
    return [
        e
        for e in in_file
        if e.qualified_name in packages
        or (e.kind == "part def" and e.qualified_name in definitions)
    ]


def _unused(facts: ModelFacts, model_files: frozenset[str], part: str | None) -> list[Problem]:
    """A piece with no part usage in its parent's definition; reported at the parent, whose file
    is where the usage belongs."""
    usages = {e.qualified_name for e in facts.elements if e.kind == "part"}
    typed = {(referring, referred) for referring, referred in facts.references}
    found: list[Problem] = []
    for parent, pieces in sorted(parts_with_pieces(facts, model_files).items()):
        if part is not None and parent != part:
            continue
        for piece in pieces:
            if any(
                referred == piece and referring in usages and referring.startswith(f"{parent}::")
                for referring, referred in typed
            ):
                continue
            found.append(
                Problem(
                    "piece-unused",
                    parent,
                    f"{piece} is a piece of {parent} but {parent} has no part typed by it: "
                    f"write `part {_usage_name(piece)} : {piece};` in {parent}.",
                )
            )
    return found


def _usage_name(piece: str) -> str:
    name = piece.rsplit("::", 1)[-1]
    return name[:1].lower() + name[1:]
