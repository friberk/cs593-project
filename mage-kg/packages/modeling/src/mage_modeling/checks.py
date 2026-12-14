"""MAGE's exact checks on a derived model (spec section 9.4).

Pure functions that turn OpenSysML's problems and the model's facts into the problems an agent must
fix before its turn passes. Nothing here does IO.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Literal

from mage_core.agents import CheckReport, StructuredProblem
from mage_core.index.graph import CodeGraph
from mage_core.sysml import (
    ElementKind,
    ModelElement,
    ModelFacts,
    RenderedView,
    SysmlDocument,
    SysmlProblem,
)

from mage_modeling.cases import case_problems
from mage_modeling.connections import connection_problems
from mage_modeling.crossings import PartCrossings, crossing_problems
from mage_modeling.imports import import_problems
from mage_modeling.kept import kept_problems
from mage_modeling.kinds import kind_problems
from mage_modeling.layout import layout_problems
from mage_modeling.library import MAGE_FILE
from mage_modeling.links import link_problems
from mage_modeling.names import name_problems
from mage_modeling.owed import without_stated
from mage_modeling.owed_ways import PartWays, holds_ways, owed_way_problems
from mage_modeling.part_names import part_name_problems
from mage_modeling.patterns import PatternError, matched
from mage_modeling.performs import perform_problems
from mage_modeling.pieces import piece_problems
from mage_modeling.ports import port_problems
from mage_modeling.problems import Problem as Problem
from mage_modeling.problems import ProblemCode
from mage_modeling.problems import render as render
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.checked import (
    checked_parts,
    fills_not_generated,
    fills_owed,
    spec_problems,
)
from mage_modeling.specs.opened import render_staged
from mage_modeling.steps import step_problems
from mage_modeling.ties import PartPairs, Separations, separation_problems, tie_problems
from mage_modeling.ways import way_problems
from mage_modeling.words import fill_word_problems, word_problems

ALLOWED_LIBRARIES = frozenset(
    {"ScalarValues", "Mage", "IdentityMetadata", "ISQ", "SI", "Collections", "Base", "Actions"}
)
# MAGE's computed views use these libraries; agents are offered only ALLOWED_LIBRARIES.
VIEW_LIBRARIES = frozenset({"Views", "StandardViewDefinitions", "SysML", "OpenSysMLRenderings"})
# The library of a verification method's kind, which the specifications' cases use; allowed once
# the specification duty holds, or when no duty is held (R34).
SPEC_LIBRARIES = frozenset({"VerificationCases"})
NORMALIZED_REPEAT_LIMIT = 3
"""Maximum consecutive identical coordinate-normalized problem multisets before stopping."""

_PATH_COORDINATE = re.compile(
    r"(?<![A-Za-z0-9_.:/-])"
    r"(?P<path>/?(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z][A-Za-z0-9_]*"
    r"|/?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)"
    r":\d+(?::\d+)?"
    r"(?!\d)"
)
_LINE_COORDINATE = re.compile(r"\bline\s+\d+\b", re.IGNORECASE)
_LINE_MARKER = "line <line>"


def normalize_coordinates(text: str) -> str:
    """Strip ONLY `<path>:<line>[:<col>]` and `line <N>` coordinates, preserving identifiers."""
    without_path_coords = _PATH_COORDINATE.sub(lambda match: match.group("path"), text)
    return _LINE_COORDINATE.sub(_LINE_MARKER, without_path_coords)


def structured_problem(problem: Problem) -> StructuredProblem:
    """Convert a domain `Problem` to a `StructuredProblem` with coordinate-normalized fields."""
    return StructuredProblem(
        code=problem.code,
        location=problem.where,
        message=problem.message,
        normalized_location=normalize_coordinates(problem.where),
        normalized_message=normalize_coordinates(problem.message),
    )


def structured_problems(problems: Sequence[Problem]) -> tuple[StructuredProblem, ...]:
    """Convert `problems` into a tuple of `StructuredProblem`, preserving multiplicity."""
    return tuple(structured_problem(problem) for problem in problems)


def exact_problems_digest(
    problems: Sequence[StructuredProblem], sentences: Sequence[str] = ()
) -> str:
    """Order-invariant, multiplicity-preserving SHA-256 digest of exact structured problems."""
    items = sorted(
        [
            *[
                json.dumps(["p", p.code, p.location, p.message], ensure_ascii=False)
                for p in problems
            ],
            *[json.dumps(["s", s], ensure_ascii=False) for s in sentences],
        ]
    )
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()


def normalized_problems_digest(
    problems: Sequence[StructuredProblem], sentences: Sequence[str] = ()
) -> str:
    """Order-invariant, multiplicity-preserving SHA-256 digest of normalized problems."""
    items = sorted(
        [
            *[
                json.dumps(
                    ["p", p.code, p.normalized_location, p.normalized_message],
                    ensure_ascii=False,
                )
                for p in problems
            ],
            *[json.dumps(["s", normalize_coordinates(s)], ensure_ascii=False) for s in sentences],
        ]
    )
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()


def check_report(
    problems: Sequence[Problem],
    *,
    staged: bool = False,
    pointers: Sequence[tuple[ProblemCode, str]] = (),
) -> CheckReport:
    """Render `problems` (staged for specification turns) alongside structured problem entries."""
    rendered = (
        render_staged(problems, pointers=pointers)
        if staged
        else render(problems, pointers=pointers)
    )
    return CheckReport(rendered, structured_problems(problems))


class LoopDetector[KeyT]:
    """Bounded repeat detector (R42): flags any-earlier exact keys and consecutive identical
    coordinate-normalized keys once their streak reaches `limit` (`NORMALIZED_REPEAT_LIMIT`)."""

    def __init__(self, limit: int = NORMALIZED_REPEAT_LIMIT) -> None:
        self._limit = limit
        self._exact: list[KeyT] = []
        self._last_normalized: KeyT | None = None
        self._normalized_repeats = 0

    def observe(self, exact: KeyT, normalized: KeyT) -> Literal["exact", "normalized"] | None:
        """Record `(exact, normalized)` and return `'exact'`, `'normalized'`, or `None`."""
        if exact in self._exact:
            self._exact.append(exact)
            return "exact"
        self._exact.append(exact)
        if normalized == self._last_normalized:
            self._normalized_repeats += 1
        else:
            self._last_normalized = normalized
            self._normalized_repeats = 1
        if self._normalized_repeats >= self._limit:
            return "normalized"
        return None

    def clear(self) -> None:
        """Reset recorded history so a new phase evaluates repeats afresh."""
        self._exact.clear()
        self._last_normalized = None
        self._normalized_repeats = 0


@dataclass(frozen=True)
class CheckInput:
    problems: tuple[SysmlProblem, ...]
    facts: ModelFacts | None  # None when the model is invalid
    kept: frozenset[str]  # every file the frozen index kept
    code: frozenset[str]  # the kept code files that have graph nodes
    ids_before: Mapping[str, str]
    """Each id of the run's last published version, with the qualified name of the element that
    had it; empty when the run has published nothing. MAGE alone writes ids, after a pass: an id
    in a turn's model that is not here was written by the agent (`id-written`)."""
    part: str | None  # the part's qualified name, or None for the whole model
    own_agent_pieces: frozenset[str]  # qualified names of the pieces handed to agents of their own
    model_files: frozenset[str]  # the paths of the model's files, `Mage.sysml` included or not
    pairs: tuple[PartPairs, ...] | None = None  # the parts whose ties are checked; None: no part
    tests: frozenset[str] = frozenset()  # the files of `code` that are tests (left out of coverage)
    # what the rules over cases and cited requirements (`cases`) are held to
    held: frozenset[str] = frozenset()
    """The duties that hold by now: "verification" (every test file has a case or a statement)
    and "requirements" (every way in has a use case or a statement)."""
    test_reach: Mapping[str, Mapping[str, int]] | None = None
    """Test file -> part definition -> the number of the graph's relations between the test file
    and the part's files with the test files left out; None: the rules over tests are not
    checked."""
    texts: Mapping[str, str] | None = None
    """The text of each kept file a `Source` names; None: quotes are not checked."""
    rendered: Mapping[str, RenderedView | str] | None = None
    writable: tuple[str, ...] | None = None
    """The turn's writable patterns; None in the final checks."""
    published: ModelFacts | None = None
    """The facts of the run's last published version, for a turn that keeps it; None: not
    checked."""
    keeps: frozenset[ElementKind] | None = None
    """The kinds a turn that keeps what was published may add; None: not checked."""
    crossings: tuple[PartCrossings, ...] | None = None
    """The parts whose crossings must be answered; None: not checked."""
    separations: tuple[Separations, ...] | None = None
    """The parts whose pairs need a reason why they are separate pieces; None: not checked."""
    specifications: SpecInputs | None = None
    """The parts' TLA+ specifications, what the checker read of them and what its runs gave; None:
    not checked."""
    documents: tuple[SysmlDocument, ...] = ()
    """The model text, also available when syntax errors prevent reading facts."""
    stated_open: tuple[tuple[str, str], ...] = ()
    """The `(code, place)` of each obligation a record of the model states open, one a statement
    (`owed.stated_places`, which keeps only codes a record's stage may leave open): each opens
    one problem of these checks at its place (`owed.without_stated`, `mtk-dq6.55`)."""
    ways: tuple[PartWays, ...] | None = None
    """What the code says of the parts' ways in and their exits (`owed_ways.part_ways`), held from
    the behavior duty on; None: not checked."""
    graph: CodeGraph | None = None
    """The frozen code graph carrying AST-extracted test observations (`node.observations`);
    None: observation-based case and quote checks are not run."""
    ids_removable: AbstractSet[str] = frozenset()
    """Ids of elements living in exempted files during a drifted run that may be removed without
    reporting `id-removed`."""
    exempt_files: AbstractSet[str] = frozenset()
    """Model files exempted from `kept_problems` during a drifted run."""
    exempt_elements: AbstractSet[str] | None = None
    """Qualified names exempted from `kept_problems` during a drifted pass (`None` uses file
    exemption instead)."""


def _views(facts: ModelFacts, rendered: Mapping[str, RenderedView | str]) -> list[Problem]:
    found: list[Problem] = []
    for element in facts.elements:
        if element.kind != "view":
            continue
        name = element.qualified_name
        result = rendered.get(name, "No rendering was supplied.")
        if isinstance(result, str):
            found.append(Problem("view-unrendered", name, f"The view did not render: {result}"))
        elif not result.nodes and not result.rows:
            found.append(Problem("view-empty", name, "The rendered view has no node and no row."))
    return found


def _libraries(facts: ModelFacts, held: frozenset[str]) -> list[Problem]:
    """A library no pass may import is refused in every pass. A library of a pass's duty
    (`Actions`, the view libraries, the specifications' library) is refused before that duty
    holds; with no duty held the caller did not say, so none is refused for its pass (R34)."""
    allowed = ", ".join(sorted(ALLOWED_LIBRARIES))
    refused = set(facts.libraries - ALLOWED_LIBRARIES - VIEW_LIBRARIES - _spec_libraries(held))
    when: dict[str, str] = {}
    if held and "behavior" not in held:
        when["Actions"] = "behavior"
    if held and "views" not in held:
        when.update({library: "views" for library in VIEW_LIBRARIES})
    problems = [
        Problem(
            "library-not-allowed",
            library,
            f"{library} is not an allowed library: remove the import, or use one of {allowed} "
            "or a package of this model.",
        )
        for library in sorted(refused)
    ]
    problems.extend(
        Problem(
            "library-not-allowed",
            library,
            f"{library} is not allowed before the {duty} pass: remove the import.",
        )
        for library, duty in sorted(when.items())
        if library in facts.libraries
    )
    names = ALLOWED_LIBRARIES | VIEW_LIBRARIES | SPEC_LIBRARIES
    problems.extend(
        Problem(
            "package-named-as-library",
            element.qualified_name,
            f"The package {element.qualified_name} is named as a library: a name of a library "
            "makes the model's own package hide it. Give the package another name.",
        )
        for element in facts.elements
        if element.kind == "package" and element.qualified_name in names
    )
    return problems


def _spec_libraries(held: frozenset[str]) -> frozenset[str]:
    return SPEC_LIBRARIES if not held or "specification" in held else frozenset()


def _patterns(facts: ModelFacts, kept: frozenset[str]) -> list[Problem]:
    found: list[Problem] = []
    for element in facts.elements:
        for pattern in (*element.realizations, *element.unassigned):
            try:
                matches = matched(pattern, kept)
            except PatternError as error:
                found.append(Problem("pattern-invalid", element.qualified_name, str(error)))
                continue
            if not matches and pattern in element.realizations:
                found.append(
                    Problem(
                        "pattern-matches-nothing",
                        element.qualified_name,
                        f"The realization pattern {pattern!r} matches no file the index kept: "
                        "fix it or remove it.",
                    )
                )
    return found


_DOCUMENTED: tuple[ElementKind, ...] = (
    "part def",
    "port def",
    "action def",
    "verification def",
    "use case def",
    "requirement def",
)


def _docs(facts: ModelFacts) -> list[Problem]:
    return [
        Problem(
            "doc-missing",
            element.qualified_name,
            f"The {element.kind} {element.qualified_name} has no doc: add a `doc /* ... */` "
            "that says what it is.",
        )
        for element in facts.elements
        if element.kind in _DOCUMENTED and not element.doc
    ]


def _ids(
    facts: ModelFacts,
    ids_before: Mapping[str, str],
    ids_removable: AbstractSet[str] = frozenset(),
) -> list[Problem]:
    """The ids against the run's last published version: one that was there is still on an
    element (`id-removed`, unless listed in `ids_removable`), an element carries one only if MAGE
    gave it (`id-written`), and an id stays on its element or follows it by a rename (`id-moved`:
    it is on another element while the element that had it is still there under its name). A
    scaffold writes no id and keeps every annotation as it is, so what code adds is neither written
    nor moved."""
    names = {e.qualified_name for e in facts.elements}
    carried = {e.element_id for e in facts.elements}
    found = [
        Problem(
            "id-removed",
            element_id,
            f"The id {element_id} was in the model and is gone: put back the element that had "
            "it, with its @IdentityMetadata::ElementId unchanged.",
        )
        for element_id in sorted(ids_before.keys() - carried - ids_removable)
    ]
    for element in facts.elements:
        element_id = element.element_id
        if element_id is None:
            continue
        had = ids_before.get(element_id)
        if had is None:
            found.append(
                Problem(
                    "id-written",
                    element_id,
                    f"The {element.kind} {element.qualified_name} carries the id {element_id}, "
                    "which MAGE did not give it: remove its @IdentityMetadata::ElementId "
                    "annotation. MAGE adds ids itself, after each pass.",
                )
            )
        elif had != element.qualified_name and had in names:
            found.append(
                Problem(
                    "id-moved",
                    element_id,
                    f"The id {element_id} belongs to {had}, which is still in the model, and is "
                    f"now on {element.qualified_name}: put the annotation back on {had} and "
                    f"remove it from {element.qualified_name}. An element that is renamed "
                    "keeps its id.",
                )
            )
    return found


def _files_of(patterns: Iterable[str], files: frozenset[str]) -> frozenset[str]:
    """The files the patterns match; a pattern `pattern-invalid` reports matches nothing here."""
    found = frozenset[str]()
    for pattern in patterns:
        try:
            found |= matched(pattern, files)
        except PatternError:
            continue
    return found


def _not_covered(files: Iterable[str], within: str | None = None) -> list[Problem]:
    scope = f" of {within}" if within else ""
    return [
        Problem(
            "not-covered",
            file,
            f"No element{scope} realizes {file} and none lists it as unassigned: add it to a "
            "realization pattern, or to an @Mage::Unassigned entry.",
        )
        for file in sorted(files)
    ]


def _covered(facts: ModelFacts, code: frozenset[str]) -> list[Problem]:
    accounted = _files_of(
        (p for e in facts.elements for p in (*e.realizations, *e.unassigned)), code
    )
    return _not_covered(code - accounted)


@dataclass(frozen=True)
class _Part:
    """A part, as far as the model's facts tell.

    The facts do not say which `part def` a part usage is typed by, so a piece is read from where
    it lives: a `part def` handed to an agent of its own, or one declared in the part's own
    document (a small piece the part's agent models in place).
    """

    definition: ModelElement
    pieces: tuple[ModelElement, ...]
    own: tuple[ModelElement, ...]  # the part's other elements: its own definitions


def _missing(name: str, role: str) -> Problem:
    return Problem(
        "invalid",
        name,
        f"The model has no `part def` named {name}, the {role} under check: write it, or "
        "correct the name.",
    )


def _part_of(given: CheckInput, facts: ModelFacts, name: str) -> tuple[_Part | None, list[Problem]]:
    by_name = {e.qualified_name: e for e in facts.elements if e.kind == "part def"}
    definition = by_name.get(name)
    if definition is None:
        return None, [_missing(name, "part")]
    pieces = {
        e.qualified_name: e
        for e in by_name.values()
        if e.document == definition.document and e is not definition
    }
    missing = [_missing(n, "piece") for n in sorted(given.own_agent_pieces - by_name.keys())]
    pieces.update({n: by_name[n] for n in given.own_agent_pieces if n in by_name})
    own = tuple(
        e
        for e in facts.elements
        if e.document == definition.document
        and e is not definition
        and e.qualified_name not in pieces
    )
    return _Part(definition, tuple(pieces.values()), own), missing


def _covered_in_part(part: _Part, code: frozenset[str]) -> list[Problem]:
    if not part.pieces:
        return []  # the part's own definition is the whole of it
    scope = _files_of(part.definition.realizations, code)
    realized = (*part.pieces, *part.own)
    accounted = _files_of((p for e in realized for p in e.realizations), scope)
    accounted |= _files_of((p for e in (part.definition, *realized) for p in e.unassigned), scope)
    return _not_covered(scope - accounted, part.definition.qualified_name)


def _within_part(part: _Part, kept: frozenset[str]) -> list[Problem]:
    inside = _files_of(part.definition.realizations, kept)
    found: list[Problem] = []
    for piece in part.pieces:
        outside = sorted(_files_of(piece.realizations, kept) - inside)
        if outside:
            found.append(
                Problem(
                    "piece-outside-its-part",
                    piece.qualified_name,
                    f"{piece.qualified_name} realizes files outside "
                    f"{part.definition.qualified_name}, for example {outside[0]}: narrow its "
                    "patterns to the part's files.",
                )
            )
    return found


def _smaller(part: _Part, given: CheckInput) -> list[Problem]:
    """Spec 11.2: an own-agent piece matches a strict subset of its part's code files."""
    whole = _files_of(part.definition.realizations, given.code)
    found: list[Problem] = []
    for piece in part.pieces:
        if piece.qualified_name not in given.own_agent_pieces:
            continue
        # files outside the part are `piece-outside-its-part`'s to report
        within = _files_of(piece.realizations, given.code) & whole
        if len(whole) <= 1:
            reason = (
                f"{part.definition.qualified_name} has a single code file, so no piece of it can "
                "have an agent of its own: model the piece in the part's own file."
            )
        elif within == whole:
            reason = (
                f"{piece.qualified_name} matches all of {part.definition.qualified_name}'s code "
                "files, so a piece with an agent of its own would hand the same work down: narrow "
                "its patterns, or model it in the part's own file."
            )
        else:
            continue
        found.append(Problem("piece-not-smaller", piece.qualified_name, reason))
    return found


def _misplaced(model_files: frozenset[str]) -> list[Problem]:
    """Where a model's files lie: the system's own file at the top and every other file in its
    folder, `<System>.sysml` and `<System>/...`. The system's file is the only top file, or of
    several the only one named after a folder at the top. While it cannot be told (several top
    files and none or more than one named after a folder) every top file is reported and the
    folders are not judged. A model with folders and no top file lacks its system's file."""
    files = sorted(model_files - {MAGE_FILE})
    top = [f for f in files if "/" not in f]
    folders = sorted({f.split("/", 1)[0] for f in files if "/" in f})
    if not top:
        return _no_system_file(files, folders)
    named = [f for f in top if f.removesuffix(".sysml") in folders]
    system = top[0] if len(top) == 1 else named[0] if len(named) == 1 else None
    found = [
        Problem(
            "file-misplaced",
            file,
            f"A model has one file at its top, the system's own: if {file} is not it, move it to "
            f"`<System>/{file}`, where <System> is the system's name.",
        )
        for file in top
        if file != system
    ]
    if system is not None:
        folder = system.removesuffix(".sysml")
        found.extend(
            Problem(
                "file-misplaced",
                file,
                f"{file} lies outside {folder}/, the system's folder, where every model file but "
                f"{system} lies: move it to `{folder}/{file.split('/', 1)[1]}`.",
            )
            for file in files
            if "/" in file and not file.startswith(f"{folder}/")
        )
    return found


def _no_system_file(files: list[str], folders: list[str]) -> list[Problem]:
    """The files all lie in folders and the model has none at its top: the system's file is
    missing. Nothing is reported for a model with no file yet."""
    if not files:
        return []
    file = f"`{folders[0]}.sysml`" if len(folders) == 1 else "`<System>.sysml`"
    gloss = "" if len(folders) == 1 else ", where <System> is the system's name"
    return [
        Problem(
            "file-misplaced",
            files[0],
            f"The model has no file at its top: write the system's own file there, {file}{gloss}.",
        )
    ]


def _planned(facts: ModelFacts) -> list[Problem]:
    """Check `@Mage::Planned` elements for mutual exclusion with `@Mage::Realization` /
    `@Mage::WayIn` (allowing `@Mage::Source`) and valid non-empty `target`/`reason` fields."""
    way_in_owners = {tie.owner for tie in facts.way_ins}
    found: list[Problem] = []
    for element in facts.elements:
        if not element.planned:
            continue
        name = element.qualified_name
        conflicts: list[str] = []
        if element.realizations:
            conflicts.append("@Mage::Realization")
        if name in way_in_owners:
            conflicts.append("@Mage::WayIn")
        if conflicts:
            joined = " and ".join(conflicts)
            found.append(
                Problem(
                    "planned-already-realized",
                    name,
                    f"{name} carries both @Mage::Planned and {joined}: remove @Mage::Planned "
                    "once implemented, or remove the realization tie while planned.",
                )
            )
        for item in element.planned:
            target = item.target.strip()
            reason = item.reason.strip()
            missing = [
                field_name
                for field_name, value in (("target", target), ("reason", reason))
                if not value
            ]
            if missing:
                found.append(
                    Problem(
                        "statement-unread",
                        name,
                        f"@Mage::Planned on {name} leaves {' and '.join(missing)} empty: "
                        "provide both a relative `target` path and a non-empty `reason`.",
                    )
                )
                continue
            try:
                matched(target, ())
            except PatternError as error:
                found.append(Problem("pattern-invalid", name, str(error)))
    return found


def exact_checks(given: CheckInput) -> tuple[Problem, ...]:
    found = [
        Problem("invalid", f"{p.path}:{p.line}", p.message, also=p.first_path)
        for p in given.problems
    ]
    found.extend(name_problems(given.documents, given.facts))
    if given.facts is None and not found:
        found.append(
            Problem("invalid", "model", "The model is invalid and OpenSysML named no problem.")
        )
    found.extend(_misplaced(given.model_files))
    if given.facts is not None:
        found.extend(_libraries(given.facts, given.held))
        found.extend(kind_problems(given.facts, given.held))
        found.extend(_patterns(given.facts, given.kept))
        found.extend(_planned(given.facts))
        found.extend(link_problems(given.facts, given.kept, given.tests))
        found.extend(_docs(given.facts))
        found.extend(word_problems(given.facts))
        found.extend(_ids(given.facts, given.ids_before, ids_removable=given.ids_removable))
        found.extend(layout_problems(given.facts, given.model_files, given.part))
        if given.part is None:
            found.extend(_covered(given.facts, given.code - given.tests))
        else:
            part, missing = _part_of(given, given.facts, given.part)
            found.extend(missing)
            if part is not None:
                found.extend(_covered_in_part(part, given.code - given.tests))
                found.extend(_within_part(part, given.kept))
                found.extend(_smaller(part, given))
        found.extend(connection_problems(given.facts))
        found.extend(port_problems(given.facts, published=given.published))
        found.extend(import_problems(given.facts))
        found.extend(step_problems(given.facts, published=given.published, held=given.held))
        found.extend(perform_problems(given.facts, published=given.published))
        found.extend(part_name_problems(given.facts, published=given.published))
        if given.separations is not None:
            found.extend(separation_problems(given.facts, given.separations))
        if given.pairs is not None:
            found.extend(tie_problems(given.facts, given.pairs))
        found.extend(piece_problems(given.facts, given.model_files, given.part, given.writable))
        if given.crossings is not None:
            found.extend(crossing_problems(given.facts, given.crossings))
        if given.ways is not None and holds_ways(given.held):
            found.extend(owed_way_problems(given.facts, given.ways, given.part))
        found.extend(
            case_problems(
                given.facts,
                model_files=given.model_files,
                kept=given.kept,
                code=given.code,
                tests=given.tests,
                part=given.part,
                held=given.held,
                test_reach=given.test_reach,
                texts=given.texts,
                specifications=given.specifications,
                graph=given.graph,
            )
        )
        found.extend(way_problems(given.facts, given.model_files, given.held))
        if given.rendered is not None:
            found.extend(_views(given.facts, given.rendered))
        if given.published is not None and given.keeps is not None:
            found.extend(
                kept_problems(
                    given.published,
                    given.facts,
                    given.keeps,
                    given.model_files,
                    exempt_files=given.exempt_files,
                    exempt_elements=given.exempt_elements,
                )
            )
        if given.specifications is not None:
            stray = fills_not_generated(given.facts, given.specifications, given.held)
            found.extend(stray)
            specs = checked_parts(given.specifications, stray)
            found.extend(spec_problems(specs, given.facts, given.tests, given.held))
            fills = {f.path: f for spec in specs.parts for f in spec.files}
            found.extend(fill_word_problems(fills.values()))
        found.extend(
            fills_owed(given.facts, given.specifications, given.model_files, given.held, given.part)
        )
    found = sorted(found, key=lambda p: (p.code, p.where, p.message))
    return tuple(without_stated(found, given.stated_open))
