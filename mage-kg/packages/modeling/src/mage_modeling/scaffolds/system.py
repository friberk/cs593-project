"""The system turn's scaffold: the system's parts tree and its context, written from the model."""

from mage_core.sysml import AddPackage, AddPart, AddPartDef, ModelEdit, ModelFacts

from mage_modeling import cases, ties
from mage_modeling.recipe import ScaffoldInput
from mage_modeling.scaffolds import free_name, lower_first


def system_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """The edits that give the system's file what the system turn leaves to code: one part usage
    in the system's definition for each main part that none types, and `part def <System>Context`
    with the system and every outside service of the context package as its parts, the package and
    the definition added where they are missing. Nothing for a model with no system file, or no
    system definition."""
    system = cases.system_of(d.path for d in given.documents)
    facts = given.facts
    root = f"{system}::{system}"
    if system is None or root not in _names(facts):
        return ()
    return (*_parts_tree(facts, given, system, root), *_context(facts, system, root))


def _names(facts: ModelFacts) -> set[str]:
    return {e.qualified_name for e in facts.elements}


def _typed_in(facts: ModelFacts, owner: str) -> set[str]:
    """The definitions the usages directly in `owner` are typed by."""
    prefix = f"{owner}::"
    return {
        referred
        for referring, referred in facts.references
        if referring.startswith(prefix) and "::" not in referring.removeprefix(prefix)
    }


def _parts_tree(
    facts: ModelFacts, given: ScaffoldInput, system: str, root: str
) -> tuple[ModelEdit, ...]:
    files = frozenset(d.path for d in given.documents)
    pieces = ties.parts_with_pieces(facts, files).get(root, ())
    typed = _typed_in(facts, root)
    added: set[str] = set()  # the usages these edits add, which the model does not hold yet
    edits: list[ModelEdit] = []
    for piece in pieces:
        if piece in typed:
            continue
        name = free_name(facts, root, lower_first(_name(piece)), added)
        added.add(name)
        edits.append(AddPart(f"{system}.sysml", root, name, piece))
    return tuple(edits)


def _context(facts: ModelFacts, system: str, root: str) -> tuple[ModelEdit, ...]:
    package = f"{system}Context"
    definition = f"{package}::{package}"
    document = f"{system}.sysml"
    names = _names(facts)
    edits: list[ModelEdit] = []
    if package not in names:
        edits.append(AddPackage(document, package))
    if definition not in names:
        edits.append(
            AddPartDef(
                document,
                package,
                package,
                f"{system} and the services outside it that it talks to.",
            )
        )
    typed = _typed_in(facts, definition)
    services = sorted(
        e.qualified_name
        for e in facts.elements
        if e.kind == "part def"
        and e.qualified_name.startswith(f"{package}::")
        and "::" not in e.qualified_name.removeprefix(f"{package}::")
        and e.qualified_name != definition
    )
    added: set[str] = set()  # the usages these edits add, which the model does not hold yet
    for type_ in (root, *services):
        if type_ not in typed:
            name = free_name(facts, definition, lower_first(_name(type_)), added)
            added.add(name)
            # a service is named as the context definition's scope resolves it: inside the
            # package, whose name the definition shadows, `Context::Service` does not resolve
            written = _name(type_) if type_ != root else type_
            edits.append(AddPart(document, definition, name, written))
    return tuple(edits)


def _name(qualified: str) -> str:
    return qualified.rsplit("::", 1)[-1]
