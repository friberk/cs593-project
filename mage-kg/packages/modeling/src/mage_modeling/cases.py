"""MAGE's exact checks over verification cases, use cases and cited requirements (requirements
and views design, sections 4.2 to 4.5), and whose a test file is.

An observed statement is held to the code graph by a rule (a verification case to the relations
of its test files, a `satisfy` to the subject of the case that verifies it), and a stated one to
its citation (a requirement to the words it quotes). Pure functions over the model's facts, the
frozen index and what the runner read for them; nothing here does IO.
"""

from collections.abc import Iterable, Mapping, Sequence

from mage_core.index.graph import CodeGraph
from mage_core.sysml import Case, ElementKind, ModelElement, ModelFacts

from mage_modeling.documents import is_document
from mage_modeling.library import MAGE_FILE
from mage_modeling.observations import Observation, all_observations, file_observations
from mage_modeling.patterns import PatternError, matched
from mage_modeling.problems import Problem
from mage_modeling.specs import SpecInputs
from mage_modeling.specs.compose import leaves_under
from mage_modeling.specs.compose import left_out as compose_left_out

VERIFICATION = "verification"
"""The duty that every test file has a verification case or a statement, once it holds."""
REQUIREMENTS = "requirements"
"""The duty that every way in has a use case or a statement, once it holds."""
VERDICTS = "verdicts"
"""The duty that every way in a part performs is covered by a specification or left out by a
statement, once it holds: the computed `verdicts` pass writes the marks and the statements, so it
is held from that pass on, not from the specification pass whose agent cannot write them."""

_SUFFIX = ".sysml"
_VERIFICATION_FILE = "Verification.sysml"
_REQUIREMENTS_FILE = "Requirements.sysml"
_VIEWS_FILE = "Views.sysml"
_SPECIFICATIONS_FILE = "Specifications.sysml"
_REQUIREMENTS_KINDS: frozenset[ElementKind] = frozenset(
    {"requirement def", "requirement", "use case def"}
)
_VIEWS_KINDS: frozenset[ElementKind] = frozenset({"viewpoint def", "view def", "view"})
_PROPERTY_KINDS: frozenset[ElementKind] = frozenset({"requirement def", "requirement"})
"""The requirements a specification's file may hold, beside the cases that attach it."""
_MAX_DOCUMENTS = 200
"""The most documents the requirements turn is given (`evidence.MAX_DOCUMENTS`)."""


def system_of(model_files: Iterable[str]) -> str | None:
    """The system's name: the stem of the model's one file at its top, MAGE's library aside;
    None while the model has none, or more than one."""
    top = [file for file in model_files if "/" not in file and file != MAGE_FILE]
    return top[0].removesuffix(_SUFFIX) if len(top) == 1 else None


def parts_of_their_own(facts: ModelFacts) -> tuple[str, ...]:
    """The part definitions that have a file of their own below the system's: `<Name>::<Name>`
    declared in `<...>/<Name>.sysml`, sorted. Only such a part has a turn in a pass over every
    part, so only such a part can own a test file; the system, at the top, is none of them."""
    return tuple(
        sorted(
            element.qualified_name
            for element in facts.elements
            if element.kind == "part def" and "/" in element.document and _is_own(element)
        )
    )


def _is_own(element: ModelElement) -> bool:
    name = element.document.removesuffix(_SUFFIX).rsplit("/", 1)[-1]
    return element.qualified_name == f"{name}::{name}"


def _files_of(
    facts: ModelFacts, definition: str, code: frozenset[str], *, system: str | None
) -> frozenset[str]:
    """The files of `code` the definition's realization patterns match; the system's own
    definition holds every one. A malformed pattern matches nothing here."""
    if system is not None and definition == f"{system}::{system}":
        return code
    found = frozenset[str]()
    for element in facts.elements:
        if element.qualified_name == definition:
            found |= _matched(element.realizations, code)
    return found


def _matched(patterns: Iterable[str], files: frozenset[str]) -> frozenset[str]:
    found = frozenset[str]()
    for pattern in patterns:
        try:
            found |= matched(pattern, files)
        except PatternError:  # `pattern-invalid` reports it
            continue
    return found


def whose_test(reach: Mapping[str, int], files: Mapping[str, frozenset[str]]) -> str | None:
    """The part a test file belongs to (spec 4.2), of the parts of `files` (each with its code
    files, test files left out): the one the test file has the most relations with (`reach`),
    then the one with fewer files (the deeper one), then the first by name; None, the root, when
    it reaches none of them."""
    reached = [(-reach.get(part, 0), len(held), part) for part, held in files.items()]
    reached = [entry for entry in reached if entry[0] < 0]
    return min(reached)[2] if reached else None


def part_files(
    facts: ModelFacts, model_files: Iterable[str], code: frozenset[str], tests: frozenset[str]
) -> dict[str, frozenset[str]]:
    """The parts that can own a test file (`parts_of_their_own`), each with its code files, the
    test files left out; a part with none is left out, since it owns none."""
    return _with_files(facts, parts_of_their_own(facts), model_files, code - tests)


def reach_groups(
    facts: ModelFacts, model_files: Iterable[str], code: frozenset[str], tests: frozenset[str]
) -> dict[str, frozenset[str]]:
    """What the reach of each test file is counted against (`CheckInput.test_reach`): the parts
    of `part_files` with the pieces declared in place in each one's file, the system's
    definition when a case lies in the system's verification file, and every verification
    case's subject, each with its code files, the test files left out."""
    system = system_of(model_files)
    own = parts_of_their_own(facts)
    pieces = (piece for part in own for piece in _in_place(facts, part))
    cases = _verification_cases(facts)
    candidates = (c for case in cases for c in _candidates(facts, case, system))
    subjects = (case.subject for case in cases if case.subject)
    named = sorted({*own, *pieces, *candidates, *subjects})
    return _with_files(facts, named, model_files, code - tests)


def _in_place(facts: ModelFacts, part: str) -> tuple[str, ...]:
    """The part definitions declared in place in the file of `part`, a part of its own: its
    pieces with no file of their own, sorted."""
    defs = [e for e in facts.elements if e.kind == "part def"]
    files = {e.document for e in defs if e.qualified_name == part}
    return tuple(
        sorted(e.qualified_name for e in defs if e.document in files and e.qualified_name != part)
    )


def _candidates(facts: ModelFacts, case: Case, system: str | None) -> tuple[str, ...]:
    """The definitions a verification case's subject may be, by the file it lies in: in
    `<System>/<System>Verification.sysml`, the system's definition; in
    `<System>/<Part>Verification.sysml`, `<Part>::<Part>` and the pieces declared in place in its
    file. None for a case elsewhere (`element-misplaced`) or of a part the model does not hold."""
    if system is None or not is_verification_file(case.document, system):
        return ()
    name = case.document.removeprefix(f"{system}/").removesuffix(_VERIFICATION_FILE)
    if name == system:
        return (f"{system}::{system}",)
    part = f"{name}::{name}"
    if part not in parts_of_their_own(facts):
        return ()
    return tuple(sorted({part, *_in_place(facts, part)}))


def _with_files(
    facts: ModelFacts, definitions: Iterable[str], model_files: Iterable[str], code: frozenset[str]
) -> dict[str, frozenset[str]]:
    system = system_of(model_files)
    found = {d: _files_of(facts, d, code, system=system) for d in definitions}
    return {definition: files for definition, files in found.items() if files}


def reach_needed(facts: ModelFacts, held: frozenset[str]) -> bool:
    """Whether the rules over tests could report anything: the model has a verification case,
    or the duty of verification holds. Without it the reach of the tests need not be read."""
    return VERIFICATION in held or bool(_verification_cases(facts))


def cited_files(facts: ModelFacts, kept: frozenset[str]) -> frozenset[str]:
    """The kept files the `Source`s of the requirement definitions and the verification cases
    name, and the files each verification case realizes, whose observations it may cite: the
    files whose texts the quotes are held to (`CheckInput.texts`), and the only ones the runner
    reads."""
    named = {
        source.path.strip()
        for element in facts.elements
        if element.kind in ("requirement def", "verification def")
        for source in element.sources
    }
    realized = {
        path
        for element in facts.elements
        if element.kind == "verification def"
        for path in _matched(element.realizations, kept)
    }
    return frozenset((named & kept) | realized)


def case_problems(
    facts: ModelFacts,
    *,
    model_files: frozenset[str],
    kept: frozenset[str],
    code: frozenset[str],
    tests: frozenset[str],
    part: str | None,
    held: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]] | None,
    texts: Mapping[str, str] | None,
    specifications: SpecInputs | None = None,
    graph: CodeGraph | None = None,
) -> list[Problem]:
    """The problems of step 5's rules, in no order: `exact_checks` sorts them with the rest.

    `part` is the part whose own turn this is (None: the whole model); `held` the duties that
    hold; `test_reach`, `texts`, `specifications` and `graph` as `CheckInput` has them."""
    system = system_of(model_files)
    untested = code - tests
    documents = _documents(kept, code, model_files)
    found = [*_misplaced(facts, system), *_outside(facts, system)]
    found += _sources(
        facts,
        kept,
        untested,
        tests,
        model_files,
        texts,
        property_definitions(facts, specifications),
        graph,
    )
    if graph is not None:
        found += _case_citations(facts, tests, graph)
    found += _unbacked_satisfactions(facts, untested, system)
    found += _unneeded(facts, tests, documents)
    found += _not_specified(facts, held, specifications)
    found += [*_use_case_forms(facts, system), *_requirement_forms(facts)]
    found += [*_untyped_actors(facts), *_early(facts, held), *_by_definition(facts)]
    if test_reach is not None:
        found += _unbacked_cases(facts, tests, test_reach, model_files, code)
        found += _unneeded_unseen(facts, tests, test_reach)
        if VERIFICATION in held:
            parts = part_files(facts, model_files, code, tests)
            found += _untied(facts, tests, part, test_reach, parts)
            found += _twice(facts, tests, part, test_reach, parts)
    if REQUIREMENTS in held:
        if graph is not None:
            found += _uncited_observations(facts, tests, graph)
        found += _uncovered(facts)
        found += _unverified(facts, tests)
        found += _requirement_usages(facts, system)
        found += _unaccounted_documents(facts, documents)
    return found


# Where each element of steps 5 and 6 lies


def _misplaced(facts: ModelFacts, system: str | None) -> list[Problem]:
    if system is None:  # `file-misplaced` reports the model's top
        return []
    found: list[Problem] = []
    for element in facts.elements:
        place = belongs_in(element.kind, element.document, system)
        if place is None:
            continue
        found.append(
            Problem(
                "element-misplaced",
                element.qualified_name,
                f"The {element.kind} {element.qualified_name} is declared in {element.document}, "
                f"and it belongs in {place}: move it there.",
            )
        )
    return found


def belongs_in(kind: ElementKind, document: str, system: str) -> str | None:
    """Where an element of steps 5 and 6 belongs, as a phrase naming the file, when `document` is
    not that file (`element-misplaced`); None for an element in its place and for a kind with no
    file of its own."""
    specifications = f"{system}/{_SPECIFICATIONS_FILE}"
    if kind == "verification def":
        if is_verification_file(document, system) or document == specifications:
            return None
        return f"`{system}/<Part>{_VERIFICATION_FILE}`, the file of the part whose tests it holds"
    if kind in _REQUIREMENTS_KINDS:
        if document == f"{system}/{_REQUIREMENTS_FILE}" or (
            kind in _PROPERTY_KINDS and document == specifications
        ):
            return None
        return f"`{system}/{_REQUIREMENTS_FILE}`, with every requirement and use case"
    if kind in _VIEWS_KINDS:
        if document == f"{system}/{_VIEWS_FILE}":
            return None
        return f"`{system}/{_VIEWS_FILE}`, with every viewpoint and view"
    return None


def is_step_file(document: str, system: str) -> bool:
    """Whether `document` is a file of steps 5 and 6 in the system's folder:
    `<System>/<Part>Verification.sysml`, `<System>/Requirements.sysml` or
    `<System>/Views.sysml`, and `<System>/Specifications.sysml`, the attachment of the parts'
    specifications. Such a file holds no part, so it is no piece of the system."""
    return is_verification_file(document, system) or document in (
        f"{system}/{_REQUIREMENTS_FILE}",
        f"{system}/{_VIEWS_FILE}",
        f"{system}/{_SPECIFICATIONS_FILE}",
    )


def is_verification_file(document: str, system: str) -> bool:
    """Whether `document` is `<System>/<Part>Verification.sysml`, for some name `<Part>`."""
    name = document.removeprefix(f"{system}/")
    return (
        name != document
        and "/" not in name
        and name.endswith(_VERIFICATION_FILE)
        and name != _VERIFICATION_FILE
    )


# The cases


def _verification_cases(facts: ModelFacts) -> list[Case]:
    return [case for case in facts.cases if case.kind == "verification"]


def _realizations(facts: ModelFacts, qualified_name: str) -> tuple[str, ...]:
    return tuple(
        pattern
        for element in facts.elements
        if element.qualified_name == qualified_name
        for pattern in element.realizations
    )


def _unbacked_cases(
    facts: ModelFacts,
    tests: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]],
    model_files: frozenset[str],
    code: frozenset[str],
) -> list[Problem]:
    found: list[Problem] = []
    for case in _verification_cases(facts):
        if _specified(facts, case):  # a specification backs it, not a test file
            continue
        found += _subject_problem(facts, case, tests, test_reach, model_files, code)
        name = case.qualified_name
        realized = _matched(_realizations(facts, name), tests)
        if case.subject is None:
            found.append(
                Problem(
                    "verification-unbacked",
                    name,
                    f"The verification case {name} has no subject: give it one, typed by the "
                    "part its tests check (`subject <name> : <Part>::<Part>;`).",
                )
            )
        if not realized:
            found.append(
                Problem(
                    "verification-unbacked",
                    name,
                    f"The verification case {name} realizes no test file: name the test files "
                    "it holds in its @Mage::Realization patterns, each a file the index marks as "
                    "a test.",
                )
            )
        if case.subject is None:
            continue
        blind = unseen_tests(facts, case, tests, test_reach)
        for test in sorted(realized):
            if test_reach.get(test, {}).get(case.subject, 0) > 0:
                continue
            if test in blind:
                if not _says_why_unseen(case):
                    found.append(_unseen_problem(case, test))
                continue
            found.append(
                Problem(
                    "verification-unbacked",
                    name,
                    f"The code graph has no relation between {test}, a test file of {name}, and "
                    f"the code files of its subject's definition {case.subject} (test files left "
                    "out): type the subject by the part the test reaches, or move the test file "
                    "to the verification case of that part.",
                )
            )
    return found


def unseen_tests(
    facts: ModelFacts,
    case: Case,
    tests: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]],
) -> frozenset[str]:
    """The test files a case of the system's own realizes that the code graph relates to no code
    at all: no relation with the system's definition, which holds every code file (test files
    left out). Such a file reaches no part, so it is the system's, and nothing in the graph can
    back its case: a test that asserts a response through a framework's dispatch, which the graph
    does not see. Empty for a case that is not the system's: in `<System>/<System>Verification
    .sysml`, with the system's definition as its subject."""
    system = case.document.split("/", 1)[0]
    own = f"{system}::{system}"
    if case.document != f"{system}/{system}{_VERIFICATION_FILE}" or case.subject != own:
        return frozenset()
    realized = _matched(_realizations(facts, case.qualified_name), tests)
    return frozenset(t for t in realized if test_reach.get(t, {}).get(own, 0) == 0)


def _says_why_unseen(case: Case) -> bool:
    return bool((case.not_in_graph or "").strip())


def _unseen_problem(case: Case, test: str) -> Problem:
    name = case.qualified_name
    return Problem(
        "verification-unbacked",
        name,
        f"The code graph relates {test}, a test file of {name}, to no code at all (test files "
        "left out), so it reaches no part and the graph backs no case of it. If the test asserts "
        "something of the system (a response through a framework's dispatch, which the graph "
        f"does not see), keep it in {name} and say in the case why the graph does not see what "
        'it checks: @Mage::NotInGraph { reason = "..."; }. If it asserts nothing, take it out '
        f'of the case and state it: @Mage::NotVerifying {{ path = "{test}"; reason = "..."; }}.',
    )


def _unneeded_unseen(
    facts: ModelFacts,
    tests: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]],
) -> list[Problem]:
    """`statement-unneeded` for a `@Mage::NotInGraph` in a verification case that it backs no
    test file of: only a case of the system's own, for a test file the graph relates to no code,
    may say it."""
    found: list[Problem] = []
    for case in _verification_cases(facts):
        if case.not_in_graph is None or unseen_tests(facts, case, tests, test_reach):
            continue
        name = case.qualified_name
        found.append(
            Problem(
                "statement-unneeded",
                name,
                f"The @Mage::NotInGraph in {name} backs none of its test files: it says why the "
                "graph does not see a test only in the system's case, for a test file the graph "
                "relates to no code, and every test file of this case reaches the code of its "
                "subject or is no test of the system's. Remove the statement.",
            )
        )
    return found


def _subject_problem(
    facts: ModelFacts,
    case: Case,
    tests: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]],
    model_files: frozenset[str],
    code: frozenset[str],
) -> list[Problem]:
    """`subject-not-reached-most`: the subject a case's tests reach most (`whose_test` over the
    case's candidates, with the summed reach of its test files) is the one it must have. Nothing
    for a case with no subject, no candidate, or tests that reach no candidate
    (`verification-unbacked` reports those)."""
    candidates = _candidates(facts, case, system_of(model_files))
    if case.subject is None or not candidates:
        return []
    realized = _matched(_realizations(facts, case.qualified_name), tests)
    reach: dict[str, int] = {}
    for test in realized:
        for definition, count in test_reach.get(test, {}).items():
            reach[definition] = reach.get(definition, 0) + count
    files = _with_files(facts, candidates, model_files, code - tests)
    expected = whose_test(reach, files)
    if expected is None or expected == case.subject:
        return []
    name, subject = case.qualified_name, case.subject
    if subject not in candidates:
        message = (
            f"The subject of {name} is typed by {subject}, and the subject is your part, a piece "
            "modelled in place in its file, or the system at the system: here "
            f"{_or(candidates)}. Its tests reach {expected} most: type the subject by {expected}."
        )
    else:
        message = (
            f"The tests of {name} reach {expected} most: {reach.get(expected, 0)} relations with "
            f"{_its_files(files.get(expected, frozenset()))}, and {subject} "
            f"{reach.get(subject, 0)} with its {len(files.get(subject, frozenset()))} (the most "
            f"relations, then the fewest files): type the subject by {expected}."
        )
    return [Problem("subject-not-reached-most", name, message)]


def _or(names: tuple[str, ...]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def _its_files(files: frozenset[str]) -> str:
    return f"its {len(files)} code file{'' if len(files) == 1 else 's'}"


def _realizing(facts: ModelFacts, tests: frozenset[str]) -> dict[str, list[Case]]:
    """Each test file of `tests` with the verification cases that realize it, by name."""
    realizing: dict[str, list[Case]] = {}
    for case in sorted(_verification_cases(facts), key=lambda c: c.qualified_name):
        for test in sorted(_matched(_realizations(facts, case.qualified_name), tests)):
            realizing.setdefault(test, []).append(case)
    return realizing


def _stated(facts: ModelFacts) -> set[str]:
    """The test files a `@Mage::NotVerifying` names with a reason."""
    return {s.path.strip() for s in facts.not_verifying if s.reason.strip()}


def _owned_tests(
    tests: frozenset[str],
    part: str | None,
    test_reach: Mapping[str, Mapping[str, int]],
    parts: Mapping[str, frozenset[str]],
) -> frozenset[str]:
    """The test files `part`'s own turn answers for (all of them in the whole model's)."""
    if part is None:
        return tests
    return frozenset(t for t in tests if whose_test(test_reach.get(t, {}), parts) == part)


def _untied(
    facts: ModelFacts,
    tests: frozenset[str],
    part: str | None,
    test_reach: Mapping[str, Mapping[str, int]],
    parts: Mapping[str, frozenset[str]],
) -> list[Problem]:
    answered = _realizing(facts, tests).keys() | _stated(facts)
    owned = _owned_tests(tests, part, test_reach, parts)
    return [
        Problem(
            "test-untied",
            test,
            f"No verification case realizes the test file {test}, and no @Mage::NotVerifying "
            "names it with a reason: add it to the @Mage::Realization of the verification case "
            "of what it checks, or state why it verifies nothing: @Mage::NotVerifying "
            f'{{ path = "{test}"; reason = "..."; }}',
        )
        for test in sorted(owned - answered)
    ]


def _twice(
    facts: ModelFacts,
    tests: frozenset[str],
    part: str | None,
    test_reach: Mapping[str, Mapping[str, int]],
    parts: Mapping[str, frozenset[str]],
) -> list[Problem]:
    realizing, stated = _realizing(facts, tests), _stated(facts)
    found: list[Problem] = []
    for test in sorted(_owned_tests(tests, part, test_reach, parts)):
        answers = [c.qualified_name for c in realizing.get(test, [])]
        if test in stated:
            answers.append("a @Mage::NotVerifying")
        if len(answers) < 2:
            continue
        found.append(
            Problem(
                "test-answered-twice",
                test,
                f"The test file {test} is answered {len(answers)} times, by "
                f"{', '.join(answers)}, and a test file ends in one place: keep it in one "
                "verification case, or state it with a @Mage::NotVerifying, never both.",
            )
        )
    return found


def _action_definitions(facts: ModelFacts) -> list[str]:
    return sorted({e.qualified_name for e in facts.elements if e.kind == "action def"})


def _uncovered(facts: ModelFacts) -> list[Problem]:
    steps = {step for case in facts.cases if case.kind == "use case" for step in case.steps}
    stated = {s.way.strip() for s in facts.not_use_cases if s.reason.strip()}
    return [
        Problem(
            "way-in-uncovered",
            way,
            f"The way in {way} is a step of no use case, and no @Mage::NotAUseCase names it "
            f"with a reason: make it a step of the use case of whoever starts it (`action <name> "
            f": {way};`), or state why no use case has it: @Mage::NotAUseCase "
            f'{{ way = "{way}"; reason = "..."; }}',
        )
        for way in _action_definitions(facts)
        if way not in steps and way not in stated
    ]


def _one_of(cases: list[Case]) -> str:
    names = [case.qualified_name for case in cases]
    return names[0] if len(names) == 1 else f"the one of {', '.join(names)} that checks it"


def _unverified(facts: ModelFacts, tests: frozenset[str]) -> list[Problem]:
    realizing = _realizing(facts, tests)
    found: list[Problem] = []
    for element in facts.elements:
        if element.kind != "requirement def" or len(element.sources) != 1:
            continue
        test = element.sources[0].path.strip()
        cases = realizing.get(test, [])
        name = element.qualified_name
        if not cases or any(name in case.verifies for case in cases):
            continue
        names = ", ".join(case.qualified_name for case in cases)
        found.append(
            Problem(
                "verify-missing",
                name,
                f"The requirement {name} is quoted from the test file {test}, which {names} "
                f"realize{'s' if len(cases) == 1 else ''}, and none of them verifies it: add "
                f"`verify <its usage>;` to the objective of {_one_of(cases)}, the case that "
                f"realizes {test}.",
            )
        )
    return found


def _context_definitions(facts: ModelFacts, system: str) -> frozenset[str]:
    """The part definitions declared in the system's own file (other than the system's own) that
    have a part usage typed by the system's definition. Empty when none does."""
    own_file, own = f"{system}{_SUFFIX}", f"{system}::{system}"
    part_defs = {
        e.qualified_name
        for e in facts.elements
        if e.kind == "part def" and e.document == own_file and e.qualified_name != own
    }
    part_usages = {
        e.qualified_name for e in facts.elements if e.kind == "part" and e.document == own_file
    }
    return frozenset(
        owner
        for referring, referred in facts.references
        if referred == own
        and referring in part_usages
        and "::" in referring
        and (owner := referring.rsplit("::", 1)[0]) in part_defs
    )


def actor_definitions(facts: ModelFacts, system: str) -> tuple[ModelElement, ...]:
    """The definitions of the system's own file that may type a use case's actor, sorted by
    qualified name: its `part def`s other than the system's own definition and any context
    definition (one that has a part usage typed by the system's definition)."""
    own_file, own = f"{system}{_SUFFIX}", f"{system}::{system}"
    excluded = _context_definitions(facts, system) | {own}
    return tuple(
        sorted(
            (
                e
                for e in facts.elements
                if e.kind == "part def"
                and e.document == own_file
                and e.qualified_name not in excluded
            ),
            key=lambda e: e.qualified_name,
        )
    )


def _outside(facts: ModelFacts, system: str | None) -> list[Problem]:
    if system is None:  # `file-misplaced` reports the model's top
        return []
    own_file, own = f"{system}{_SUFFIX}", f"{system}::{system}"
    allowed = {e.qualified_name for e in actor_definitions(facts, system)}
    contexts: frozenset[str] | None = None
    elements: dict[str, ModelElement] | None = None
    found: list[Problem] = []
    for case in facts.cases:
        if case.kind != "use case":
            continue
        for actor in case.actors:
            if actor in allowed:
                continue
            if contexts is None or elements is None:
                contexts = _context_definitions(facts, system)
                elements = {e.qualified_name: e for e in facts.elements}
            element = elements.get(actor)
            if actor == own:
                why = "is the system's own definition"
            elif actor in contexts:
                why = "is the context's own definition"
            elif element is None or element.document != own_file:
                why = f"is not declared in {own_file}, the system's own file"
            else:
                why = f"is a {element.kind}, not a part definition"
            found.append(
                Problem(
                    "actor-not-outside",
                    case.qualified_name,
                    f"The use case {case.qualified_name} has an actor typed by {actor}, which "
                    f"{why}: type each actor by a part definition of the system's outside, "
                    f"declared in {own_file}.",
                )
            )
    return found


def _use_case_forms(facts: ModelFacts, system: str | None) -> list[Problem]:
    """A use case is the system's own (its subject is `<S>::<S>`, once the system has a name),
    has an actor, and has only the model's action definitions as its steps."""
    ways = set(_action_definitions(facts))
    found: list[Problem] = []
    for case in facts.cases:
        if case.kind != "use case":
            continue
        faults = _use_case_faults(facts, case, system, ways)
        if faults:
            found.append(
                Problem(
                    "use-case-unformed",
                    case.qualified_name,
                    f"The use case {case.qualified_name} is unformed: {'; '.join(faults)}.",
                )
            )
    return found


def _untyped(facts: ModelFacts, case: Case) -> tuple[list[str], list[str]]:
    """The names of the case's untyped actors and of its untyped steps. `Case.untyped` holds both
    by short name; an untyped action usage is an `action` element, and an actor is the rest."""
    steps = {e.qualified_name for e in facts.elements if e.kind == "action"}
    actors: list[str] = []
    untyped_steps: list[str] = []
    for name in case.untyped:
        (untyped_steps if f"{case.qualified_name}::{name}" in steps else actors).append(name)
    return actors, untyped_steps


def _use_case_faults(
    facts: ModelFacts, case: Case, system: str | None, ways: set[str]
) -> list[str]:
    faults: list[str] = []
    untyped_actors, untyped_steps = _untyped(facts, case)
    own = f"{system}::{system}" if system is not None else None
    if case.subject is None:
        faults.append(
            "it has no subject: write `subject <name> : " + (own or "<System>::<System>") + ";`"
        )
    elif own is not None and case.subject != own:
        faults.append(
            f"its subject is typed by {case.subject}, and a use case is of the whole system: "
            f"type it by {own}"
        )
    if not case.actors and not untyped_actors:
        faults.append(
            "it has no actor: add an `actor <name> : <Definition>;` for each outside part that "
            "takes part"
        )
    if case.objective is None:
        faults.append(
            "it has no objective: write `objective { doc /* what the system does for whoever "
            "starts it */ }`"
        )
    elif not case.objective:
        faults.append("its objective has no doc: write `doc /* ... */` in it")
    if untyped_steps:
        faults.append(
            f"its steps {', '.join(untyped_steps)} have no type: type each by an action def of "
            "the model, a way in (`action <name> : <Way>;`)"
        )
    strangers = sorted(step for step in case.steps if step not in ways)
    if strangers:
        faults.append(
            f"its steps are typed by {', '.join(strangers)}, which is no action def of the model: "
            "type each step by an action def of the model, a way in"
        )
    return faults


def _untyped_actors(facts: ModelFacts) -> list[Problem]:
    found: list[Problem] = []
    for case in facts.cases:
        if case.kind != "use case":
            continue
        actors, _ = _untyped(facts, case)
        if actors:
            found.append(
                Problem(
                    "actor-not-outside",
                    case.qualified_name,
                    f"The use case {case.qualified_name} has actors with no type "
                    f"({', '.join(actors)}): type each actor by a part definition of the "
                    "system's outside (`actor <name> : <Definition>;`).",
                )
            )
    return found


# The requirements


def _requirement_forms(facts: ModelFacts) -> list[Problem]:
    """A requirement definition is its doc and its `@Mage::Source` and nothing else: an element
    it owns (a subject, an attribute) is refused, at that element."""
    owners = sorted(e.qualified_name for e in facts.elements if e.kind == "requirement def")
    found: list[Problem] = []
    for element in facts.elements:
        owner = next((o for o in owners if element.qualified_name.startswith(f"{o}::")), None)
        if owner is None:
            continue
        found.append(
            Problem(
                "requirement-has-members",
                element.qualified_name,
                f"The requirement {owner} owns {element.qualified_name}, and a requirement "
                "definition holds only its doc and its @Mage::Source: remove it, and say what "
                "it states in the doc.",
            )
        )
    return found


def _requirement_usages(facts: ModelFacts, system: str | None) -> list[Problem]:
    """A requirement definition has one usage: MAGE writes it (`scaffolds.requirements`) for a
    definition of the requirements file directly in its package, so a definition there with none
    is one code could not write a usage for; each usage after the first, in name order, is
    repeated. A definition elsewhere is `element-misplaced`, and nothing more is said of it."""
    if system is None:
        return []
    kinds = {e.qualified_name: e.kind for e in facts.elements}
    usages: dict[str, list[str]] = {}
    for usage, definition in sorted(facts.references):
        if kinds.get(usage) == "requirement":
            usages.setdefault(definition, []).append(usage)
    file = f"{system}/{_REQUIREMENTS_FILE}"
    found: list[Problem] = []
    for element in facts.elements:
        if element.kind != "requirement def":
            continue
        name = element.qualified_name
        typed = usages.get(name, [])
        if not typed and element.document == file:
            found.append(
                Problem(
                    "requirement-usage-missing",
                    name,
                    f"The requirement {name} has no usage, and MAGE could not write one: it "
                    "writes `requirement <name> : <Definition>;` beside a requirement definition "
                    f"declared directly in the package of /{file}, under a free name. Declare "
                    f"{name} directly in the package, or write its one usage yourself.",
                )
            )
        for usage in typed[1:]:
            found.append(
                Problem(
                    "requirement-usage-repeated",
                    usage,
                    f"{usage} is a second usage of the requirement {name}, beside {typed[0]}: "
                    "a requirement has one usage, so remove this one (MAGE writes the usage of "
                    "a requirement that has none).",
                )
            )
    return found


def _collapsed(text: str) -> str:
    return " ".join(text.split())


def _sources(
    facts: ModelFacts,
    kept: frozenset[str],
    untested: frozenset[str],
    tests: frozenset[str],
    model_files: frozenset[str],
    texts: Mapping[str, str] | None,
    properties: frozenset[str] = frozenset(),
    graph: CodeGraph | None = None,
) -> list[Problem]:
    found = (
        _source_problem(element, kept, untested, tests, model_files, texts, properties, graph)
        for element in facts.elements
        if element.kind == "requirement def"
    )
    return [problem for problem in found if problem is not None]


def property_definitions(facts: ModelFacts, specifications: SpecInputs | None) -> frozenset[str]:
    """The requirement definitions a `@Mage::Property` marks (the element the statement is in, or
    names after `about`) where the module it names is a part's specification that defines its
    operator. Nothing is marked while no specification is given to confirm the module."""
    if specifications is None:
        return frozenset()
    defined = {
        spec.module: {operator.name for operator in spec.reading.operators}
        for spec in specifications.parts
        if spec.reading is not None
    }
    return frozenset(
        name
        for mark in facts.property_marks
        if mark.operator in defined.get(mark.module, ())
        for name in (mark.owner, *mark.about)
    )


def _source_problem(
    requirement: ModelElement,
    kept: frozenset[str],
    untested: frozenset[str],
    tests: frozenset[str],
    model_files: frozenset[str],
    texts: Mapping[str, str] | None,
    properties: frozenset[str],
    graph: CodeGraph | None = None,
) -> Problem | None:
    name = requirement.qualified_name
    match requirement.sources:
        case () if name in properties:  # a property no document states: the mark is its source
            return None
        case ():
            return Problem(
                "source-missing",
                name,
                f"The requirement {name} has no @Mage::Source: quote the words it is written "
                'from, @Mage::Source { path = "..."; quote = "..."; }, from a document or a test '
                "file.",
            )
        case (source,):
            pass
        case several:
            return Problem(
                "source-missing",
                name,
                f"The requirement {name} has {len(several)} @Mage::Source statements, and a "
                "requirement has exactly one: keep the one it is written from, or write a "
                "requirement for each.",
            )
    path = source.path.strip()
    if path not in kept:
        return Problem(
            "source-missing",
            name,
            f"The @Mage::Source of {name} names {path!r}, which is no file the index kept: name "
            "a kept file by its path from the repository's top.",
        )
    if path in untested:
        return Problem(
            "source-missing",
            name,
            f"The @Mage::Source of {name} names {path!r}, which is code and no test file: a "
            "requirement is quoted from a document or a test file, never from other code.",
        )
    if path not in tests and (path in model_files or not is_document(path)):
        return Problem(
            "source-missing",
            name,
            f"The @Mage::Source of {name} names {path!r}, which is not a document or a test "
            "file: a requirement is quoted from a document listed in the evidence or a test "
            "file.",
        )
    if texts is None:
        return None
    quote, text = _collapsed(source.quote), texts.get(path)
    if not quote:
        reason = f"quotes nothing: copy the words of {path} it is written from."
    elif text is None:
        reason = f"quotes {path}, which MAGE could not read: cite another file."
    elif quote not in _collapsed(text):
        reason = (
            f"quotes words that do not occur in {path}, white space aside: copy them from the "
            "file exactly."
        )
    elif path in tests and graph is not None and not observed(source.quote, path, graph):
        available = file_observations(graph, path)
        if not available:
            return None  # it observes nothing MAGE reads: a finding (`unobserved_claims`)
        return _unobserved(name, path, available, "a requirement drawn from a test")
    else:
        return None
    return Problem("quote-not-found", name, f"The @Mage::Source of {name} {reason}")


def _early(facts: ModelFacts, held: frozenset[str]) -> list[Problem]:
    """A verification case written before the requirements pass holds neither an objective nor a
    `verify`: the requirements do not exist yet. With no duty held the caller did not say, so the
    rule does not run (R34)."""
    if not held or REQUIREMENTS in held:
        return []
    return [
        Problem(
            "verification-early",
            case.qualified_name,
            f"The verification case {case.qualified_name} has an objective, and the "
            "requirements pass has not run: remove it. The requirements pass adds the objective "
            "and its `verify`s.",
        )
        for case in _verification_cases(facts)
        if case.objective is not None or case.verifies
    ]


def _by_definition(facts: ModelFacts) -> list[Problem]:
    return [
        Problem(
            "satisfy-by-definition",
            satisfaction.requirement,
            f"{satisfaction.by} satisfies {satisfaction.requirement}, and it is a part "
            "definition: a `satisfy` names a part usage (`satisfy <requirement> by "
            "<Owner>::<usage>;`), the part that is in the system.",
        )
        for satisfaction in facts.satisfactions
        if satisfaction.by_definition
    ]


def _unbacked_satisfactions(
    facts: ModelFacts, untested: frozenset[str], system: str | None
) -> list[Problem]:
    verifying: dict[str, list[Case]] = {}
    for case in _verification_cases(facts):
        for requirement in case.verifies:
            verifying.setdefault(requirement, []).append(case)
    found: list[Problem] = []
    for satisfaction in facts.satisfactions:
        cases = [c for c in verifying.get(satisfaction.requirement, []) if c.subject]
        if not cases:  # no test behind it: the grader's to judge
            continue
        held = _files_of(facts, satisfaction.by, untested, system=system)
        subjects = {c.subject for c in cases if c.subject}
        if any(_files_of(facts, s, untested, system=system) <= held for s in subjects):
            continue
        names = ", ".join(sorted(c.qualified_name for c in cases))
        found.append(
            Problem(
                "satisfy-unbacked",
                satisfaction.requirement,
                f"{satisfaction.by} satisfies {satisfaction.requirement}, which {names} "
                f"verif{'ies' if len(cases) == 1 else 'y'} with the subject "
                f"{', '.join(sorted(subjects))}, and the files of {satisfaction.by} hold the "
                "files of none of them: satisfy it by the part the test checks or a part that "
                "holds it, or remove the satisfy.",
            )
        )
    return found


# The statements


def _documents(
    kept: frozenset[str], code: frozenset[str], model_files: frozenset[str]
) -> frozenset[str]:
    """The kept non-code, non-model repository files that `mage_modeling.documents` classes as
    documents."""
    return frozenset(path for path in kept - code - model_files if is_document(path))


def _cited_documents(facts: ModelFacts) -> frozenset[str]:
    """The paths named as `@Mage::Source` of any requirement definition."""
    return frozenset(
        source.path.strip()
        for element in facts.elements
        if element.kind == "requirement def"
        for source in element.sources
    )


def _unaccounted_documents(facts: ModelFacts, documents: frozenset[str]) -> list[Problem]:
    """`document-unaccounted` for each document the requirements turn is given (the first
    `_MAX_DOCUMENTS`, sorted, matching `evidence.listed_documents`) that is neither the source of
    a requirement nor named by a `@Mage::NoRequirements` with a non-empty reason."""
    cited = _cited_documents(facts)
    stated = {s.path.strip() for s in facts.no_requirements if s.reason.strip()}
    given = sorted(documents)[:_MAX_DOCUMENTS]
    return [
        Problem(
            "document-unaccounted",
            doc,
            f"No requirement cites the document {doc}, and no @Mage::NoRequirements names it "
            "with a reason: write a requirement quoting what it states of the system, or state "
            f'why it holds none: @Mage::NoRequirements {{ path = "{doc}"; reason = "..."; }}',
        )
        for doc in given
        if doc not in cited and doc not in stated
    ]


def _unneeded(facts: ModelFacts, tests: frozenset[str], documents: frozenset[str]) -> list[Problem]:
    ways = set(_action_definitions(facts))
    cited = _cited_documents(facts)
    found = [
        Problem(
            "statement-unneeded",
            statement.owner,
            f"The @Mage::NotVerifying in {statement.owner} names {statement.path.strip()!r}, "
            "which is no test file of the index: remove the statement.",
        )
        for statement in facts.not_verifying
        if statement.path.strip() not in tests
    ]
    found += [
        Problem(
            "statement-unneeded",
            statement.owner,
            f"The @Mage::NotAUseCase in {statement.owner} names {statement.way.strip()!r}, which "
            "is no action definition of the model: name a way in by its qualified name, or "
            "remove the statement.",
        )
        for statement in facts.not_use_cases
        if statement.way.strip() not in ways
    ]
    for statement in facts.no_requirements:
        path = statement.path.strip()
        if path not in documents:
            found.append(
                Problem(
                    "statement-unneeded",
                    statement.owner,
                    f"The @Mage::NoRequirements in {statement.owner} names {path!r}, which is no "
                    "document of the index: remove the statement.",
                )
            )
        elif path in cited:
            found.append(
                Problem(
                    "statement-unneeded",
                    statement.owner,
                    f"The @Mage::NoRequirements in {statement.owner} names {path!r}, which a "
                    "requirement already cites: remove the statement.",
                )
            )
    return found


# The specifications


def _specified(facts: ModelFacts, case: Case) -> bool:
    """Whether a specification attaches the case: a `@Mage::Specification` in the file of the case
    is about the case, its subject or a way in its subject performs. (A composition performs no
    way in of its own: its mark is about the case.)"""
    ways = {p.action for p in facts.performs if p.performer == case.subject and p.action}
    named = {case.qualified_name, case.subject, *ways}
    return any(
        mark.document == case.document and named & set(mark.about) for mark in facts.specifications
    )


def _performed(facts: ModelFacts) -> dict[str, set[str]]:
    """Each way in a part performs (an action definition of the model), with the parts that do."""
    ways = set(_action_definitions(facts))
    performed: dict[str, set[str]] = {}
    for perform in facts.performs:
        if perform.action in ways:
            performed.setdefault(perform.action, set()).add(perform.performer)
    return performed


def _not_specified(
    facts: ModelFacts, held: frozenset[str], specifications: SpecInputs | None
) -> list[Problem]:
    """`spec-missing`: a way in a part performs that no specification is about, and whose part
    states no `@Mage::NotSpecified`; and `statement-unneeded` for such a statement of a part that
    performs nothing or whose every way in is covered. Only once the duty of `verdicts` holds (R31).
    A statement about anything but a part (a boundary call's step) is no part's. Nor when the
    caller gives no specifications (`None`: it did not say; rulings R34): the runner gives them,
    empty when no part has a Fill, from the specification pass on."""
    if VERDICTS not in held or specifications is None:
        return []
    covered = {name for mark in facts.specifications for name in mark.about}
    performed = _performed(facts)
    parts = {e.qualified_name for e in facts.elements if e.kind == "part def"}
    stated = {name for s in facts.not_specified if s.reason.strip() for name in s.about} & parts
    found = [
        Problem(
            "spec-missing",
            way,
            f"The way in {way}, which {_or(tuple(sorted(unstated)))} performs, is about no "
            "@Mage::Specification and no @Mage::NotSpecified names its part: write the "
            "specification of the part (its Fill), or state why it has none: "
            f'@Mage::NotSpecified about {sorted(unstated)[0]} {{ reason = "..."; }}',
        )
        for way, performers in sorted(performed.items())
        if way not in covered and (unstated := performers - stated)
    ]
    for statement in facts.not_specified:
        for part in statement.about:
            if part not in parts:
                continue
            ways = {way for way, performers in performed.items() if part in performers}
            if ways and not ways <= covered:
                continue
            if not ways and _has_pieces(facts, part):
                # a composition: its statement says why it has no specification of its own, or
                # which action of a part below it its specification leaves out (rulings R40)
                if not _composed(facts, part) or compose_left_out(part, facts):
                    continue
                why = f"is unneeded: {part} is specified by its own verification case."
            elif not ways:
                why = f"is unneeded: {part} performs no way in."
            else:
                why = f"is unneeded: every way in {part} performs is covered by a specification."
            found.append(
                Problem(
                    "statement-unneeded",
                    part,
                    f"The @Mage::NotSpecified about {part} {why} Remove the statement.",
                )
            )
    return found


def _has_pieces(facts: ModelFacts, part: str) -> bool:
    return leaves_under(part, facts) != (part,)


def _composed(facts: ModelFacts, part: str) -> bool:
    """Whether a specification attaches a verification case whose subject is `part`."""
    return any(
        case.subject == part and _specified(facts, case) for case in _verification_cases(facts)
    )


# A claim rests on an observation a test makes (`mtk-dq6.51`)

_LISTED = 12  # the most observations a refusal lists


def observed(quote: str, path: str, graph: CodeGraph) -> tuple[Observation, ...]:
    """The observations of the test file `path` in `graph` whose whole line the quote holds,
    white space collapsed: what a claim quoting it rests on. A test's name or declaration holds
    none."""
    held = _collapsed(quote)
    return tuple(o for o in file_observations(graph, path) if _collapsed(o.text) in held)


def _lines(found: Sequence[Observation]) -> str:
    """The observation lines a refusal lists, each with its file, line and text, capped."""
    listed = "; ".join(f"{o.path} line {o.line}: `{o.text}`" for o in found[:_LISTED])
    more = f" ({len(found) - _LISTED} more)" if len(found) > _LISTED else ""
    return f"{listed}{more}"


def _unobserved(name: str, path: str, found: Sequence[Observation], what: str) -> Problem:
    return Problem(
        "quote-unobserved",
        name,
        f"The @Mage::Source of {name} quotes {path} without a whole line the test observes "
        f"something on (an assertion, a mock verification or an expected exception): {what} "
        f"rests on what the test checks, never on its name or its calls. Copy the whole line or "
        f"lines it rests on. The lines you may cite: {_lines(found)}.",
    )


def _element(facts: ModelFacts, qualified_name: str) -> ModelElement | None:
    return next((e for e in facts.elements if e.qualified_name == qualified_name), None)


def _case_citations(facts: ModelFacts, tests: frozenset[str], graph: CodeGraph) -> list[Problem]:
    """`case-unobserved` for a verification case that cites nothing, and `quote-unobserved` for
    each of its `Source`s that is no whole observation of a test file it realizes; each lists
    the lines the case may cite. A case a specification backs rests on its specification's
    verdicts instead, and a case whose test files observe nothing MAGE could read owes nothing:
    `unobserved_claims` lists it as a finding."""
    found: list[Problem] = []
    for case in _verification_cases(facts):
        element = _element(facts, case.qualified_name)
        if element is None or _specified(facts, case):
            continue
        name = case.qualified_name
        realized = sorted(_matched(element.realizations, tests))
        available = all_observations(graph, realized)
        if not available:
            continue  # `verification-unbacked` says when it realizes no test file
        if not element.sources:
            found.append(
                Problem(
                    "case-unobserved",
                    name,
                    f"The verification case {name} cites no observation of its tests: for each "
                    "line its claim rests on (an assertion, a mock verification or an expected "
                    'exception), add @Mage::Source { path = "<test file>"; quote = "<the whole '
                    'line>"; }, and claim no more than those lines check. The lines you may '
                    f"cite: {_lines(available)}.",
                )
            )
        for source in element.sources:
            path = source.path.strip()
            if path not in realized:
                found.append(
                    Problem(
                        "quote-unobserved",
                        name,
                        f"The @Mage::Source of {name} names {path!r}, which is no test file the "
                        f"case realizes ({', '.join(realized)}): cite a line of a test file it "
                        f"realizes. The lines you may cite: {_lines(available)}.",
                    )
                )
            elif not observed(source.quote, path, graph):
                found.append(_unobserved(name, path, available, "a verification case"))
    return found


def unobserved_claims(
    facts: ModelFacts, tests: frozenset[str], graph: CodeGraph
) -> tuple[str, ...]:
    """What rests on no observation MAGE could read, a finding the rules owe nothing for: each
    verification case whose test files have no AST observation in `graph` (a custom assertion
    helper, a test that only runs the code), and each requirement quoted from such a test file.
    Sorted."""
    found: list[str] = []
    for case in _verification_cases(facts):
        element = _element(facts, case.qualified_name)
        if element is None or _specified(facts, case):
            continue
        realized = sorted(_matched(element.realizations, tests))
        if realized and not all_observations(graph, realized):
            found.append(
                f"{case.qualified_name}: rests on no observation MAGE could read "
                f"({', '.join(realized)})"
            )
    for requirement in facts.elements:
        if requirement.kind != "requirement def" or len(requirement.sources) != 1:
            continue
        path = requirement.sources[0].path.strip()
        if path in tests and not file_observations(graph, path):
            found.append(
                f"{requirement.qualified_name}: its source {path} observes nothing MAGE could read"
            )
    return tuple(sorted(found))


def _uncited_observations(
    facts: ModelFacts, tests: frozenset[str], graph: CodeGraph
) -> list[Problem]:
    """`observation-uncited` for a requirement drawn from a test's observation that the
    verification cases verifying it do not cite: the case that verifies it rests on the same
    line. The problem names those cases and the line they would cite."""
    cases = _verification_cases(facts)
    found: list[Problem] = []
    for requirement in facts.elements:
        if requirement.kind != "requirement def" or len(requirement.sources) != 1:
            continue
        (source,) = requirement.sources
        path, name = source.path.strip(), requirement.qualified_name
        if path not in tests:
            continue
        held = observed(source.quote, path, graph)
        if not held:
            continue  # `quote-unobserved` reports it, or it is a finding
        lines = {o.line for o in held}
        verifying = [c.qualified_name for c in cases if name in c.verifies]
        if not verifying or any(_cites(facts, case, path, graph, lines) for case in verifying):
            continue  # with no case verifying it, `verify-missing` asks for one
        cited = [o for case in verifying for o in _cited(facts, case, path, graph)]
        citing = [
            c.qualified_name for c in cases if _cites(facts, c.qualified_name, path, graph, lines)
        ]
        found.append(
            Problem(
                "observation-uncited",
                name,
                f"The requirement {name} is drawn from {_lines(held)}, and no verification case "
                f"that verifies it ({', '.join(verifying)}) cites that line. The cases are kept as "
                "the verification pass published them: quote a line a case that verifies it "
                f"cites ({_lines(cited) if cited else 'they cite none in ' + path}), verify it "
                f"from {' or '.join(citing) if citing else 'a case that cites the line'}, or draw "
                "the requirement from a document.",
            )
        )
    return found


def _cited(facts: ModelFacts, case: str, path: str, graph: CodeGraph) -> list[Observation]:
    """The observations of `path` the case's Sources cite, in line order, each once."""
    element = _element(facts, case)
    if element is None:
        return []
    held = {
        o.line: o
        for source in element.sources
        if source.path.strip() == path
        for o in observed(source.quote, path, graph)
    }
    return [held[line] for line in sorted(held)]


def _cites(facts: ModelFacts, case: str, path: str, graph: CodeGraph, lines: set[int]) -> bool:
    element = _element(facts, case)
    return element is not None and any(
        source.path.strip() == path
        and {o.line for o in observed(source.quote, path, graph)} & lines
        for source in element.sources
    )
