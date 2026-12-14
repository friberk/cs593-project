"""The evidence of the code graph a turn is given (ADR 0042): one titled text of the turn's
kinds, built for the checkout as it is now.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import assert_never

from mage_core.graphs import analyse
from mage_core.index.excerpt import FileReader
from mage_core.runfiles import Crossing, FileNodes, FrozenIndex, PairRelations, RunFiles
from mage_core.sysml import ModelFacts, SysmlDocument, SysmlTool

from mage_modeling.cases import part_files, system_of
from mage_modeling.crossings import render_crossings
from mage_modeling.derivation.errors import read_verified_texts
from mage_modeling.derivation.model_files import declares, realized, top_files
from mage_modeling.derivation.names import SUFFIX, definition_of
from mage_modeling.derivation.part_graph import (
    part_crossings,
    part_own_tests,
    part_separations,
    pieces_text,
    ways_of_parts,
)
from mage_modeling.derivation.reads import observations_of, pairs_of, read_model
from mage_modeling.derivation.spec_evidence import (
    exits_text,
    generated_text,
    owed_exits_text,
    shape_text,
    specification_text,
)
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.documents import is_document
from mage_modeling.evidence import (
    BOUNDARY_TITLE,
    DOCUMENTS_TITLE,
    EXITS_TITLE,
    FOLDERS_TITLE,
    GENERATED_TITLE,
    MAX_PIECE_PAIRS,
    MAX_SPEC_CALLS,
    NO_PART,
    OBSERVATIONS_TITLE,
    OWED_EXITS_TITLE,
    PIECES_TITLE,
    SHAPE_TITLE,
    SPECIFICATION_TITLE,
    TESTS_TITLE,
    TOP,
    WAYS_IN_TITLE,
    FileReach,
    RenderedEvidence,
    boundary_groups,
    folders_of,
    folders_unreadable,
    in_boundary_order,
    many_tops,
    no_code,
    no_top,
    render_declared,
    render_documents,
    render_folders,
    render_observations,
    render_piece_ports,
    render_pieces,
    render_tests,
    render_ways_in,
    singletons,
    titled,
    totals,
    undeclared,
    unreadable,
)
from mage_modeling.observations import Observation
from mage_modeling.owed_ways import OWED_KINDS, PartWays, owed
from mage_modeling.recipe import EvidenceKind, PartRef, Turn
from mage_modeling.specs.exits import Exit, SymbolExits, way_in_exits
from mage_modeling.specs.owed_exits import behavior_answered
from mage_modeling.ties import (
    counts_text,
    example_text,
    parts_with_pieces,
    piece_files,
    render_pairs,
    render_part,
)


class Evidence:
    """What the code graph says to a turn (ADR 0042), over the run's files, the file reader, the
    SysML tool and the specifications' checks."""

    def __init__(
        self, files: RunFiles, reader: FileReader, sysml: SysmlTool, spec_checks: SpecChecks
    ) -> None:
        self._files = files
        self._reader = reader
        self._sysml = sysml
        self._spec_checks = spec_checks

    async def evidence(
        self,
        turn: Turn,
        part: PartRef,
        frozen: FrozenIndex,
        folder: str,
        checkout: Path,
        *,
        section: str | None = None,
    ) -> str:
        """What the code graph says to the turn, titled by kind in the turn's order, for the
        model in the checkout as it is now: what the turn is given in its message and as
        `evidence`. Every state of a half-written model gives a text: the turn's agent calls this
        while it writes. When `section` is given (`"all"` or one kind enabled for the turn), only
        the requested section(s) are rendered and prose caps are lifted."""
        return (await self.rendered(turn, part, frozen, folder, checkout, section=section)).text

    async def rendered(
        self,
        turn: Turn,
        part: PartRef,
        frozen: FrozenIndex,
        folder: str,
        checkout: Path,
        *,
        section: str | None = None,
    ) -> RenderedEvidence:
        """Render the turn's evidence together with structured cap hit counts."""
        if section is None:
            selected: tuple[EvidenceKind, ...] = turn.evidence
            uncapped = False
        else:
            available = _available_sections(turn, part)
            normalized = " ".join(
                section.strip().lower().replace("_", " ").replace("-", " ").split()
            )
            matched_kind: EvidenceKind | None = next(
                (k for k in available if k == normalized), None
            )
            if normalized == "all":
                selected = tuple(available)
            elif matched_kind is not None:
                selected = (matched_kind,)
            else:
                if available:
                    valid = ", ".join([*available, "all"])
                    return RenderedEvidence(
                        f"Unknown evidence section {section!r} here. Available sections: {valid}."
                    )
                return RenderedEvidence(
                    f"Unknown evidence section {section!r} here. There are no evidence sections."
                )
            uncapped = True

        documents = await self._files.model_files(checkout)
        _, facts = await read_model(self._sysml, documents)
        sections: list[tuple[str, str]] = []
        caps: dict[str, int] = {}
        active_caps: dict[str, int] | None = None if uncapped else caps
        for kind in selected:
            match kind:
                case "folders":
                    text = await _folders_text(
                        self._files, part, facts, frozen, uncapped=uncapped, caps=active_caps
                    )
                    sections.append((FOLDERS_TITLE, text))
                case "shape":
                    text = await _shape_text(
                        self._files, part, facts, frozen, uncapped=uncapped, caps=active_caps
                    )
                    sections.append((SHAPE_TITLE, text))
                case "boundary":
                    if not part.is_root:  # the root has no boundary in the code
                        text = await _boundary_text(
                            self._files,
                            part,
                            documents,
                            facts,
                            frozen,
                            uncapped=uncapped,
                            caps=active_caps,
                        )
                        sections.append((BOUNDARY_TITLE, text))
                case "pieces":
                    if turn.ties:
                        text = await _pairs_text(
                            self._files, part, documents, facts, frozen, caps=active_caps
                        )
                    elif uncapped:
                        text = await _pieces_text_uncapped(
                            self._files, part, documents, facts, frozen
                        )
                    else:
                        text = await _pieces_text(
                            self._files, part, documents, facts, frozen, caps=active_caps
                        )
                    sections.append((PIECES_TITLE, text))
                case "tests":
                    text = await _tests_text(
                        self._files, part, documents, facts, frozen, caps=active_caps
                    )
                    sections.append((TESTS_TITLE, text))
                case "observations":
                    observed = await observations_of(self._files, frozen, sorted(frozen.tests))
                    items = [o for found in observed.values() for o in found]
                    text = (
                        _render_observations_uncapped(items)
                        if uncapped
                        else render_observations(items, caps=active_caps)
                    )
                    sections.append((OBSERVATIONS_TITLE, text))
                case "ways in":
                    system = system_of(document.path for document in documents)
                    text = unreadable("ways in") if facts is None else render_ways_in(facts, system)
                    sections.append((WAYS_IN_TITLE, text))
                case "documents":
                    model_files = frozenset(document.path for document in documents)
                    doc_candidates = frozen.kept - frozen.code - model_files
                    text = (
                        _render_documents_uncapped(doc_candidates)
                        if uncapped
                        else render_documents(doc_candidates, caps=active_caps)
                    )
                    sections.append((DOCUMENTS_TITLE, text))
                case "specification":
                    if not part.is_root:  # the root has no code of its own to specify
                        text = await _specification_text(
                            self._files,
                            self._spec_checks,
                            turn,
                            part,
                            documents,
                            facts,
                            frozen,
                            checkout,
                            uncapped=uncapped,
                            caps=active_caps,
                        )
                        sections.append((SPECIFICATION_TITLE, text))
                    if turn.generates is not None and facts is not None:
                        text = await generated_text(
                            self._files,
                            self._spec_checks,
                            turn.generates,
                            part,
                            facts,
                            checkout,
                            caps=active_caps,
                        )
                        sections.append((GENERATED_TITLE, text))
                case "exits":
                    if not part.is_root:  # the root has no code of its own
                        text = await _exits_text(
                            self._files,
                            self._reader,
                            part,
                            facts,
                            frozen,
                            folder,
                            uncapped=uncapped,
                            caps=active_caps,
                        )
                        sections.append((EXITS_TITLE, text))
                case "owed exits":
                    if not part.is_root:  # the root has no code of its own
                        text = await _owed_exits_text(
                            self._files,
                            self._reader,
                            part,
                            facts,
                            frozen,
                            folder,
                            uncapped=uncapped,
                            caps=active_caps,
                        )
                        sections.append((OWED_EXITS_TITLE, text))
                case _:
                    assert_never(kind)
        return RenderedEvidence(titled(sections), caps)


def _available_sections(turn: Turn, part: PartRef) -> list[EvidenceKind]:
    return [
        kind
        for kind in turn.evidence
        if not (part.is_root and kind in ("boundary", "exits", "owed exits"))
        and not (part.is_root and kind == "specification" and turn.generates is None)
    ]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _total(counts: Sequence[tuple[str, int]]) -> int:
    return sum(count for _, count in counts)


def _folder_of(file: str) -> str:
    return file.rsplit("/", 1)[0] if "/" in file else TOP


def _shown_folder(folder: str, folders: Mapping[str, frozenset[str]]) -> str:
    name = "the repository's top" if folder == TOP else f"`{folder}`"
    return f"{name} ({_plural(len(folders.get(folder, ())), 'file')})"


async def _tests_text(
    run_files: RunFiles,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The part's own test files (at the root, those that reach no part), each with what
    crosses from it into the part and into the other parts (at the root, into the code in
    no part), and what each observes, read from the frozen code graph."""
    if facts is None:
        return unreadable("tests")
    owner = None if part.is_root else definition_of(part)
    if owner is not None and not declares(facts, owner, part.file):
        return undeclared("tests", owner, part.file)
    model_files = frozenset(document.path for document in documents)
    parts = part_files(facts, model_files, frozen.code, frozen.tests)
    own = await part_own_tests(run_files, owner, documents, facts, frozen)
    groups = _shown_from(owner, parts, frozen.code - frozen.tests)
    reaches = [
        FileReach(test, await run_files.crossings(frozen, frozenset({test}), groups))
        for test in own
    ]
    return render_tests(
        owner,
        reaches,
        await observations_of(run_files, frozen, own),
        caps=caps,
    )


async def _folders_text(
    run_files: RunFiles,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    uncapped: bool = False,
    caps: dict[str, int] | None = None,
) -> str:
    """How the graph relates the folders of the part's code files (all of them at the root),
    the test files left out."""
    code = frozen.code - frozen.tests
    if not part.is_root:  # a part's code files come from its patterns, in the model
        if facts is None:
            return folders_unreadable()
        code = realized(facts, definition_of(part), code)
        if not code:
            return no_code("folders")
    folders = folders_of(code)
    pairs = await run_files.relations(frozen, folders)
    file_pairs = await run_files.relations(frozen, singletons(code))
    if not uncapped:
        return render_folders(folders, pairs, file_pairs, caps=caps)
    return _render_folders_uncapped(folders, pairs, file_pairs)


def _render_folders_uncapped(
    folders: Mapping[str, frozenset[str]],
    pairs: Sequence[PairRelations],
    file_pairs: Sequence[PairRelations],
) -> str:
    relations = sum(_total(pair.counts) for pair in file_pairs)
    if not relations:
        return "The code graph has no relation between two code files."
    across = sum(
        _total(pair.counts) for pair in file_pairs if _folder_of(pair.one) != _folder_of(pair.other)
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
    for pair in heaviest:
        lines.append(
            f"- {_shown_folder(pair.one, folders)} and {_shown_folder(pair.other, folders)}: "
            f"{counts_text(pair.counts)}"
        )
        lines.extend(f"  - {example_text(e)}" for e in pair.examples)
    return "\n".join(lines)


async def _shape_text(
    run_files: RunFiles,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    uncapped: bool = False,
    caps: dict[str, int] | None = None,
) -> str:
    if not uncapped:
        return await shape_text(run_files, part, facts, frozen, caps=caps)
    code = frozen.code - frozen.tests
    if not part.is_root:
        if facts is None:
            return unreadable("shape")
        code = realized(facts, definition_of(part), code)
        if not code:
            return no_code("shape")
    each = singletons(code)
    untested = frozen.code - frozen.tests
    nodes = tuple(held for held in await run_files.nodes(frozen) if held.file in untested)
    file_pairs = await run_files.relations(frozen, each)
    uses = await run_files.uses(frozen, each)
    return _render_shape_uncapped(code, nodes, file_pairs, uses)


def _render_shape_uncapped(
    files: Iterable[str],
    nodes: Sequence[FileNodes],
    file_pairs: Sequence[PairRelations],
    uses: Iterable[tuple[str, str]],
) -> str:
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
        f"{classes} {'class' if classes == 1 else 'classes'}, "
        f"{_plural(functions, 'function')} and "
        f"{_plural(other, 'other symbol')}."
    )

    related: dict[str, int] = {}
    for pair in file_pairs:
        for end in (pair.one, pair.other):
            if end in part:
                related[end] = related.get(end, 0) + _total(pair.counts)
    related_title = "The most related files, by their relations to other files of it:"
    if not related:
        related_lines = [f"{related_title} none."]
    else:
        ordered = sorted(related, key=lambda file: (-related[file], file))
        related_lines = [
            related_title,
            *(f"- `{file}`: {_plural(related[file], 'relation')}" for file in ordered),
        ]

    comm_title = "graphify's communities over these files:"
    holding: dict[int, set[str]] = {}
    for held in nodes:
        for community in held.communities:
            holding.setdefault(community, set()).add(held.file)
    shown = {
        community: (sorted(held & part), len(held - part))
        for community, held in holding.items()
        if len(held & part) >= 2
    }
    if not shown:
        comm_lines = [f"{comm_title} none holds two files of your part."]
    else:
        ordered_comms = sorted(shown, key=lambda community: (-len(shown[community][0]), community))
        comm_lines = [comm_title]
        for community in ordered_comms:
            inside, beyond = shown[community]
            head = f"{_plural(len(inside), 'file')} of your part"
            if beyond:
                head += f" and {_plural(beyond, 'file')} beyond your part"
            files_txt = ", ".join(f"`{file}`" for file in inside)
            comm_lines.append(f"- community {community}: {head}: {files_txt}")

    cycle_title = "Files that use each other round in a cycle:"
    edges = [(user, used) for user, used in uses if user in part and used in part]
    cycles = analyse(part, edges, dict.fromkeys(part, "-")).sccs
    if not cycles:
        cycle_lines = [f"{cycle_title} none."]
    else:
        cycle_lines = [
            cycle_title,
            *(f"- {', '.join(f'`{file}`' for file in cycle)}" for cycle in cycles),
        ]

    return "\n".join((counts, *related_lines, *comm_lines, *cycle_lines))


async def _boundary_text(
    run_files: RunFiles,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    uncapped: bool = False,
    caps: dict[str, int] | None = None,
) -> str:
    """What crosses the boundary of a part that is not the root, by other part and
    direction, the test files left out, each with how the model answers it now
    (`render_crossings`); then what each part it uses declares now, when there is one."""
    definition = definition_of(part)
    if facts is None:
        return unreadable("boundary")
    if not declares(facts, definition, part.file):
        return undeclared("boundary", definition, part.file)
    model_files = frozenset(document.path for document in documents)
    own, _ = boundary_groups(facts, model_files, definition, frozen.code - frozen.tests)
    if not own:
        return no_code("boundary")
    (crossings,) = await part_crossings(run_files, facts, model_files, frozen, only=definition)
    rendered = render_crossings(facts, crossings, caps=caps)
    if uncapped:
        rendered = _expand_used_lines(rendered, crossings.crossings)
    sections = (
        rendered,
        render_declared(crossings.crossings, facts),
    )
    return "\n\n".join(section for section in sections if section)


def _expand_used_lines(text: str, crossings: Sequence[Crossing]) -> str:
    used_iter = iter(
        ", ".join(
            f"{label} ({kind}, {file})" if kind else f"{label} ({file})"
            for file, label, kind in crossing.used
        )
        for crossing in in_boundary_order(crossings)
        if crossing.used
    )
    out_lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("  - what it uses: "):
            full_used = next(used_iter, None)
            out_lines.append(f"  - what it uses: {full_used}" if full_used is not None else line)
        else:
            out_lines.append(line)
    return "\n".join(out_lines)


def _piece_definition(
    part: PartRef, documents: Sequence[SysmlDocument]
) -> tuple[str | None, str | None, str | None]:
    if part.is_root:
        top = top_files(documents)
        if len(top) > 1:
            return None, None, many_tops(top)
        if not top:
            return None, None, no_top()
        (file,) = top
        name = file.removesuffix(SUFFIX)
        return file, f"{name}::{name}", None
    return part.file, definition_of(part), None


async def _pieces_text(
    run_files: RunFiles,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """How the graph relates the pieces the checkout's part has now, before any tie, the test
    files left out. At the root the part is the one file at the model's top, named or not."""
    file, definition, err = _piece_definition(part, documents)
    if err is not None:
        return err
    assert file is not None
    assert definition is not None
    if facts is None:
        return unreadable("pieces")
    if not declares(facts, definition, file):
        return undeclared("pieces", definition, file)
    model_files = frozenset(document.path for document in documents)
    return await pieces_text(run_files, facts, model_files, frozen, definition, caps=caps)


async def _pieces_text_uncapped(
    run_files: RunFiles,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
) -> str:
    file, definition, err = _piece_definition(part, documents)
    if err is not None:
        return err
    assert file is not None
    assert definition is not None
    if facts is None:
        return unreadable("pieces")
    if not declares(facts, definition, file):
        return undeclared("pieces", definition, file)
    model_files = frozenset(document.path for document in documents)
    declared = parts_with_pieces(facts, model_files).get(definition, ())
    if not declared:
        return render_pieces((), None, None)
    untested = frozen.code - frozen.tests
    tops = {
        e.qualified_name for e in facts.elements if e.kind == "part def" and "/" not in e.document
    }
    code = untested if definition in tops else realized(facts, definition, untested)
    reach = piece_files(facts, declared, untested)
    held = {piece: held & code for piece, held in reach.items() if held & code}
    (separations,) = await part_separations(run_files, facts, model_files, frozen, only=definition)
    found = totals(await run_files.relations(frozen, singletons(code)), held, code)
    outside = [piece for piece, held_files in reach.items() if held_files - code]
    capped_text = render_pieces(
        declared,
        separations.part,
        found,
        outside=outside,
        needed=separations.needed,
        separations=facts.separations,
    )
    if len(declared) <= 1:
        return capped_text
    ordered = sorted(
        separations.part.relations,
        key=lambda r: (-_total(r.counts), r.one, r.other),
    )
    heaviest_part = replace(separations.part, relations=tuple(ordered))
    capped_head = render_part(None, heaviest_part, most=MAX_PIECE_PAIRS)
    uncapped_head = render_part(None, heaviest_part, most=None)
    return (
        uncapped_head + capped_text.removeprefix(capped_head)
        if capped_text.startswith(capped_head)
        else capped_text
    )


async def _pairs_text(
    run_files: RunFiles,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    *,
    caps: dict[str, int] | None = None,
) -> str:
    """The pairs of the part's pieces the frozen graph relates, with how the checkout's model
    ties each, then the ports of the part's pieces."""
    if facts is None:
        return render_pairs(None, ())
    pairs = await pairs_of(run_files, facts, documents, frozen, only=definition_of(part))
    text = render_pairs(facts, pairs, caps=caps)
    pieces = parts_with_pieces(facts, frozenset(d.path for d in documents)).get(
        definition_of(part), ()
    )
    return f"{text}\n\n{render_piece_ports(facts, pieces)}" if pieces else text


def _render_observations_uncapped(observed: Sequence[Observation]) -> str:
    if not observed:
        return render_observations(observed)
    ordered = sorted(observed, key=lambda o: (o.path, o.line))
    lines: list[str] = []
    for path in sorted({o.path for o in ordered}):
        lines.append(f"`{path}`:")
        tests: dict[str | None, list[Observation]] = {}
        for observation in [o for o in ordered if o.path == path]:
            tests.setdefault(observation.test, []).append(observation)
        for test, found in tests.items():
            lines.append("- outside every test:" if test is None else f"- `{test}`:")
            lines.extend(f"  - line {o.line} ({o.kind}): `{o.text}`" for o in found)
    return "\n".join(lines)


def _render_documents_uncapped(files: Iterable[str]) -> str:
    shown = sorted(file for file in files if is_document(file))
    if not shown:
        return render_documents(())
    return "\n".join(f"- `{file}`" for file in shown)


async def _specification_text(
    run_files: RunFiles,
    spec_checks: SpecChecks,
    turn: Turn,
    part: PartRef,
    documents: Sequence[SysmlDocument],
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    checkout: Path,
    *,
    uncapped: bool = False,
    caps: dict[str, int] | None = None,
) -> str:
    return await specification_text(
        run_files,
        spec_checks,
        turn,
        part,
        documents,
        facts,
        frozen,
        checkout,
        caps=None if uncapped else caps,
        max_calls=None if uncapped else MAX_SPEC_CALLS,
    )


async def _exits_text(
    run_files: RunFiles,
    reader: FileReader,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    folder: str,
    *,
    uncapped: bool = False,
    caps: dict[str, int] | None = None,
) -> str:
    if not uncapped:
        return await exits_text(run_files, reader, part, facts, frozen, folder, caps=caps)
    if facts is None:
        return unreadable("exits")
    files = realized(facts, definition_of(part), frozen.code - frozen.tests)
    if not files:
        return no_code("exits")
    graph = await run_files.code_graph(frozen)
    texts = await read_verified_texts(reader, folder, files, frozen.digests)
    definition = definition_of(part)
    performed = {p.action for p in facts.performs if p.performer == definition and p.action}
    answered = behavior_answered(facts, performed)
    return _render_exits_uncapped(way_in_exits(graph, frozenset(files), texts), answered)


def _render_exits_uncapped(
    found: Sequence[SymbolExits], answered: frozenset[tuple[str, str, int]]
) -> str:
    shown = [way for way in found if len(way.exits) > 1]
    single = len(found) - len(shown)
    if not shown and not single:
        return "The code graph shows no way into your part's code whose exits can be read."
    lines = [
        "Each way into your part's code (a function another part calls, or that nothing in the "
        "graph calls), with every line where it leaves: a return, a throw, a catch, or its end. "
        "Each is a path the code can take, which the model answers or states as not modelled."
    ]
    for way in shown:
        lines.append(f"- `{way.path}` `{way.symbol}` (line {way.line}):")
        lines.extend(
            f"  - line {e.line}, {e.kind}: `{e.text}`"
            + _exit_mark(e, (way.path, way.symbol, e.line) in answered)
            for e in way.exits
        )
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


async def _owed_exits_text(
    run_files: RunFiles,
    reader: FileReader,
    part: PartRef,
    facts: ModelFacts | None,
    frozen: FrozenIndex,
    folder: str,
    *,
    uncapped: bool = False,
    caps: dict[str, int] | None = None,
) -> str:
    if not uncapped:
        return await owed_exits_text(run_files, reader, part, facts, frozen, folder, caps=caps)
    if facts is None:
        return unreadable("owed exits")
    found = await ways_of_parts(run_files, reader, facts, frozen, folder, (definition_of(part),))
    if not found:
        return no_code("owed exits")
    return _render_owed_exits_uncapped(found[0])


def _render_owed_exits_uncapped(ways: PartWays) -> str:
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
    for path, symbol in owing:
        lines.append(f"- owed: `{path}` `{symbol}`:")
        for e in ways.exits[(path, symbol)]:
            if e.kind in OWED_KINDS:
                lines.append(f"  - owed: line {e.line}, {e.kind}: `{e.text}`")
            else:
                lines.append(
                    f"  - line {e.line}, {e.kind}, not owed (its return or throw is): `{e.text}`"
                )
    if single:
        named = ", ".join(f"`{path}` `{symbol}`" for path, symbol in single)
        lines.append(f"Ways in with one path out, which owe nothing: {named}.")
    return "\n".join(lines)


def _ways(count: int) -> str:
    return f"{count} more {'way in' if count == 1 else 'ways in'}"


def _shown_from(
    owner: str | None, parts: Mapping[str, frozenset[str]], untested: frozenset[str]
) -> dict[str, frozenset[str]]:
    """The groups a test file of `owner` is shown crossing into: the owner's files, and each
    other part's files beyond the owner's (a part above it adds only what it holds besides);
    at the root (None), the code no part holds."""
    if owner is None:
        rest = untested - frozenset[str]().union(*parts.values())
        return {NO_PART: rest} if rest else {}
    mine = parts.get(owner, frozenset())
    groups = {owner: mine} if mine else {}
    groups.update(
        (other, held - mine) for other, held in parts.items() if other != owner and held - mine
    )
    return groups
