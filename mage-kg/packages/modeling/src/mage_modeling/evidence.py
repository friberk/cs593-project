"""What the code graph says to a turn, worded (spec section 5): how it relates the repository's
folders, what crosses a part's boundary, and how it relates the part's pieces, with the titles of
those sections and the way they are put together.

Each text is read by an agent and by its grader as evidence: the same input gives the same text,
it holds no line number and no local path, and a relation's example is worded as the ties word
theirs. Nothing here does IO.
"""

import posixpath
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from mage_core.graphs import analyse
from mage_core.runfiles import MAX_EXAMPLES, Crossing, FileNodes, PairRelations, RelationExample
from mage_core.sysml import ModelElement, ModelFacts, Separation, SysmlDocument

from mage_modeling.cases import actor_definitions
from mage_modeling.documents import is_document
from mage_modeling.observations import Observation
from mage_modeling.owed_ways import OWED_KINDS, PartWays, owed
from mage_modeling.specs.context import (
    ActionContext,
    Call,
    PortContext,
    RequirementContext,
    SpecContext,
    StepContext,
    SuccessionContext,
)
from mage_modeling.specs.exits import Exit, SymbolExits
from mage_modeling.specs.names import symbol_token
from mage_modeling.specs.verdicts import Verdict
from mage_modeling.ties import (
    PartPairs,
    counts_text,
    example_text,
    parts_with_pieces,
    piece_files,
    render_part,
    separation_reason,
    statement_name,
)

PIECES_TITLE = "How the code graph relates your pieces:"
NEEDED_TITLE = "The pairs that need a reason why they are separate pieces:"
READ_FIRST = "Read before you accept:"
FOLDERS_TITLE = "How the code graph relates the repository's folders:"
BOUNDARY_TITLE = "What crosses your part's boundary:"
DECLARED_TITLE = "What each part your part uses declares now:"
TESTS_TITLE = "Your part's test files, and what they reach in the code graph:"
OBSERVATIONS_TITLE = (
    "What the test files observe, test by test: the only lines a requirement drawn from a test "
    "may quote:"
)
WAYS_IN_TITLE = "The ways in, and the definitions that may type an actor:"
DOCUMENTS_TITLE = (
    "The repository's documents, the kept files that are documents by their name "
    "(other kept files can still be read in the repository, but are not sources to cite):"
)
SPECIFICATION_TITLE = "What the code and the model say your part's specification must cover:"
CALLEE_VERDICTS_TITLE = "Merged callee specifications used by your part:"
MAX_SPEC_CALLS = 50
MAX_DOCUMENTS = 200
MAX_FOLDER_PAIRS = 30
MAX_PIECE_PAIRS = 30
FOLDER_EXAMPLES = 2
PIECE_PORTS_TITLE = "The ports of your pieces:"
SHAPE_TITLE = "The shape of the code graph over your part's code:"
GRADING_CHECKS_TITLE = "MAGE's exact checks over the checkout, by whose file each problem lies in:"
GENERATED_TITLE = "The modules MAGE generates for this piece of work's Fill files:"
GENERATED_FILES = (
    "Each is written into the working folder beside the Fill files, as the exact checks give it "
    "to SANY and TLC with them. They are generated from the model: no agent can change them "
    "(a write to one is refused, and MAGE writes it again), and the exact checks run SANY and "
    "TLC on them with the Fill files. A Fill extends its module's state, and the run module "
    "makes each guard and effect of a Fill a step of the model."
)
NOTHING_GENERATED = "MAGE generates no module for this piece of work."
NOT_GENERATED = "MAGE generates no module for `{where}`, so it is not specified:"
NO_FILL = (
    "Write no Fill for it: MAGE records it as not specified, with these reasons, as a finding, "
    "and checks nothing of it. The model is fixed in this piece of work, so they are not this "
    "work's to answer."
)
LEFT_OUT = "MAGE's module for `{where}` leaves out, so they are not specified:"
LEFT_OUT_NO_FILL = (
    "MAGE records each as not specified, with its reason, as a finding; no Fill answers for "
    "them, and the module is checked for what it holds. The model is fixed in this piece of work."
)
GRADING_CAN_CHANGE_TITLE = "What the agent can change in this piece of work:"
GRADING_FIXED = (
    "What the run's last published version holds is fixed for this piece of work: the agent may "
    "add beside it, and the exact checks refuse any change to it (`published-changed`)."
)
GRADING_THE_SYSTEM = (
    "This is the system's own piece of work: the system's ports, what binds them and who calls "
    "them are this work's to answer."
)
GRADING_BELOW_THE_SYSTEM = (
    "This piece of work is a part's below the system: the system's ports, what binds them and "
    "who calls them are the system's own work's, never this one's. Hold the agent to its own "
    "part's ports and bindings, and to saying in its summary why a port of its own stays open."
)
GRADING_EVIDENCE_TITLE = (
    "The code graph's evidence for this piece of work, as `evidence` gives it now:"
)
MAX_SHAPE_FILES = 10
MAX_SHAPE_COMMUNITIES = 10
MAX_COMMUNITY_FILES = 8
MAX_CYCLES = 5
TOP = "(the repository's top)"
NO_PART = "code in no part"
UNTIL_THEN = "Until then there is nothing in this section to answer."
NOTHING_TO_ANSWER = "There is nothing in this section to answer."


def titled(sections: Sequence[tuple[str, str]]) -> str:
    """Each `(title, body)` as `title`, a new line and `body`, the sections joined by a blank
    line."""
    return "\n\n".join(f"{title}\n{body}" for title, body in sections)


@dataclass(frozen=True)
class RenderedEvidence:
    """Rendered evidence text paired with the counts of truncation caps that fired."""

    text: str
    caps_hit: Mapping[str, int] = field(default_factory=dict[str, int])


def record_cap(caps: dict[str, int] | None, name: str, count: int = 1) -> None:
    """Record `count` truncation hits for `name` when a `caps` accumulator is provided."""
    if caps is not None and count > 0:
        caps[name] = caps.get(name, 0) + count


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _total(counts: Sequence[tuple[str, int]]) -> int:
    return sum(count for _, count in counts)


# The folders (spec section 5.2).


def _folder(file: str) -> str:
    return file.rsplit("/", 1)[0] if "/" in file else TOP


def folders_of(code_files: Iterable[str]) -> dict[str, frozenset[str]]:
    """Each folder (a file's own directory, exactly; `TOP` for a file at the top) to its files."""
    found: dict[str, list[str]] = {}
    for file in sorted(code_files):
        found.setdefault(_folder(file), []).append(file)
    return {folder: frozenset(files) for folder, files in found.items()}


def singletons(code_files: Iterable[str]) -> dict[str, frozenset[str]]:
    """Each file as a group of its own: folded with these, `relations` counts file pairs."""
    return {file: frozenset({file}) for file in sorted(code_files)}


def _shown_folder(folder: str, folders: Mapping[str, frozenset[str]]) -> str:
    name = "the repository's top" if folder == TOP else f"`{folder}`"
    return f"{name} ({_plural(len(folders.get(folder, ())), 'file')})"


def render_folders(
    folders: Mapping[str, frozenset[str]],
    pairs: Sequence[PairRelations],
    file_pairs: Sequence[PairRelations],
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """`pairs`: the relations folded onto `folders`; `file_pairs`: the same relations folded onto
    each code file alone (`singletons`), so that each is counted once."""
    relations = sum(_total(pair.counts) for pair in file_pairs)
    if not relations:
        return "The code graph has no relation between two code files."
    across = sum(
        _total(pair.counts) for pair in file_pairs if _folder(pair.one) != _folder(pair.other)
    )
    of_them = f"{across} of them" if across else "none of them"
    lines = [
        f"The code graph has {_plural(relations, 'relation')} between two code files, {of_them} "
        "between files of two different folders."
    ]
    if not pairs:
        return lines[0]
    heaviest = sorted(pairs, key=lambda pair: (-_total(pair.counts), pair.one, pair.other))
    lines.append("The pairs of folders, the most related first:")
    for pair in heaviest[:MAX_FOLDER_PAIRS]:
        lines.append(
            f"- {_shown_folder(pair.one, folders)} and {_shown_folder(pair.other, folders)}: "
            f"{counts_text(pair.counts)}"
        )
        lines.extend(f"  - {example_text(e)}" for e in pair.examples[:FOLDER_EXAMPLES])
        if len(pair.examples) > FOLDER_EXAMPLES:
            record_cap(caps, "FOLDER_EXAMPLES")
    left = heaviest[MAX_FOLDER_PAIRS:]
    if left:
        record_cap(caps, "MAX_FOLDER_PAIRS")
        carried = sum(_total(pair.counts) for pair in left)
        lines.append(
            f"{len(left)} more {'pair' if len(left) == 1 else 'pairs'} of folders with "
            f"{_plural(carried, 'relation')} {'is' if len(left) == 1 else 'are'} not shown."
        )
    return "\n".join(lines)


# The pieces, before the ties (spec section 5.4).


@dataclass(frozen=True)
class Totals:
    relations: int  # between two different code files of the part, each once
    inside: int  # some piece holds both files
    between: int  # not inside, and each file is held by some piece
    loose: int  # otherwise: an end in a file no piece holds
    shared_files: int  # code files that more than one piece holds


def totals(
    file_pairs: Sequence[PairRelations],
    pieces: Mapping[str, frozenset[str]],
    files: frozenset[str],
) -> Totals:
    """`files`: the part's code files; `file_pairs`: `relations(frozen, singletons(files))`, the
    relations between them each counted once; `pieces`: each piece's code files. Each relation
    goes in the first class that fits. A pair whose ends are not two of `files` (relations folded
    onto anything else) is refused with `ValueError`, since it would give wrong totals."""
    holders: dict[str, frozenset[str]] = {}
    for piece, held in pieces.items():
        for file in held:
            holders[file] = holders.get(file, frozenset()) | {piece}
    inside = between = loose = 0
    for pair in file_pairs:
        for end in (pair.one, pair.other):
            if end not in files:
                raise ValueError(
                    f"totals counts relations folded onto the part's code files alone, and "
                    f"{end!r} is none of them."
                )
        count = _total(pair.counts)
        one, other = holders.get(pair.one, frozenset()), holders.get(pair.other, frozenset())
        if one & other:
            inside += count
        elif one and other:
            between += count
        else:
            loose += count
    shared = sum(len(held) > 1 for held in holders.values())
    return Totals(inside + between + loose, inside, between, loose, shared)


def _totals_line(found: Totals) -> str:
    if not found.relations:
        return "The code graph has no relation between your part's code files."
    return (
        f"The code graph has {_plural(found.relations, 'relation')} between your part's code "
        f"files, each counted once: {found.inside} inside a piece, {found.between} between "
        f"pieces, and {found.loose} with an end in a file no piece holds."
    )


def _shared_line(found: Totals) -> str:
    one = found.shared_files == 1
    return (
        f"{_plural(found.shared_files, 'code file')} {'belongs' if one else 'belong'} to more "
        "than one piece: a relation of such a file is listed under each pair of pieces it "
        "joins, so the pairs' numbers can add up to more than the "
        f"{_plural(found.between, 'relation')} between pieces."
    )


def _heaviest_first(part: PartPairs) -> PartPairs:
    """The part with its pairs by the number of their relations, most first, then by name; the
    tied text (the connecting turn's) keeps the order of the names."""
    ordered = sorted(part.relations, key=lambda r: (-_total(r.counts), r.one, r.other))
    return replace(part, relations=tuple(ordered))


def _listed(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def render_pieces(
    declared: Sequence[str],
    part: PartPairs | None,
    found: Totals | None,
    *,
    outside: Sequence[str] = (),
    needed: Sequence[tuple[str, str]] | None = None,
    separations: Sequence[Separation] = (),
    caps: dict[str, int] | None = None,
) -> str:
    """`declared`: every piece the model declares for the part (`parts_with_pieces`), with or
    without code files; `part.pieces` holds only those the graph covers. `outside`: the pieces
    whose patterns also match code files outside the part, which the pairs and the totals leave
    out; such a piece is never said to match nothing. `needed`: the pairs that need a reason why
    they are separate pieces (`ties.heaviest`), each with the `separations` the model states for
    it and the files to read first; None leaves the section out."""
    if not declared:
        return (
            "Your part has no pieces now, so there is no pair of pieces to compare. If you cut it "
            "into pieces, call `evidence` again to see how the code graph relates them."
        )
    lines: list[str] = []
    if len(declared) > 1 and part is not None:
        lines.append(render_part(None, _heaviest_first(part), most=MAX_PIECE_PAIRS, caps=caps))
    if found is not None:
        lines.append(_totals_line(found))
    if len(declared) == 1:
        lines.append("Your part has one piece, so there is no pair of pieces to compare.")
    else:
        if found is not None and found.shared_files:
            lines.append(_shared_line(found))
        lines.append(
            "This is no score: one piece would hold every relation. What matters is that you can "
            "say why the two pieces of a heavily related pair are separate pieces."
        )
        lines.append(
            "Each related pair is one that your part will have to tie, or state as not "
            "connected, once its pieces are modelled."
        )
    covered = set(part.pieces) if part is not None else set[str]()
    silent = [f"`{piece}`" for piece in sorted(set(declared) - covered - set(outside))]
    if silent:
        one = len(silent) == 1
        lines.append(
            f"The code graph says nothing about the {'piece' if one else 'pieces'} "
            f"{_listed(silent)}: {'its' if one else 'their'} patterns match no code file that "
            "has graph nodes."
        )
    reaching = [f"`{piece}`" for piece in sorted(outside)]
    if reaching:
        lines.append(
            f"The patterns of the {'piece' if len(reaching) == 1 else 'pieces'} "
            f"{_listed(reaching)} match code files outside your part: those files are left out "
            "here."
        )
    if needed is not None and len(declared) > 1:
        lines.append(_needed_text(part, needed, separations))
    return "\n".join(lines)


MAX_NEEDED_EXAMPLES = 2


def _read_first(examples: Iterable[RelationExample]) -> str:
    """The line that sends a reader to both files of each example, each file once."""
    files = dict.fromkeys(file for e in examples for file in (e.source_file, e.target_file))
    return f"  - {READ_FIRST} " + ", ".join(f"`{file}`" for file in files)


def _needed_text(
    part: PartPairs | None, needed: Sequence[tuple[str, str]], separations: Sequence[Separation]
) -> str:
    if not needed or part is None:
        return f"{NEEDED_TITLE} none."
    lines = [NEEDED_TITLE]
    for a, b in needed:
        reason = separation_reason(part, a, b, separations)
        stated = "not stated" if reason is None else f"stated: {reason}"
        lines.append(f"- {statement_name(part, a)} and {statement_name(part, b)}: {stated}")
        examples = next((r.examples for r in part.relations if {r.one, r.other} == {a, b}), ())[
            :MAX_NEEDED_EXAMPLES
        ]
        if examples:
            lines.append(_read_first(examples))
    return "\n".join(lines)


# The boundary (spec section 5.3).


def boundary_groups(
    facts: ModelFacts, model_files: frozenset[str], part: str, code: frozenset[str]
) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    """The part's own code files, and the code outside it grouped by the part an agent of
    `part` would name (spec 5.3): the other pieces of its parent, then, for files outside the
    parent, the other pieces of the parent's parent, and so on up; the rest under `NO_PART`.
    Groups are named by definition (`Billing::Billing`); an empty group is left out.

    A group keeps every file it shares with `part` itself: `fold_crossings` needs that
    membership to leave out a relation that reaches the group only through a shared file."""
    pieces_of = parts_with_pieces(facts, model_files)
    parent_of = {piece: parent for parent, pieces in pieces_of.items() for piece in pieces}

    def files_of(definition: str) -> frozenset[str]:
        return piece_files(facts, [definition], code).get(definition, frozenset())

    own = files_of(part)
    outside: dict[str, frozenset[str]] = {}
    below = part
    while (parent := parent_of.get(below)) is not None:
        named_below = files_of(below) - own  # named by the pieces one level down, never here
        for other in pieces_of[parent]:
            if other != below and (group := files_of(other) - named_below):
                outside[other] = group
        below = parent
    rest = code - own - frozenset().union(*outside.values())
    if rest:
        outside[NO_PART] = rest
    return own, outside


def _crossing_order(crossing: Crossing) -> tuple[bool, str, bool]:
    return crossing.other == NO_PART, crossing.other, not crossing.outward


def in_boundary_order(crossings: Iterable[Crossing]) -> list[Crossing]:
    """The crossings as the boundary lists them: the other parts by name before code in no part,
    each part's "out" crossing before its "in" one."""
    return sorted(crossings, key=_crossing_order)


def crossing_head(crossing: Crossing) -> str:
    """The line that opens a crossing: who uses whom, and its relations by kind."""
    other = crossing.other
    if crossing.outward:
        named = NO_PART if other == NO_PART else f"`{other}`"
        head = f"Your part uses {named}"
    else:
        named = NO_PART.capitalize() if other == NO_PART else f"`{other}`"
        head = f"{named} uses your part"
    return f"- {head}: {counts_text(crossing.counts)}"


def crossing_examples(crossing: Crossing) -> list[str]:
    """A crossing's examples, one line each, under its head."""
    return [f"  - {example_text(e)}" for e in crossing.examples]


def render_boundary(crossings: Sequence[Crossing], *, caps: dict[str, int] | None = None) -> str:
    if not crossings:
        return "The code graph has no relation between your part's code and the rest of the code."
    lines: list[str] = []
    for crossing in in_boundary_order(crossings):
        lines.append(crossing_head(crossing))
        lines.extend(crossing_examples(crossing))
        if len(crossing.examples) >= MAX_EXAMPLES and _total(crossing.counts) > len(
            crossing.examples
        ):
            record_cap(caps, "MAX_EXAMPLES")
    return "\n".join(lines)


def _used(crossings: Sequence[Crossing]) -> list[Crossing]:
    """The outward crossings to a part (code in no part has no declarations), in the order of the
    boundary."""
    return [
        crossing
        for crossing in in_boundary_order(crossings)
        if crossing.outward and crossing.other != NO_PART
    ]


def port_types(facts: ModelFacts) -> dict[str, str]:
    """Each port usage to the definition that types it, written `~P` when the port is
    conjugated: its typing where the model's facts have one, else the first of its references
    (with no `~`, which the references do not carry)."""
    types = {referring: referred for referring, referred in reversed(facts.references)}
    types |= {
        typing.port: f"~{typing.definition}" if typing.conjugated else typing.definition
        for typing in facts.ports
    }
    return types


def _ports_of(facts: ModelFacts, part: str) -> list[str]:
    """The ports that are direct members of `part`'s definition, by name, each with the port
    definition that types it where the model says one (`port_types`)."""
    typed = port_types(facts)
    prefix = f"{part}::"
    names = sorted(
        element.qualified_name
        for element in facts.elements
        if element.kind == "port"
        and element.qualified_name.startswith(prefix)
        and "::" not in element.qualified_name.removeprefix(prefix)
    )
    return [
        f"`{name.removeprefix(prefix)}`" + (f" (`{typed[name]}`)" if name in typed else "")
        for name in names
    ]


def render_declared(crossings: Sequence[Crossing], facts: ModelFacts) -> str:
    """What each part the boundary says the part uses declares now: its ports with their port
    definitions, or that it has none yet and a port of the part's that uses it waits. A part that
    only uses the part, and code in no part, are left out; with none listed, `""`."""
    lines: list[str] = []
    for crossing in _used(crossings):
        ports = _ports_of(facts, crossing.other)
        if ports:
            lines.append(f"- `{crossing.other}`: its ports {', '.join(ports)}")
        else:
            lines.append(
                f"- `{crossing.other}`: no port yet. A port of yours that uses it waits: give it a "
                "port definition of your own for now; a reference to one of its declarations is "
                "left out."
            )
    return f"{DECLARED_TITLE}\n" + "\n".join(lines) if lines else ""


# The shape of the code graph over a part's code (the evidence of the kind "shape").


def _count(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _files_line(files: Sequence[str], limit: int, *, caps: dict[str, int] | None = None) -> str:
    shown = ", ".join(f"`{file}`" for file in files[:limit])
    if len(files) > limit:
        record_cap(caps, "MAX_COMMUNITY_FILES")
        return f"{shown} and {len(files) - limit} more"
    return shown


def _related_lines(
    files: frozenset[str],
    file_pairs: Sequence[PairRelations],
    *,
    caps: dict[str, int] | None = None,
) -> list[str]:
    title = "The most related files, by their relations to other files of it:"
    related: dict[str, int] = {}
    for pair in file_pairs:
        for end in (pair.one, pair.other):
            if end in files:
                related[end] = related.get(end, 0) + _total(pair.counts)
    if not related:
        return [f"{title} none."]
    ordered = sorted(related, key=lambda file: (-related[file], file))
    lines = [title]
    lines.extend(
        f"- `{file}`: {_plural(related[file], 'relation')}" for file in ordered[:MAX_SHAPE_FILES]
    )
    left = len(ordered) - MAX_SHAPE_FILES
    if left > 0:
        record_cap(caps, "MAX_SHAPE_FILES")
        lines.append(
            f"{_plural(left, 'more file')} with relations {'is' if left == 1 else 'are'} not shown."
        )
    return lines


def _community_lines(
    files: frozenset[str],
    nodes: Sequence[FileNodes],
    *,
    caps: dict[str, int] | None = None,
) -> list[str]:
    title = "graphify's communities over these files:"
    holding: dict[int, set[str]] = {}
    for held in nodes:
        for community in held.communities:
            holding.setdefault(community, set()).add(held.file)
    shown = {
        community: (sorted(held & files), len(held - files))
        for community, held in holding.items()
        if len(held & files) >= 2
    }
    if not shown:
        return [f"{title} none holds two files of your part."]
    ordered = sorted(shown, key=lambda community: (-len(shown[community][0]), community))
    lines = [title]
    for community in ordered[:MAX_SHAPE_COMMUNITIES]:
        inside, beyond = shown[community]
        head = f"{_plural(len(inside), 'file')} of your part"
        if beyond:
            head += f" and {_plural(beyond, 'file')} beyond your part"
        files_text = _files_line(inside, MAX_COMMUNITY_FILES, caps=caps)
        lines.append(f"- community {community}: {head}: {files_text}")
    left = len(ordered) - MAX_SHAPE_COMMUNITIES
    if left > 0:
        record_cap(caps, "MAX_SHAPE_COMMUNITIES")
        lines.append(
            f"{_count(left, 'more community', 'more communities')} "
            f"{'is' if left == 1 else 'are'} not shown."
        )
    return lines


def _cycle_lines(
    files: frozenset[str],
    uses: Iterable[tuple[str, str]],
    *,
    caps: dict[str, int] | None = None,
) -> list[str]:
    title = "Files that use each other round in a cycle:"
    edges = [(user, used) for user, used in uses if user in files and used in files]
    cycles = analyse(files, edges, dict.fromkeys(files, "-")).sccs
    if not cycles:
        return [f"{title} none."]
    lines = [title]
    lines.extend(
        f"- {_files_line(cycle, MAX_COMMUNITY_FILES, caps=caps)}" for cycle in cycles[:MAX_CYCLES]
    )
    left = len(cycles) - MAX_CYCLES
    if left > 0:
        record_cap(caps, "MAX_CYCLES")
        lines.append(f"{_plural(left, 'more cycle')} {'is' if left == 1 else 'are'} not shown.")
    return lines


def render_shape(
    files: Iterable[str],
    nodes: Sequence[FileNodes],
    file_pairs: Sequence[PairRelations],
    uses: Iterable[tuple[str, str]],
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The shape of the code graph over `files`, the part's code files (test files left out): how
    many files and symbols; the files with the most relations to others of them
    (`file_pairs`: the relations folded onto each file alone); the graphify communities that hold
    two of them, with the files of each beyond the part (`nodes`: the nodes of every code file, the
    caller leaves the test files out); and the groups of them that use each other round
    (`uses`: `(a, b)` when file `a` uses file `b`). It guides: it never limits what an agent may
    read."""
    part = frozenset(files)
    counted: dict[str, int] = {}
    for held in nodes:
        if held.file in part:
            for kind, count in held.kinds:
                counted[kind] = counted.get(kind, 0) + count
    classes, functions = counted.get("class", 0), counted.get("function", 0)
    other = sum(counted.values()) - classes - functions
    counts = (
        f"Your part's code (the repository's, at the system): {_plural(len(part), 'file')}, with "
        f"{_count(classes, 'class', 'classes')}, {_count(functions, 'function', 'functions')} and "
        f"{_count(other, 'other symbol', 'other symbols')}."
    )
    return "\n".join(
        (
            counts,
            *_related_lines(part, file_pairs, caps=caps),
            *_community_lines(part, nodes, caps=caps),
            *_cycle_lines(part, uses, caps=caps),
        )
    )


# When the model cannot be read (spec section 5.1).


_WAITING = {
    "shape": "The shape of your part's code",
    "boundary": "The parts beside yours",
    "pieces": "Your pieces",
    "tests": "Your test files",
    "ways in": "The ways in",
    "specification": "What your part's specification must cover",
    "exits": "The ways into your part's code and their exits",
    "owed exits": "The ways into your part's code that its behavior owes",
}
"""What each kind that needs the model's facts lists, as the first words of its line while it
cannot."""


def unreadable(
    kind: Literal[
        "shape", "boundary", "pieces", "tests", "ways in", "specification", "exits", "owed exits"
    ],
) -> str:
    """The one line a kind shows when the model cannot be read (spec 5.1). The folders and the
    documents need only the index, so they are shown whatever the model, and have no such
    line."""
    if kind not in _WAITING:
        raise ValueError(f"{kind!r} has no line for an unreadable model: it needs only the index.")
    return (
        f"{_WAITING[kind]} cannot be listed until the model can be read (OpenSysML reports "
        f"errors in it). {UNTIL_THEN}"
    )


# While the model is half written (spec section 5.1: the tool never raises into a turn).


def undeclared(
    kind: Literal["boundary", "pieces", "tests", "specification"], definition: str, file: str
) -> str:
    """The one line a kind shows while the part's file does not declare its definition."""
    what = _WAITING[kind]
    return (
        f"{what} cannot be listed until `{file}` declares your part's definition, `{definition}`. "
        f"{UNTIL_THEN}"
    )


def no_top() -> str:
    """The pieces' line at the root while the model has no file at its top."""
    return (
        "The model has no system file at its top yet, so its main parts cannot be listed: call "
        f"`evidence` again after you have written the system's file. {UNTIL_THEN}"
    )


def no_code(kind: Literal["boundary", "folders", "shape", "exits", "owed exits"]) -> str:
    """The one line a kind shows for a part whose patterns match no code file of the graph."""
    return (
        "Your part's patterns match no code file that has graph nodes, so the code graph says "
        f"nothing about its {kind}. {NOTHING_TO_ANSWER}"
    )


def folders_unreadable() -> str:
    """The folders' line below the root while the model cannot be read: a part's code files
    come from its patterns, so they need the model (at the root they are all the code)."""
    return (
        "Your part's code files cannot be told until the model can be read (OpenSysML reports "
        f"errors in it), so their folders cannot be shown. {UNTIL_THEN}"
    )


def many_tops(files: Sequence[str]) -> str:
    """The pieces' line at the root while the model has more than one file at its top."""
    shown = [f"`{file}`" for file in sorted(files)]
    return (
        f"The model has {len(shown)} files at its top, {_listed(shown)}, so its main parts "
        "cannot be listed yet: a model has one file at its top, the system's own, and every "
        f"other file of the model lies in its folder. {UNTIL_THEN}"
    )


# The tests, the ways in and the documents (requirements and views design, 4.2 to 4.4).


@dataclass(frozen=True)
class FileReach:
    """What crosses from one test file into groups of code files (`RunFiles.crossings` with the
    test file inside): a part's, or, at the root, the code in no part (`NO_PART`)."""

    file: str
    crossings: tuple[Crossing, ...]


def _reach_order(part: str | None) -> Callable[[Crossing], tuple[bool, str, bool]]:
    def order(crossing: Crossing) -> tuple[bool, str, bool]:
        return crossing.other != part, crossing.other, not crossing.outward

    return order


def _reach_lines(
    part: str | None, reach: FileReach, *, caps: dict[str, int] | None = None
) -> list[str]:
    if not reach.crossings:
        return [f"`{reach.file}`: the code graph relates it to no code file, test files aside."]
    lines = [f"`{reach.file}`:"]
    for crossing in sorted(reach.crossings, key=_reach_order(part)):
        other = crossing.other
        named = "your part" if other == part else NO_PART if other == NO_PART else f"`{other}`"
        also = " also" if part is not None and other != part else ""
        head = f"It{also} uses {named}" if crossing.outward else f"{_capital(named)}{also} uses it"
        lines.append(f"- {head}: {counts_text(crossing.counts)}")
        lines.extend(f"  - {example_text(e)}" for e in crossing.examples)
        if len(crossing.examples) >= MAX_EXAMPLES and _total(crossing.counts) > len(
            crossing.examples
        ):
            record_cap(caps, "MAX_EXAMPLES")
    return lines


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def render_tests(
    part: str | None,
    reaches: Sequence[FileReach],
    observed: Mapping[str, Sequence[Observation]] | None = None,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The test files of `part` (a part's definition; None: the root, whose test files reach no
    part), each with what crosses from it into the part and into the other parts (at the root:
    into the code in no part), in the words of the boundary; and what each file `observed` holds
    observes, test by test: the only lines a claim of it may rest on (`mtk-dq6.51`). A file
    `observed` does not hold (MAGE could not read it) is shown with its reach alone."""
    if not reaches:
        if part is None:
            return (
                "The root has no test file of its own: a test file is the root's only when it "
                "reaches the code of no part."
            )
        return (
            "Your part has no test file of its own: a test file is the part's whose code the code "
            "graph relates it to most."
        )
    ordered = sorted(reaches, key=lambda reach: reach.file)
    lines: list[str] = []
    for reach in ordered:
        lines += _reach_lines(part, reach, caps=caps)
        if observed is not None and reach.file in observed:
            lines += _observed_lines(reach.file, observed[reach.file])
    return "\n".join(lines)


def _observed_lines(path: str, observed: Sequence[Observation]) -> list[str]:
    if not observed:
        return [
            f"`{path}` observes nothing MAGE reads (no assertion, mock verification or expected "
            "exception): a case of it rests on nothing, so state that it verifies nothing."
        ]
    return [
        f"What `{path}` observes, the only lines a claim of it may rest on:",
        *_by_test(observed),
    ]


def _by_test(observed: Sequence[Observation]) -> list[str]:
    tests: dict[str | None, list[Observation]] = {}
    for observation in sorted(observed, key=lambda o: o.line):
        tests.setdefault(observation.test, []).append(observation)
    lines: list[str] = []
    for test, found in tests.items():
        lines.append("- outside every test:" if test is None else f"- `{test}`:")
        lines += [f"  - line {o.line} ({o.kind}): `{o.text}`" for o in found]
    return lines


MAX_OBSERVATIONS = 400
"""The most observations `render_observations` lists; past it the rest are counted."""


def render_observations(
    observed: Sequence[Observation], *, caps: dict[str, int] | None = None
) -> str:
    """What every test file observes, file by file and test by test: the lines a requirement
    drawn from a test may quote (`mtk-dq6.51`), at most `MAX_OBSERVATIONS`."""
    if not observed:
        return (
            "No test file observes anything MAGE reads (no assertion, mock verification or "
            "expected exception), so no requirement can be drawn from a test."
        )
    ordered = sorted(observed, key=lambda o: (o.path, o.line))
    shown = ordered[:MAX_OBSERVATIONS]
    lines: list[str] = []
    for path in sorted({o.path for o in shown}):
        lines.append(f"`{path}`:")
        lines += _by_test([o for o in shown if o.path == path])
    if len(ordered) > len(shown):
        record_cap(caps, "MAX_OBSERVATIONS")
        lines.append(f"({len(ordered) - len(shown)} more observations are not listed.)")
    return "\n".join(lines)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _entry(element: ModelElement) -> str:
    doc = f": {_one_line(element.doc)}" if element.doc else ""
    return f"`{element.qualified_name}`{doc}"


def _declaring(facts: ModelFacts, document: str) -> str:
    """The part whose file `document` is, as a ways-in heading: its own definition, or the file
    while it does not declare one."""
    name = document.removesuffix(".sysml").rsplit("/", 1)[-1]
    own = f"{name}::{name}"
    if any(
        e.qualified_name == own and e.kind == "part def" and e.document == document
        for e in facts.elements
    ):
        return f"`{own}`"
    return f"in `{document}`, whose own definition is not declared"


def render_ways_in(facts: ModelFacts, system: str | None) -> str:
    """Every action definition of the model under the part whose file declares it, and the
    definitions of the system's own file that may type an actor (`actor_definitions`): its part
    definitions other than the system's own and any context definition. `system` is the system's
    name; None while it cannot be told."""
    ways = sorted(
        (e for e in facts.elements if e.kind == "action def"), key=lambda e: e.qualified_name
    )
    lines: list[str] = []
    if not ways:
        lines.append("The model has no action definition, so it has no way in to list.")
    else:
        under: dict[str, list[ModelElement]] = {}
        for way in ways:
            under.setdefault(way.document, []).append(way)
        lines.append("The model's ways in, under the part whose file declares each:")
        for document in sorted(under):
            lines.append(f"- {_declaring(facts, document)}:")
            lines.extend(f"  - {_entry(way)}" for way in under[document])
    if system is None:
        lines.append(
            "The system's own file cannot be told yet (the model has no single file at its top), "
            "so the definitions that may type an actor cannot be listed."
        )
        return "\n".join(lines)
    own_file = f"{system}.sysml"
    actors = actor_definitions(facts, system)
    if not actors:
        lines.append(
            f"`{own_file}`, the system's own file, declares no definition beside the system's "
            "that may type an actor."
        )
    else:
        lines.append(
            f"The definitions that may type an actor, declared in `{own_file}`, the system's own "
            "file:"
        )
        lines.extend(f"- {_entry(actor)}" for actor in actors)
    return "\n".join(lines)


def listed_documents(files: Iterable[str]) -> list[str]:
    """The documents `render_documents` lists of `files`: those that are documents by their name
    (`is_document`), sorted, at most `MAX_DOCUMENTS` of them."""
    return sorted(file for file in files if is_document(file))[:MAX_DOCUMENTS]


def render_documents(files: Iterable[str], *, caps: dict[str, int] | None = None) -> str:
    """The kept non-code files that are documents by their name (`is_document`), by path, at most
    `MAX_DOCUMENTS` of them."""
    shown = sorted(file for file in files if is_document(file))
    if not shown:
        return "The repository has no kept file that is a document by its name."
    lines = [f"- `{file}`" for file in listed_documents(shown)]
    left = len(shown) - MAX_DOCUMENTS
    if left > 0:
        record_cap(caps, "MAX_DOCUMENTS")
        lines.append(f"{_plural(left, 'more file')} {'is' if left == 1 else 'are'} not shown.")
    return "\n".join(lines)


# The ports of the pieces.


def render_piece_ports(facts: ModelFacts, pieces: Sequence[str]) -> str:
    """The pieces' own port usages (`<piece>::<name>`, one segment under the piece), each with the
    definition that types it where it is one of the model's own declarations, or "no port".
    The definition is read from the port's typing (`~` before it when the port is conjugated),
    or, for a port with no typing, from its reference."""
    types = port_types(facts)
    ports = sorted(e.qualified_name for e in facts.elements if e.kind == "port")
    lines = [PIECE_PORTS_TITLE]
    for piece in sorted(pieces):
        own = [
            port
            for port in ports
            if port.startswith(f"{piece}::") and "::" not in port.removeprefix(f"{piece}::")
        ]
        shown = [
            f"`{name} : {types[port]}`" if port in types else f"`{name}`"
            for port in own
            for name in (port.removeprefix(f"{piece}::"),)
        ]
        lines.append(f"- `{piece}`: {', '.join(shown) if shown else 'no port'}")
    return "\n".join(lines)


# The specification (group 4, g4.16): what a specification turn starts from.


def _call_text(call: Call) -> str:
    verb = "calls indirectly" if call.relation == "indirect_call" else "calls"
    return (
        f"`{symbol_token(call.source.label)}` ({call.source.file}) {verb} "
        f"`{symbol_token(call.target.label)}` ({call.target.file})"
    )


def _call_lines(
    calls: Sequence[Call],
    *,
    limit: int | None = None,
    caps: dict[str, int] | None = None,
) -> list[str]:
    shown = calls if limit is None else calls[:limit]
    lines = [f"- {_call_text(call)}" for call in shown]
    if limit is not None and len(calls) > limit:
        record_cap(caps, "MAX_SPEC_CALLS")
        lines.append(f"- {len(calls) - limit} more not shown.")
    return lines or ["- none"]


def _guard_text(guard_text: str, reads: tuple[str, str] | None, free: str | None) -> str:
    """How MAGE's generated actions take the guard: `free` is what of it they leave a free
    choice (None: they read it whole)."""
    if free is not None and free in ("", guard_text):
        how = "a free choice"
    elif free is not None:
        how = f"a free choice in part: `{free}`"
    elif reads is None:
        how = "read from the action's own attributes and accepted payloads"
    elif reads[0]:
        how = "read from the accepted payload"
    else:
        how = "read from the action's own attribute"
    return f" if `{guard_text}` ({how})"


def _succession_text(succession: SuccessionContext) -> str:
    guard = succession.guard
    when = "" if guard is None else _guard_text(guard.text, guard.reads, succession.free)
    return f"{succession.source}, then {succession.target}{when}"


def _step_text(step: StepContext) -> str:
    at = "" if step.port is None else f" at `{step.port}`"
    if step.generated is None:
        return f"step `{step.name}`: {step.kind}"
    if step.kind == "accept":
        payload = "" if step.payload is None else f" `{step.payload}`"
        called = "" if step.payload_name is None else f" as `{step.payload_name}`"
        return f"`{step.generated}`: accepts{payload}{called}{at}"
    sent = "" if step.sends is None else f" `{step.sends}`"
    return f"`{step.generated}`: sends{sent}{at}"


def _action_lines(action: ActionContext) -> list[str]:
    performed = ", ".join(f"`{name}`" for name in action.performed_as)
    lines = [f"- `{action.definition}`, performed as {performed}:"]
    lines.extend(f"  - {_step_text(step)}" for step in action.steps)
    if action.successions:
        order = "; ".join(_succession_text(s) for s in action.successions)
        lines.append(f"  - order: {order}")
    for attribute in action.attributes:
        shown = attribute.name if attribute.type is None else f"{attribute.name} : {attribute.type}"
        lines.append(f"  - attribute `{shown}`")
    return lines


def _port_lines(port: PortContext) -> list[str]:
    definition = f"~{port.definition}" if port.conjugated else port.definition
    lines = [f"- `{port.name} : {definition}`"]
    for element in port.elements:
        shown = element.name if element.type is None else f"{element.name} : {element.type}"
        lines.append(f"  - {element.direction} {element.kind} `{shown}`")
    return lines


def _requirement_line(requirement: RequirementContext) -> str:
    if requirement.usages:
        shown = ", ".join(f"`{usage}`" for usage in requirement.usages)
        head = f"{shown} (definition `{requirement.name}`)"
    else:
        head = f"`{requirement.name}` (no requirement usage in the model)"
    if not requirement.sources:
        return f"- {head} (no source is quoted)"
    quoted = "; ".join(
        f'({source.path}): "{_one_line(source.quote)}"' for source in requirement.sources
    )
    return f"- {head} {quoted}"


def _verdict_lines(verdicts: Sequence[Verdict]) -> list[str]:
    if not verdicts:
        return ["- none yet: nothing of the part has been checked"]
    by_property: dict[str, list[Verdict]] = {}
    for verdict in verdicts:
        by_property.setdefault(verdict.property, []).append(verdict)
    lines: list[str] = []
    for name, found in by_property.items():
        unsaid = [v for v in found if v.result != "holds"]
        if not unsaid:
            lines.append(f"- {name}: holds")
        for verdict in unsaid:
            if verdict.result == "violated":
                trace = ", ".join(step.action for step in verdict.trace)
                tail = f": {trace}" if trace else ""
                lines.append(f"- {name}: violated ({verdict.scenario}){tail}")
            else:
                lines.append(f"- {name}: unchecked ({verdict.scenario})")
    return lines


VerdictStatus = Literal[
    "verified", "violated", "unchecked", "open_obligations", "not_kept", "unavailable"
]


@dataclass(frozen=True)
class CalleePropertyVerdict:
    """Compact verdict for one property/scenario of a merged callee specification."""

    property: str
    scenario: str
    result: Literal["holds", "violated", "unchecked"]
    states: int = 0
    assumptions: tuple[str, ...] = ()
    trace: tuple[str, ...] = ()
    deadline: float | None = None


@dataclass(frozen=True)
class CalleeVerdictSummary:
    """Persisted verdict summary of a merged callee part's specification."""

    part: str
    module: str
    fill_path: str
    input_digest: str
    verdict_status: VerdictStatus
    verdicts: tuple[CalleePropertyVerdict, ...] = ()
    open_obligations: tuple[str, ...] = ()
    not_kept: tuple[str, ...] = ()
    nothing: str | None = None


def render_callee_verdicts(summaries: Sequence[CalleeVerdictSummary]) -> list[str]:
    """Render persisted callee verdict summaries for a caller specification turn."""
    lines: list[str] = []
    for summary in summaries:
        head = f"- `{summary.part}` (`{summary.module}`, `{summary.fill_path}`): "
        if summary.verdict_status == "unavailable":
            if summary.nothing:
                lines.append(f"{head}verdict_status: unavailable (@nothing: {summary.nothing})")
            else:
                lines.append(
                    f"{head}verdict_status: unavailable (checker summary missing or stale; "
                    "not checked)"
                )
        elif summary.verdict_status == "not_kept":
            lines.append(f"{head}verdict_status: not_kept (retained stub or earlier Fill)")
        else:
            lines.append(f"{head}verdict_status: {summary.verdict_status}")
        for reason in summary.not_kept:
            lines.append(f"  - not kept: {reason}")
        for obligation in summary.open_obligations:
            lines.append(f"  - open obligation: {obligation}")
        if summary.verdict_status != "unavailable":
            if summary.verdicts:
                for verdict in summary.verdicts:
                    assumptions = (
                        f"; assumption: {'; '.join(verdict.assumptions)}"
                        if verdict.assumptions
                        else ""
                    )
                    if verdict.result == "holds":
                        lines.append(
                            f"  - `{verdict.property}` ({verdict.scenario}{assumptions}): holds"
                        )
                    elif verdict.result == "violated":
                        trace = f": {', '.join(verdict.trace)}" if verdict.trace else ""
                        lines.append(
                            f"  - `{verdict.property}` ({verdict.scenario}{assumptions}): "
                            f"violated{trace}"
                        )
                    else:
                        limit = (
                            "" if verdict.deadline is None else f" within {verdict.deadline:g} s"
                        )
                        lines.append(
                            f"  - `{verdict.property}` ({verdict.scenario}{assumptions}): "
                            f"unchecked{limit}"
                        )
            elif summary.verdict_status == "verified":
                lines.append("  - no property stated; base check passed")
    return lines


def render_specification(
    context: SpecContext,
    callee_verdicts: Sequence[CalleeVerdictSummary] = (),
    *,
    caps: dict[str, int] | None = None,
    max_calls: int | None = MAX_SPEC_CALLS,
) -> str:
    """The text of the `specification` evidence (`SPECIFICATION_TITLE` above it): calls,
    actions, ports, requirements and tests, and what the checks have said so far. The same context
    gives the same text: no line of the model and no local path."""
    blocks: list[list[str]] = [
        [f"Your part is `{context.part}`."],
    ]
    if not context.files:
        blocks.append(
            [
                "Its patterns match no code file that has graph nodes, so the graph says nothing "
                "of its calls."
            ]
        )
    blocks.append(
        [
            "Calls inside your part (both ends in your part's code: your part's `Fill` neither "
            "cites them nor states them, and MAGE refuses a `@not-specified` for one as not "
            "needed; a piece modelled in place answers in its own `Fill` the calls between it "
            "and your other pieces):",
            *_call_lines(context.inside, limit=max_calls, caps=caps),
        ]
    )
    blocks.append(
        [
            "Calls from outside into your part (each is owed an action of yours that cites one "
            "end, or a `@not-specified` with a reason; once an action cites either end, a "
            "`@not-specified` for it is refused as not needed):",
            *_call_lines(context.into),
        ]
    )
    blocks.append(
        ["Calls from your part to outside (owed the same way):", *_call_lines(context.out_of)]
    )
    does = [line for action in context.actions for line in _action_lines(action)]
    blocks.append(
        [
            "What your part does, as the generated module reads it:",
            *(does or ["- it performs no action"]),
        ]
    )
    ports = [line for port in context.ports for line in _port_lines(port)]
    blocks.append(
        [
            "Your part's ports, as your part sees them (`in` is taken in, `out` is sent):",
            *(ports or ["- no port"]),
        ]
    )
    blocks.append(
        [
            "Requirements your part or its system satisfies (name the usage in `@requirement`):",
            *([_requirement_line(r) for r in context.requirements] or ["- none"]),
        ]
    )
    tests = [
        f"- `{own.path}`: reaches "
        + ", ".join(f"`{part}` ({_plural(count, 'relation')})" for part, count in own.reaches)
        for own in context.tests
    ]
    blocks.append(["Your part's own test files:", *(tests or ["- none"])])
    blocks.append(
        [
            "What the checks have said of your part's specification so far:",
            *_verdict_lines(context.verdicts),
        ]
    )
    if callee_verdicts:
        blocks.append([CALLEE_VERDICTS_TITLE, *render_callee_verdicts(callee_verdicts)])
    return "\n\n".join("\n".join(block) for block in blocks)


def _generated_role(path: str) -> str:
    name = posixpath.basename(path)
    if name.endswith("State.tla"):
        return "generated state module"
    if name.endswith("System.tla"):
        return "generated composition system module"
    if name.endswith(".tla"):
        return "generated run module"
    if name.endswith(".cfg"):
        stem = name.removesuffix(".cfg")
        if "_test_" in stem:
            return "test outcome cfg"
        if "_premise_" in stem:
            return "premise cfg"
        if "_" in stem or "." in stem:
            return "scenario cfg"
        return "base cfg"
    return "generated file"


def _generated_pointer(file: SysmlDocument) -> str:
    lines = len(file.text.splitlines())
    return f"- `/{file.path}` ({_plural(lines, 'line')}; {_generated_role(file.path)})"


def render_generated(
    files: Sequence[SysmlDocument],
    not_generated: Sequence[tuple[str, str]],
    *,
    left_out: Sequence[tuple[str, str]] = (),
    caps: dict[str, int] | None = None,
) -> str:
    """The text under `GENERATED_TITLE`: checkout file pointers (path, line count, role) for
    the modules and cfgs MAGE generates beside a specification turn's Fill files, then each
    definition of the turn it generates nothing for, with why (`not_generated`, as `(where,
    reason)`), then what each composition written leaves out (`left_out`, as `(composition,
    reason)`, rulings R40); a turn with none says that nothing is generated."""
    del caps
    blocks: list[str] = []
    if files:
        blocks.append(GENERATED_FILES)
        blocks.append("\n".join(_generated_pointer(file) for file in files))
    reasons: dict[str, list[str]] = {}
    for where, reason in not_generated:
        reasons.setdefault(where, []).append(reason)
    blocks += [
        "\n".join((NOT_GENERATED.format(where=where), *(f"- {r}" for r in found), NO_FILL))
        for where, found in reasons.items()
    ]
    left: dict[str, list[str]] = {}
    for where, reason in left_out:
        left.setdefault(where, []).append(reason)
    blocks += [
        "\n".join((LEFT_OUT.format(where=where), *(f"- {r}" for r in found), LEFT_OUT_NO_FILL))
        for where, found in left.items()
    ]
    return "\n\n".join(blocks) or NOTHING_GENERATED


def render_can_change(
    writable: Sequence[str], fixed: Sequence[str] | None, *, system: bool = False
) -> str:
    """The text under `GRADING_CAN_CHANGE_TITLE`, for a turn's grader: the patterns its agent may
    write, whether the turn is the system's own (`system`: the system's ports and their callers
    are its alone), then, for a turn that keeps what the run published (`fixed` given), that it
    is fixed, with the files among those it may write that hold some of it."""
    lines = [
        f"The agent may write: {_listed([f'`{pattern}`' for pattern in writable])}.",
        GRADING_THE_SYSTEM if system else GRADING_BELOW_THE_SYSTEM,
    ]
    if fixed is not None:
        files = _listed([f"`{path}`" for path in fixed]) if fixed else ""
        held = f" The files the agent may write that hold it: {files}." if fixed else ""
        lines.append(f"{GRADING_FIXED}{held}")
    return "\n".join(lines)


# The exits of the ways into a part's code (`mtk-dq6.45`).

EXITS_TITLE = "The ways into your part's code, and where each leaves:"
MAX_EXIT_WAYS = 30
"""The most ways in the exits text lists; the rest are counted."""
MAX_EXIT_TEXT = 120
"""The most characters of an exit's line the text shows."""


def render_exits(
    found: Sequence[SymbolExits],
    answered: frozenset[tuple[str, str, int]] = frozenset(),
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """Each way into the part's code with more than one exit, with each exit's line, kind and
    text, at most `MAX_EXIT_WAYS`; those with one exit only (an accessor, a one-line handler)
    are counted, not listed. An exit the behavior already answers (`answered`, as
    `(path, symbol, line)`) and a catch are marked: neither is owed (`mtk-dq6.55`)."""
    shown = [way for way in found if len(way.exits) > 1]
    single = len(found) - len(shown)
    if not shown and not single:
        return "The code graph shows no way into your part's code whose exits can be read."
    lines = [
        "Each way into your part's code (a function another part calls, or that nothing in the "
        "graph calls), with every line where it leaves: a return, a throw, a catch, or its end. "
        "Each is a path the code can take, which the model answers or states as not modelled."
    ]
    for way in shown[:MAX_EXIT_WAYS]:
        lines.append(f"- `{way.path}` `{way.symbol}` (line {way.line}):")
        lines.extend(
            f"  - line {e.line}, {e.kind}: `{_cut(e.text, MAX_EXIT_TEXT, caps=caps)}`"
            + _exit_mark(e, (way.path, way.symbol, e.line) in answered)
            for e in way.exits
        )
    left = len(shown) - MAX_EXIT_WAYS
    if left > 0:
        record_cap(caps, "MAX_EXIT_WAYS")
        lines.append(f"{_ways(left)} with more than one exit not shown.")
    if single:
        lines.append(
            f"{_ways(single)} {'has' if single == 1 else 'have'} one exit only, and "
            f"{'is' if single == 1 else 'are'} not listed."
        )
    return "\n".join(lines)


def _exit_mark(found: Exit, answered: bool) -> str:
    if answered:
        return " (answered by the behavior)"
    return " (a catch: never owed)" if found.kind == "catch" else ""


OWED_EXITS_TITLE = "The ways into your part's code that its behavior owes, and where each leaves:"


def render_owed_exits(ways: PartWays, *, caps: dict[str, int] | None = None) -> str:
    """The behavior turn's exits text: each way into the part's code (`ways.ways`) with more than
    one exit the behavior owes, marked owed, with each exit's line, kind and text (owed, or a
    catch, never owed), at most `MAX_EXIT_WAYS`; the ways in with one path out named after
    them. What it marks owed is what `owed_ways` holds."""
    if not ways.ways:
        return "The code graph shows no way into your part's code."
    owing = [way for way in ways.ways if len(owed(ways.exits.get(way, ()))) > 1]
    single = [way for way in ways.ways if way not in owing]
    lines = [
        "Each way into your part's code (a function another part calls, or that nothing in the "
        "graph calls) with more than one path out is owed: an action of your behavior is tied to "
        "it, and each exit marked owed is answered by a step or stated as not modelled, naming "
        "the way in by its function. A catch is listed, never owed: its return or throw is."
    ]
    for path, symbol in owing[:MAX_EXIT_WAYS]:
        lines.append(f"- owed: `{path}` `{symbol}`:")
        for e in ways.exits[(path, symbol)]:
            text = _cut(e.text, MAX_EXIT_TEXT, caps=caps)
            if e.kind in OWED_KINDS:
                lines.append(f"  - owed: line {e.line}, {e.kind}: `{text}`")
            else:
                lines.append(
                    f"  - line {e.line}, {e.kind}, not owed (its return or throw is): `{text}`"
                )
    left = len(owing) - MAX_EXIT_WAYS
    if left > 0:
        record_cap(caps, "MAX_EXIT_WAYS")
        lines.append(f"{_ways(left)} owed not shown: the problems name each.")
    if single:
        named = ", ".join(f"`{path}` `{symbol}`" for path, symbol in single[:MAX_EXIT_WAYS])
        more = len(single) - MAX_EXIT_WAYS
        if more > 0:
            record_cap(caps, "MAX_EXIT_WAYS")
        lines.append(
            f"Ways in with one path out, which owe nothing: {named}"
            + (f", and {_ways(more)}." if more > 0 else ".")
        )
    return "\n".join(lines)


def _ways(count: int) -> str:
    return f"{count} more {'way in' if count == 1 else 'ways in'}"


def _cut(text: str, limit: int, *, caps: dict[str, int] | None = None) -> str:
    if len(text) <= limit:
        return text
    record_cap(caps, "MAX_EXIT_TEXT")
    return f"{text[: limit - 3]}..."
