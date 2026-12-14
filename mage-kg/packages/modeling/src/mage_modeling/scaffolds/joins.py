"""Binds and connections written by code after a connecting turn or a behavior turn (taming the
turns, 3.7).

In the part's definition P (the system's at the root), code writes only what the model decides
alone:
- a `bind` from a piece's port to a port of P, where the two are the only ports of their port
  definition and direction left neither bound nor joined, one on a piece and one on P;
- a named connection between a related pair of pieces, where exactly one port of one piece uses
  (is typed `~D`, and is neither bound nor joined) a port the other offers (typed `D`).

Wherever more than one choice is left, or none, nothing is written and the agent decides: a
piece P uses twice (its ports could be either usage's), a pair a joining already joins or that P
states as not connected, and a port that would be both bound and connected. Pure; the edits are
written by the SysML tool."""

from collections import Counter
from dataclasses import dataclass

from mage_core.sysml import AddBind, AddConnection, ModelEdit, ModelFacts

from mage_modeling.recipe import ScaffoldInput
from mage_modeling.scaffolds import free_name, lower_first
from mage_modeling.ties import PartPairs


@dataclass(frozen=True)
class _Port:
    """A port of a piece, reached through P's usage of it (`usage.port`), or one of P's own
    (`usage` empty)."""

    usage: str
    name: str
    definition: str
    conjugated: bool
    single: bool  # P uses the piece once, so the facts tell this port's ends apart
    joined: bool  # a bind or a joining of P has it as an end

    @property
    def chain(self) -> str:
        return f"{self.usage}.{self.name}" if self.usage else self.name

    @property
    def typing(self) -> tuple[str, bool]:
        return (self.definition, self.conjugated)

    @property
    def open(self) -> bool:
        """Neither bound nor joined, as far as the facts can tell."""
        return self.single and not self.joined


def joins_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """The binds and connections P lacks that the model decides alone; `()` for a turn given no
    pairs (one that does not tie its pieces) and at the nameless root."""
    name = given.part.path.rsplit("/", 1)[-1]
    if given.pairs is None or not name:
        return ()
    part = f"{name}::{name}"
    facts = given.facts
    document = next(
        (e.document for e in facts.elements if e.qualified_name == part and e.kind == "part def"),
        None,
    )
    if document is None:
        return ()
    usages = _usages(facts, part)
    ends = _ends(facts, part)
    pieces = _piece_ports(facts, usages, ends)
    own = _own_ports(facts, part, ends)
    binds = _binds(pieces, own)
    connections = [
        found
        for pairs in given.pairs
        if pairs.part == part
        for found in _connections(facts, pairs, usages, pieces)
    ]
    used = Counter([inner.chain for inner, _ in binds] + [user.chain for user, _ in connections])
    edits: list[ModelEdit] = [
        AddBind(document, part, inner.chain, outer.chain)
        for inner, outer in binds
        if used[inner.chain] == 1
    ]
    named: set[str] = set()  # the names these connections take, which the model does not hold yet
    for user, offer in connections:
        if used[user.chain] != 1:
            continue
        name = free_name(facts, part, lower_first(user.usage) + _upper_first(user.name), named)
        named.add(name)
        edits.append(AddConnection(document, part, name, user.chain, offer.chain))
    return tuple(edits)


def _upper_first(name: str) -> str:
    return name[:1].upper() + name[1:]


def _direct(name: str, owner: str) -> str | None:
    """The name of `name` within `owner` when it is a direct member of it; else None."""
    member = name.removeprefix(f"{owner}::")
    return member if member != name and "::" not in member else None


def _usages(facts: ModelFacts, part: str) -> dict[str, str]:
    """P's part usages, by name, each with the definition that types it."""
    types = dict(facts.references)
    found: dict[str, str] = {}
    for element in facts.elements:
        usage = _direct(element.qualified_name, part)
        if element.kind == "part" and usage is not None and element.qualified_name in types:
            found[usage] = types[element.qualified_name]
    return found


def _ends(facts: ModelFacts, part: str) -> frozenset[str]:
    """The port usages a bind or a joining written in P has as an end, by qualified name: a
    piece's port as its definition declares it, P's own as P does."""
    sides = [port for bind in facts.binds if bind.owner == part for port in bind.ports]
    sides += [port for joining in facts.joinings if joining.owner == part for port in joining.ports]
    return frozenset(port for port in sides if port is not None)


def _piece_ports(facts: ModelFacts, usages: dict[str, str], ends: frozenset[str]) -> list[_Port]:
    uses = Counter(usages.values())
    found: list[_Port] = []
    for usage, piece in sorted(usages.items()):
        for typing in facts.ports:
            port = _direct(typing.port, piece)
            if port is not None:
                found.append(
                    _Port(
                        usage,
                        port,
                        typing.definition,
                        typing.conjugated,
                        single=uses[piece] == 1,
                        joined=typing.port in ends,
                    )
                )
    return found


def _own_ports(facts: ModelFacts, part: str, ends: frozenset[str]) -> list[_Port]:
    return [
        _Port("", port, typing.definition, typing.conjugated, True, typing.port in ends)
        for typing in facts.ports
        if (port := _direct(typing.port, part)) is not None
    ]


def _binds(pieces: list[_Port], own: list[_Port]) -> list[tuple[_Port, _Port]]:
    """For each typing, the one piece's port left open and the one own port left open, where
    there is exactly one of each. A port of a piece P uses twice counts as left open, since the
    facts cannot tell which usage's port an end names."""
    found: list[tuple[_Port, _Port]] = []
    for typing in sorted({port.typing for port in pieces}):
        inner = [p for p in pieces if p.typing == typing and (p.open or not p.single)]
        outer = [p for p in own if p.typing == typing and p.open]
        if len(inner) == 1 and inner[0].single and len(outer) == 1:
            found.append((inner[0], outer[0]))
    return sorted(found, key=lambda bound: bound[0].chain)


def _connections(
    facts: ModelFacts, pairs: PartPairs, usages: dict[str, str], pieces: list[_Port]
) -> list[tuple[_Port, _Port]]:
    """For each related pair that P uses once each, joins by no joining and states as not
    connected nowhere, the one open port of one piece that uses a port the other offers."""
    usage_of: dict[str, list[str]] = {}
    for usage, piece in usages.items():
        usage_of.setdefault(piece, []).append(usage)
    held = set(pairs.pieces)
    found: list[tuple[_Port, _Port]] = []
    for relation in pairs.relations:
        a, b = relation.one, relation.other
        if a == b or not {a, b} <= held:
            continue
        if len(usage_of.get(a, ())) != 1 or len(usage_of.get(b, ())) != 1:
            continue
        if _joined(facts, pairs.part, a, b) or _stated(facts, pairs.part, a, b):
            continue
        ua, ub = usage_of[a][0], usage_of[b][0]
        matches = [
            (user, offer)
            for one, other in ((ua, ub), (ub, ua))
            for user in pieces
            if user.usage == one and user.conjugated and user.open
            for offer in pieces
            if offer.usage == other and not offer.conjugated and offer.definition == user.definition
        ]
        if len(matches) == 1:
            found.append(matches[0])
    return found


def _joined(facts: ModelFacts, part: str, a: str, b: str) -> bool:
    return any(j.owner == part and set(j.ends) == {a, b} for j in facts.joinings)


def _stated(facts: ModelFacts, part: str, a: str, b: str) -> bool:
    """Whether P states the pair as not connected, by the pieces' definitions or short names, in
    either order, with a reason or without one: either way it is the agent's to settle."""

    def names(piece: str) -> set[str]:
        return {piece, piece.rsplit("::", 1)[-1]}

    return any(
        s.owner == part
        and {s.one.strip(), s.other.strip()} & names(a)
        and {s.one.strip(), s.other.strip()} & names(b)
        and s.one.strip() != s.other.strip()
        for s in facts.not_connected
    )
