"""A part's pieces against the relations the code graph has between them (the graph-first design,
sections 6.1 and 6.3 to 6.5).

Two pieces of a part that the graph relates must be tied in the model, or stated as not connected
with a reason; a joining of two pieces the graph does not relate must say why it holds; and a
statement that two pieces are not connected is untrue of two the graph does not relate. Pure
functions over the model's facts and the frozen graph's relations, folded onto the pieces'
files by the run files; nothing here does IO.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from mage_core.runfiles import MAX_EXAMPLES, PairRelations, RelationExample
from mage_core.sysml import Joining, ModelFacts, Separation

from mage_modeling.library import MAGE_FILE
from mage_modeling.patterns import PatternError, matched
from mage_modeling.problems import Problem

_SUFFIX = ".sysml"


@dataclass(frozen=True)
class PartPairs:
    part: str  # the part's definition, "Payments::Payments"
    pieces: tuple[str, ...]  # its pieces' definitions that have code files (`piece_files`' keys),
    # sorted
    relations: tuple[PairRelations, ...]  # between those pieces; one/other are the definitions


@dataclass(frozen=True)
class Separations:
    """A part's pairs of pieces that need a reason why they are separate pieces."""

    part: PartPairs
    needed: tuple[tuple[str, str], ...]  # the pairs (`one`, `other` as in `part.relations`)


def parts_with_pieces(facts: ModelFacts, model_files: frozenset[str]) -> dict[str, tuple[str, ...]]:
    """Every part that has pieces -> its pieces' definitions: the part definitions in files directly
    under the part's folder (`<path>/<Piece>.sysml` -> `<Piece>::<Piece>`), and the other part
    definitions in the part's own file. The root's pieces are its main parts.

    A file whose own definition is not there (`<Name>::<Name>` in `<...>/<Name>.sysml`) is no part
    and no piece: a misnamed file is another check's to report."""
    documents = {e.qualified_name: e.document for e in facts.elements if e.kind == "part def"}
    files = sorted(f for f in model_files - {MAGE_FILE} if f.endswith(_SUFFIX))
    found: dict[str, tuple[str, ...]] = {}
    for file in files:
        definition = _own_definition(file, documents)
        if definition is None:
            continue
        folder = f"{file.removesuffix(_SUFFIX)}/"
        under = (
            _own_definition(f, documents)
            for f in files
            if f.startswith(folder) and "/" not in f.removeprefix(folder)
        )
        pieces = {piece for piece in under if piece is not None}
        if "/" in file:  # the root's own file holds its outside, which is no piece of it
            pieces |= {n for n, d in documents.items() if d == file and n != definition}
        if pieces:
            found[definition] = tuple(sorted(pieces))
    return found


def _own_definition(file: str, documents: dict[str, str]) -> str | None:
    name = file.removesuffix(_SUFFIX).rsplit("/", 1)[-1]
    definition = f"{name}::{name}"
    return definition if documents.get(definition) == file else None


def piece_files(
    facts: ModelFacts, pieces: Sequence[str], code: frozenset[str]
) -> dict[str, frozenset[str]]:
    """Each piece's code files, from its realization patterns; a piece with none is left out."""
    found: dict[str, frozenset[str]] = {}
    for piece in pieces:
        files = frozenset[str]()
        for element in facts.elements:
            if element.qualified_name == piece:
                for pattern in element.realizations:
                    try:
                        files |= matched(pattern, code)
                    except PatternError:  # `pattern-invalid` reports it
                        continue
        if files:
            found[piece] = files
    return found


def _belongs(documents: Mapping[str, str], part: str, piece: str, declaration: str) -> bool:
    """Spec 6.3: a piece's definition and everything inside it, and for a piece with a file of its
    own every declaration of its package. The part's own definition and the rest of its package
    belong to no piece: they lie outside every piece's definition, and the package rule is only
    for a piece outside the part's file (a piece may still be declared inside the part's
    definition, and owns what is inside it)."""
    if declaration == piece or declaration.startswith(f"{piece}::"):
        return True
    package, _, name = piece.partition("::")
    if package != name:
        return False
    in_part_file = piece in documents and documents.get(piece) == documents.get(part)
    return not in_part_file and (declaration == package or declaration.startswith(f"{package}::"))


def _joins(joining: Joining, part: str, a: str, b: str) -> bool:
    return joining.owner == part and a != b and set(joining.ends) == {a, b}


def ties(facts: ModelFacts, part: PartPairs, a: str, b: str) -> tuple[str, ...]:
    """How the model ties pieces a and b, as short texts for a reader
    ("connection Bookshop::Bookshop::invoicing", "dependency …",
    "reference Payments::Payments::invoices -> Billing::InvoicePort"); () when not tied."""

    documents = {e.qualified_name: e.document for e in facts.elements}
    typed = _usages_typed(facts, part.part)

    def across(one: str, other: str, *, usages: bool = False) -> bool:
        def belongs(piece: str, declaration: str) -> bool:
            if usages and piece in typed.get(declaration, ()):
                return True
            return _belongs(documents, part.part, piece, declaration)

        return (belongs(a, one) and belongs(b, other)) or (belongs(b, one) and belongs(a, other))

    found = [
        f"{joining.kind} {joining.qualified_name}"
        for joining in facts.joinings
        if _joins(joining, part.part, a, b)
    ]
    found += [
        f"dependency {tie.qualified_name}"
        for tie in facts.dependencies
        if across(tie.client, tie.supplier, usages=True)
    ]
    found += [
        f"reference {one} -> {other}" for one, other in facts.references if across(one, other)
    ]
    return tuple(dict.fromkeys(found))


def _usages_typed(facts: ModelFacts, part: str) -> dict[str, frozenset[str]]:
    """The usages written directly in the part's definition -> what types them, from the
    references (a usage's type is one). For a dependency's sides only: such a usage stands for the
    piece it is typed by."""
    found: dict[str, frozenset[str]] = {}
    for one, other in facts.references:
        name = one.removeprefix(f"{part}::")
        if name != one and "::" not in name:
            found[one] = found.get(one, frozenset()) | {other}
    return found


def _named(name: str) -> str:
    return name.rsplit("::", 1)[-1]


def _shared(part: PartPairs, piece: str) -> bool:
    """Whether another piece of the part has the same short name."""
    return sum(_named(other) == _named(piece) for other in part.pieces) > 1


def _name_of(part: PartPairs, piece: str) -> str:
    """How a statement names the piece: its short name, or its definition when that is shared."""
    return piece if _shared(part, piece) else _named(piece)


def _stated(facts: ModelFacts, part: PartPairs, a: str, b: str) -> str | None:
    """The reason of a `NotConnected` the part states for the pair, by the pieces' definitions,
    or their short names where no other piece shares them, in either order; None when there is
    none with a reason."""
    return _reason(part, a, b, ((s.owner, s.one, s.other, s.reason) for s in facts.not_connected))


def _reason(
    part: PartPairs, a: str, b: str, statements: Iterable[tuple[str, str, str, str]]
) -> str | None:
    """The reason of the first statement `(owner, one, other, reason)` the part owns that names
    the pair, in either order, with a reason that is not blank; None when there is none."""
    names = ({a, _name_of(part, a)}, {b, _name_of(part, b)})
    for owner, one, other, reason in statements:
        one, other = one.strip(), other.strip()
        if owner != part.part or not reason.strip():
            continue
        if (one in names[0] and other in names[1]) or (one in names[1] and other in names[0]):
            return reason.strip()
    return None


def separation_reason(
    part: PartPairs, a: str, b: str, separations: Iterable[Separation]
) -> str | None:
    """The reason of the first `Separate` the part states for the pieces a and b, by their
    definitions or their unshared short names, in either order, with a reason that is not blank;
    None when there is none. The one rule the check and the evidence share."""
    return _reason(part, a, b, ((s.owner, s.one, s.other, s.reason) for s in separations))


def statement_name(part: PartPairs, piece: str) -> str:
    """How a statement of the part names the piece: its short name, or its definition where
    another piece shares the short name."""
    return _name_of(part, piece)


def _piece_named(part: PartPairs, name: str) -> str | None:
    """The one piece of the part that a statement's `name` names (its definition, or its short
    name where no other piece shares it); None for a name that is no piece's."""
    named = [p for p in part.pieces if name.strip() in {p, _name_of(part, p)}]
    return named[0] if len(named) == 1 else None


def _unneeded(facts: ModelFacts, part: PartPairs) -> list[tuple[str, str]]:
    """The two pieces each `NotConnected` of the part names, for a statement that names two
    different pieces which the graph does not relate; one entry per statement, the two pieces in
    order of their definitions."""
    return _unrelated(part, ((s.owner, s.one, s.other) for s in facts.not_connected))


def _unrelated(
    part: PartPairs, statements: Iterable[tuple[str, str, str]]
) -> list[tuple[str, str]]:
    related = {frozenset((r.one, r.other)) for r in _related(part)}
    found: list[tuple[str, str]] = []
    for owner, one, other in statements:
        if owner != part.part:
            continue
        a, b = _piece_named(part, one), _piece_named(part, other)
        if a is not None and b is not None and a != b and frozenset((a, b)) not in related:
            found.append((min(a, b), max(a, b)))
    return found


def _related(part: PartPairs) -> list[PairRelations]:
    pieces = set(part.pieces)
    return [r for r in part.relations if r.one != r.other and {r.one, r.other} <= pieces]


def _unbacked(facts: ModelFacts, part: PartPairs) -> list[tuple[Joining, str, str]]:
    """The joinings the part owns between two of its pieces that the graph does not relate and
    that state no reason; each with its two ends."""
    pieces = set(part.pieces)
    related = {frozenset((r.one, r.other)) for r in part.relations}
    found: list[tuple[Joining, str, str]] = []
    for joining in facts.joinings:
        a, b = joining.ends
        if (
            joining.owner == part.part
            and a in pieces
            and b in pieces
            and a != b
            and frozenset((a, b)) not in related
            and not (joining.not_in_graph or "").strip()
        ):
            found.append((joining, a, b))
    return found


def counts_text(counts: Sequence[tuple[str, int]]) -> str:
    """Relations by kind, for a reader: "4 relations (3 calls, 1 imports_from)"."""
    total = sum(count for _, count in counts)
    kinds = ", ".join(f"{count} {kind}" for kind, count in counts)
    return f"{total} relation{'' if total == 1 else 's'} ({kinds})"


def example_text(example: RelationExample) -> str:
    """One relation, for a reader: `<file> <symbol> <relation> <file> <symbol>`."""
    e = example
    return f"{e.source_file} {e.source} {e.relation} {e.target_file} {e.target}"


def _examples(relations: PairRelations) -> Iterable[str]:
    return (example_text(e) for e in relations.examples)


def _piece(definition: str) -> str:
    return f"{_named(definition)} ({definition})"


def tie_problems(facts: ModelFacts, pairs: Sequence[PartPairs]) -> list[Problem]:
    found: list[Problem] = []
    for part in pairs:
        for relations in _related(part):
            a, b = relations.one, relations.other
            if ties(facts, part, a, b) or _stated(facts, part, a, b) is not None:
                continue
            example = next(iter(_examples(relations)), None)
            for_example = f", for example {example}" if example else ""
            clash = (
                f", naming a piece by its definition where another piece of {part.part} shares "
                "its name"
                if _shared(part, a) or _shared(part, b)
                else ""
            )
            found.append(
                Problem(
                    "relation-untied",
                    part.part,
                    f"The code graph relates the pieces {_piece(a)} and {_piece(b)} by "
                    f"{counts_text(relations.counts)}{for_example}, and the model does not tie "
                    "them. Tie them with a named connection through ports where something passes "
                    "between "
                    f"them, written in {part.part} between its usages of the two pieces, or with "
                    "a dependency where one only uses the other's code (`dependency <name> from "
                    "<the piece that uses> to <the piece it uses>;`), which names the two "
                    f"pieces' definitions, {a} and {b}, when it is written in the package of "
                    f"{part.part}, and {part.part}'s usages of them when it is written inside "
                    f"the definition of {part.part}; or, when a piece lacks the port the "
                    "connection needs, name that piece in `again` and meanwhile state the pair "
                    "as not connected; or state "
                    f"why they are not connected, in {part.part}{clash}: @Mage::NotConnected "
                    f'{{ one = "{_name_of(part, a)}"; other = "{_name_of(part, b)}"; '
                    'reason = "..."; }',
                    witness_key=("pair", a, b),
                )
            )
        for joining, a, b in _unbacked(facts, part):
            unnamed = _named(joining.qualified_name).startswith("@")
            which = (
                f", the unnamed {joining.kind} in {joining.owner} between its usages of "
                f"{_named(a)} and {_named(b)},"
                if unnamed
                else ""
            )
            name_it = "give it a name and " if unnamed else ""
            found.append(
                Problem(
                    "connection-unbacked",
                    joining.qualified_name,
                    f"The {joining.kind} {joining.qualified_name}{which} joins the pieces "
                    f"{_piece(a)} and {_piece(b)}, which the code graph does not relate. Remove "
                    f"it, or {name_it}say why it holds although the graph shows nothing, inside "
                    'it: @Mage::NotInGraph { reason = "..."; }',
                )
            )
        for a, b in _unneeded(facts, part):
            found.append(
                Problem(
                    "statement-unneeded",
                    part.part,
                    f"The code graph does not relate the pieces {_piece(a)} and {_piece(b)}, so "
                    f"the @Mage::NotConnected statement in {part.part} that names them says "
                    "something untrue. Remove the statement.",
                )
            )
    return found


def _record_cap(caps: dict[str, int] | None, name: str, count: int = 1) -> None:
    if caps is not None and count > 0:
        caps[name] = caps.get(name, 0) + count


def render_pairs(
    facts: ModelFacts | None,
    pairs: Sequence[PartPairs],
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The one text the message section, the tool and the report are made from: every related pair
    with its counts, examples and how the model ties it now, then every joining the graph does not
    back. With facts None: the pairs and their evidence only, and a line that the model cannot be
    read. The same input gives the same text; it holds no line numbers."""
    if facts is None:
        unread = (
            "The model cannot be read now (OpenSysML reports errors in it), so how it ties each "
            "pair is not shown."
        )
        if not pairs:
            return f"{unread}\nIts parts' pieces cannot be listed until it can be read."
        blocks = [render_part(None, part, caps=caps) for part in pairs]
        return f"{unread}\n" + "\n\n".join(blocks)
    if not pairs:
        return "No part here has pieces, so no pair is to be tied."
    return "\n\n".join(render_part(facts, part, caps=caps) for part in pairs)


def render_part(
    facts: ModelFacts | None,
    part: PartPairs,
    *,
    most: int | None = None,
    caps: dict[str, int] | None = None,
) -> str:
    """One part's related pairs with their counts and examples, and the pairs the graph does not
    relate; with facts, how the model ties each pair and the joinings the graph does not back.
    With `most`, only the first `most` related pairs are shown, then a line on the rest; the
    connecting turn's text, which must tie every pair, never passes it."""
    related = _related(part)
    if not related:
        lines = [f"{part.part}: the code graph relates no pair of its pieces."]
    else:
        lines = [f"{part.part}: the code graph relates these pairs of its pieces:"]
    for relations in related[:most]:
        a, b = relations.one, relations.other
        head = f"- {_named(a)} and {_named(b)}: {counts_text(relations.counts)}"
        if facts is not None:
            head += f"; {_how(facts, part, a, b)}"
        lines.append(head)
        lines.extend(f"  - {example}" for example in _examples(relations))
        if len(relations.examples) >= MAX_EXAMPLES and sum(
            count for _, count in relations.counts
        ) > len(relations.examples):
            _record_cap(caps, "MAX_EXAMPLES")
    left = related[most:] if most is not None else []
    if left:
        _record_cap(caps, "MAX_PIECE_PAIRS")
        one = len(left) == 1
        carried = sum(count for relations in left for _, count in relations.counts)
        lines.append(
            f"{len(left)} more {'pair' if one else 'pairs'} of pieces with {carried} "
            f"relation{'' if carried == 1 else 's'} {'is' if one else 'are'} not shown."
        )
    unrelated = len(part.pieces) * (len(part.pieces) - 1) // 2 - len(
        {frozenset((r.one, r.other)) for r in related}
    )
    if unrelated:
        other = "other " if related else ""
        lines.append(
            f"The graph does not relate the {other}{unrelated} pair{'' if unrelated == 1 else 's'} "
            "of these pieces: they need no tie and no statement."
        )
    if facts is not None:
        unbacked = [
            f"- {joining.kind} {joining.qualified_name} joins {_named(a)} and {_named(b)}"
            for joining, a, b in _unbacked(facts, part)
        ]
        if unbacked:
            lines.extend(["Connections the graph does not back:", *unbacked])
        else:
            lines.append("Connections the graph does not back: none.")
    return "\n".join(lines)


def _how(facts: ModelFacts, part: PartPairs, a: str, b: str) -> str:
    found = ties(facts, part, a, b)
    if found:
        return f"tied by {', '.join(found)}"
    reason = _stated(facts, part, a, b)
    return "not tied" if reason is None else f"stated not connected: {reason}"


MOST_PAIRS = 5


def heaviest(part: PartPairs, between: int) -> tuple[tuple[str, str], ...]:
    """The pairs of the part's pieces that need a reason why they are separate pieces: the related
    pairs by their number of relations, most first and then by `(one, other)`, taken one by one
    until the pairs taken carry more than half of `between` (`evidence.Totals.between`), and at
    most `MOST_PAIRS`. None when `between` is 0."""
    if between <= 0:
        return ()
    ranked = sorted(
        ((sum(count for _, count in r.counts), r.one, r.other) for r in _related(part)),
        key=lambda pair: (-pair[0], pair[1], pair[2]),
    )
    taken: list[tuple[str, str]] = []
    carried = 0
    for count, one, other in ranked:
        if len(taken) == MOST_PAIRS or carried * 2 > between:
            break
        taken.append((one, other))
        carried += count
    return tuple(taken)


def separation_problems(facts: ModelFacts, separations: Sequence[Separations]) -> list[Problem]:
    """Each needed pair that the part does not state, with a reason, as `@Mage::Separate` in its
    own definition (`separation-unstated`); and each `Separate` of the part that names two pieces
    the graph does not relate (`statement-unneeded`)."""
    found: list[Problem] = []
    for given in separations:
        part = given.part
        for a, b in given.needed:
            if separation_reason(part, a, b, facts.separations) is None:
                found.append(_unstated(part, a, b))
        for a, b in _unrelated(part, ((s.owner, s.one, s.other) for s in facts.separations)):
            found.append(
                Problem(
                    "statement-unneeded",
                    part.part,
                    f"The code graph does not relate the pieces {_piece(a)} and {_piece(b)}, so "
                    f"the @Mage::Separate statement in {part.part} that names them says "
                    "something untrue. Remove the statement.",
                )
            )
    return found


def _unstated(part: PartPairs, a: str, b: str) -> Problem:
    relations = next((r for r in _related(part) if {r.one, r.other} == {a, b}), None)
    carried = ""
    if relations is not None:
        example = next(iter(_examples(relations)), None)
        carried = f": {counts_text(relations.counts)}" + (
            f", for example {example}" if example else ""
        )
    return Problem(
        "separation-unstated",
        part.part,
        f"The pieces {_piece(a)} and {_piece(b)} of {part.part} are among the pairs that carry "
        f"most of the code graph's relations between its pieces{carried}. Say why they are "
        f"separate pieces, in {part.part}: @Mage::Separate "
        f'{{ one = "{_name_of(part, a)}"; other = "{_name_of(part, b)}"; reason = "..."; }}',
        witness_key=("pair", a, b),
    )


_WAITS = "waits for "


def wait_problems(facts: ModelFacts, part: str, again: frozenset[str]) -> list[Problem]:
    """`wait-unnamed` for each `NotConnected` the part (its definition, as `Payments::Payments`)
    states with a reason that says the pair waits for a piece (it starts `waits for <Piece>`, in
    any case, the piece by its short name or its definition), where `again`, the pieces the
    turn's result names, does not name that piece: such a reason stands only while the piece is
    to be done again."""
    found: list[Problem] = []
    for statement in facts.not_connected:
        reason = statement.reason.strip()
        if statement.owner != part or not reason.lower().startswith(_WAITS):
            continue
        words = reason[len(_WAITS) :].split()
        piece = words[0].rstrip(".,;:!?").rsplit("::", 1)[-1] if words else ""
        if not piece or piece in again:
            continue
        one, other = statement.one.strip(), statement.other.strip()
        found.append(
            Problem(
                "wait-unnamed",
                part,
                f"The pair {one} and {other} is stated as not connected because it waits for "
                f"{piece}, but the result does not name {piece} in `again`: name it there, or "
                f"tie the pair now that {piece} has run.",
            )
        )
    return found
