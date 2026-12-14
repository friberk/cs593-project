"""A cutting turn's scaffold: the part's definition uses each of its pieces as a part."""

from dataclasses import replace

from mage_core.sysml import AddPart, ModelEdit, ModelElement

from mage_modeling.recipe import ScaffoldInput
from mage_modeling.scaffolds import free_name, lower_first
from mage_modeling.ties import parts_with_pieces


def pieces_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A part usage in the part's definition for each of its pieces that none types: an own-agent
    piece (`Gateway::Gateway`) or one modelled in place (`Payments::Checkout`, typed `Checkout`: the
    part's definition shadows its package). The usage is named for the piece, numbered where the
    name is taken. The root gets none (its pieces are the
    system scaffold's), and neither does a part whose definition is not declared."""
    part, facts = given.part, given.facts
    if part.is_root:
        return ()
    name = part.path.rsplit("/", 1)[-1]
    definition = f"{name}::{name}"
    if all(e.qualified_name != definition for e in facts.elements):
        return ()
    files = frozenset(d.path for d in given.documents)
    pieces = parts_with_pieces(facts, files).get(definition, ())
    prefix = f"{definition}::"
    used = {
        piece
        for referring, piece in facts.references
        if referring.startswith(prefix) and "::" not in referring.removeprefix(prefix)
    }
    edits: list[ModelEdit] = []
    for piece in pieces:
        if piece in used:
            continue
        short = piece.rsplit("::", 1)[-1]
        usage = free_name(facts, definition, lower_first(short))
        # inside the part's own package `Payments::Checkout` would resolve `Payments` to the part
        # definition, so a piece of that package is named as the owner's scope resolves it
        written_as = short if piece.rsplit("::", 1)[0] == name else piece
        edits.append(AddPart(part.file, definition, usage, written_as))
        # a later piece must not take this name: the facts do not hold it yet
        written = ModelElement(f"{prefix}{usage}", "part", part.file, None, None, (), ())
        facts = replace(facts, elements=(*facts.elements, written))
    return tuple(edits)
