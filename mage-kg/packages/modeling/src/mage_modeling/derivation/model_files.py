"""What the runner reads off the model's files: the file at its top and the root part, the
pieces of a part with files of their own, which file declares a definition and which code
files a definition's patterns realize.
"""

from collections.abc import Sequence

from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.cases import is_step_file
from mage_modeling.derivation.errors import invalid
from mage_modeling.derivation.names import SUFFIX, definition_of
from mage_modeling.library import MAGE_FILE
from mage_modeling.patterns import PatternError, matched
from mage_modeling.recipe import PartRef


def gated_path(part: PartRef, documents: Sequence[SysmlDocument]) -> str:
    """The part's path for its gate: the root's is the stem of the one file at the checkout's
    top (`""` while there is none, or more than one, which its checks report)."""
    if not part.is_root:
        return part.path
    top = top_files(documents)
    return top[0].removesuffix(SUFFIX) if len(top) == 1 else ""


def in_a_piece(path: str, owner: str) -> bool:
    """Whether the model file `path` is a file of one of the pieces under the part whose path
    is `owner` (any depth), and not one of the files of steps 5 and 6. Nothing is, while the
    part has no path."""
    return bool(owner) and path.startswith(f"{owner}/") and not holds_no_part(path)


def pieced(part: PartRef, documents: Sequence[SysmlDocument]) -> str:
    """The definition of the part whose pieces a turn's separations are held for: the part's own;
    at the nameless root (the system turn), the system's, named by the one model file at the
    model's top as `_pieces_text` names it. `""`, which is no part's, when the top has not
    exactly one file."""
    if part.path:
        return definition_of(part)
    top = top_files(documents)
    if len(top) != 1:
        return ""
    name = top[0].removesuffix(SUFFIX)
    return f"{name}::{name}"


def root_of(documents: Sequence[SysmlDocument]) -> str:
    """The root part's path: the stem of the one model file at the model's top, or `""` while
    there is none. Two or more leave no part to walk the model from."""
    if refused := top_refused(documents):
        raise invalid(refused)
    top = top_files(documents)
    return top[0].removesuffix(SUFFIX) if top else ""


def top_refused(documents: Sequence[SysmlDocument]) -> str | None:
    """Why the model has no one file at its top to walk it from (it has two or more); None when
    it has one, or none yet. A rule of the result (`_result_rules`)."""
    top = top_files(documents)
    if len(top) <= 1:
        return None
    return (
        f"The model has {len(top)} files at its top, {', '.join(top)}: a model has one, the "
        "system's own file, and every other file of the model lies in its folder."
    )


def top_files(documents: Sequence[SysmlDocument]) -> list[str]:
    """The model's files at its top, but MAGE's library: the system's own file, or more."""
    return [
        document.path
        for document in documents
        if "/" not in document.path and document.path != MAGE_FILE
    ]


def declares(facts: ModelFacts, definition: str, file: str) -> bool:
    """Whether `file` declares the part definition `definition`."""
    return any(
        element.qualified_name == definition
        and element.kind == "part def"
        and element.document == file
        for element in facts.elements
    )


def pieces_of(part: PartRef, documents: Sequence[SysmlDocument]) -> tuple[str, ...]:
    """The part's pieces with files of their own: the model files directly under its folder, but
    the files of steps 5 and 6, which hold no part."""
    if not part.path:
        return ()
    folder = f"{part.path}/"
    return tuple(
        sorted(
            document.path.removeprefix(folder).removesuffix(SUFFIX)
            for document in documents
            if document.path.startswith(folder)
            and "/" not in document.path.removeprefix(folder)
            and document.path.endswith(SUFFIX)
            and not holds_no_part(document.path)
        )
    )


def holds_no_part(path: str) -> bool:
    """Whether the model file `path` is one of steps 5 and 6, in the system's folder."""
    return is_step_file(path, path.split("/", 1)[0])


def realized(facts: ModelFacts, definition: str, files: frozenset[str]) -> frozenset[str]:
    """The files the patterns of `definition` match; a malformed pattern matches nothing."""
    found = frozenset[str]()
    for element in facts.elements:
        if element.qualified_name == definition:
            for pattern in element.realizations:
                try:
                    found |= matched(pattern, files)
                except PatternError:
                    continue
    return found
