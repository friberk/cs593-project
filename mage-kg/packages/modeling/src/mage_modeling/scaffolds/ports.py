"""A cutting turn's port scaffold: the part's `@Mage::Crossing` statements that name a port the
part does not have yet, and the port definition that types it, are written as that port."""

import re

from mage_core.sysml import AddPort, ModelEdit

from mage_modeling.crossings import port_definition_fault
from mage_modeling.names import RESERVED_WORDS
from mage_modeling.recipe import ScaffoldInput

_NAME = re.compile(r"[A-Za-z_]\w*")


def ports_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """A port usage in the part's definition for each port its crossing statements name that the
    definition does not have: typed by the statement's `definition`, conjugated where the part
    uses the other ("out"), as it is when the other part offers the definition, and unconjugated
    where the other uses the part ("in"). Nothing for a statement whose definition is no port
    definition of the right side (the exact checks say so), whose port is no plain name, or for a
    port two statements type differently (ambiguity means no edit). The type is written as the
    definition's scope resolves it: inside `package Payments`, `Payments::RequestsPort` is
    `RequestsPort`, because the part definition `Payments` shadows the package. The root gets none
    (it has no boundary in the code), and neither does a part whose definition is not declared."""
    part, facts = given.part, given.facts
    if part.is_root:
        return ()
    name = part.path.rsplit("/", 1)[-1]
    definition = f"{name}::{name}"
    taken = {e.qualified_name for e in facts.elements}
    if definition not in taken:
        return ()
    wanted: dict[str, set[tuple[str, bool]]] = {}
    for statement in facts.crossing_answers:
        port, typed = statement.port.strip(), statement.definition.strip()
        direction = statement.direction.strip()
        if (
            statement.owner != definition
            or direction not in ("in", "out")
            or not _NAME.fullmatch(port)
            or port in RESERVED_WORDS
            or not typed
            or f"{definition}::{port}" in taken
            or port_definition_fault(facts, definition, statement) is not None
        ):
            continue
        wanted.setdefault(port, set()).add((typed, direction == "out"))
    return tuple(
        AddPort(part.file, definition, port, _as_written(name, typed), conjugated)
        for port, ways in sorted(wanted.items())
        if len(ways) == 1
        for typed, conjugated in ways
    )


def ports_refusal(given: ScaffoldInput) -> tuple[str, ...]:
    """A sentence for each statement of the part whose port exists already, so that the scaffold
    writes nothing and the crossing stands answered, but whose `definition` could not type a port
    of that crossing: it says something untrue. Where the port does not exist, the exact checks
    say it (`crossing-unanswered`), and nothing is added here."""
    part, facts = given.part, given.facts
    if part.is_root:
        return ()
    name = part.path.rsplit("/", 1)[-1]
    definition = f"{name}::{name}"
    existing = {e.qualified_name for e in facts.elements if e.kind == "port"}
    sentences: list[str] = []
    for statement in facts.crossing_answers:
        port = statement.port.strip()
        if statement.owner != definition or not port or not statement.definition.strip():
            continue
        if f"{definition}::{port}" not in existing:
            continue
        fault = port_definition_fault(facts, definition, statement)
        if fault is not None:
            sentences.append(
                f"The crossing to {statement.other.strip()} ({statement.direction.strip()}) is "
                f"answered by your port {port} and states `definition = "
                f'"{statement.definition.strip()}"`, which cannot be right: {fault}. Name one of '
                "its port definitions, or leave `definition` out."
            )
    return tuple(sentences)


def _as_written(package: str, definition: str) -> str:
    """The definition as it resolves inside the part's own package."""
    return definition.removeprefix(f"{package}::")
