"""Scaffolding written by code: the edits a turn's scaffolds ask the SysML tool for, and the
names they give what they add. No IO."""

from collections.abc import Collection

from mage_core.sysml import ModelFacts

from mage_modeling.names import RESERVED_WORDS


def lower_first(name: str) -> str:
    """The name with its first letter lowered: a usage's name from its definition's."""
    return name[:1].lower() + name[1:]


def free_name(facts: ModelFacts, owner: str, name: str, also: Collection[str] = ()) -> str:
    """`name`, else `name2`, `name3`, …: the first non-reserved name that no direct member of
    `owner` has and that is not in `also`, the names the same batch of edits has given already
    (the facts do not hold them yet)."""
    taken = {e.qualified_name for e in facts.elements}
    candidate, number = name, 1
    while candidate in RESERVED_WORDS or f"{owner}::{candidate}" in taken or candidate in also:
        number += 1
        candidate = f"{name}{number}"
    return candidate
