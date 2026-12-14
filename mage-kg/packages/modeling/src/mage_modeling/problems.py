"""A problem the exact checks report, and how problems are written, apart from the checks, so that
every family of checks (`checks`, `ties`) can make and write one without importing the others. No
IO."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, get_args

ProblemCode = Literal[
    "identifier-reserved",
    "invalid",
    "library-not-allowed",
    "kind-not-allowed",
    "package-named-as-library",
    "pattern-invalid",
    "pattern-matches-nothing",
    "realization-on-usage",
    "test-realized",
    "realization-outside",
    "doc-missing",
    "doc-not-one-sentence",
    "word-component",
    "id-removed",
    "id-written",
    "id-moved",
    "not-covered",
    "piece-outside-its-part",
    "piece-not-smaller",
    "piece-file-filled",
    "piece-unused",
    "file-misplaced",
    "package-misnamed",
    "definition-missing",
    "member-misplaced",
    "library-misplaced",
    "relation-untied",
    "import-wildcard",
    "import-not-private",
    "member-outside-package",
    "connection-unbacked",
    "statement-unneeded",
    "connection-unnamed",
    "connection-unconjugated",
    # step 5: cases and cited requirements (`cases`)
    "element-misplaced",
    "verification-unbacked",
    "step-unnamed",
    "step-not-through-port",
    "accept-not-an-item",
    "step-order",
    "action-no-return",
    "decision-unguarded",
    "test-untied",
    "use-case-unformed",
    "requirement-usage-missing",
    "requirement-usage-repeated",
    "requirement-has-members",
    "way-in-uncovered",
    "way-in-unmodelled",
    "exit-unanswered",
    "statement-unread",
    "actor-missing",
    "actor-not-outside",
    "verification-early",
    "satisfy-by-definition",
    "source-missing",
    "quote-not-found",
    "case-unobserved",
    "quote-unobserved",
    "observation-uncited",
    "satisfy-unbacked",
    "spec-missing",
    "perform-misbound",
    "action-unperformed",
    "behavior-outside",
    "view-unrendered",
    "view-empty",
    "published-changed",
    "addition-not-allowed",
    # obligations listed by code
    "crossing-unanswered",
    "separation-unstated",
    "test-answered-twice",
    "verify-missing",
    "subject-not-reached-most",
    # what the runner carries: a wait no request names
    "wait-unnamed",
    # TLA+ specifications (group 4)
    "spec-invalid",
    "spec-fill-missing",
    "spec-nothing-unreasoned",
    "spec-generated-changed",
    "spec-tie-missing",
    "spec-model-unknown",
    "spec-code-path",
    "spec-code-symbol",
    "spec-code-quote",
    "spec-code-outside",
    "spec-property-untied",
    "spec-bound-missing",
    "spec-boundary-unanswered",
    "spec-crossing-unrelated",
    "spec-check-incomplete",
    # an error of TLC in a check: its own words and the cfg (`mtk-dq6.55`); never "incomplete"
    "spec-check-error",
    # a scenario's, test outcome's or premise's own cfg past its deadline (`mtk-dq6.55`)
    "spec-check-unfinished",
    "spec-not-yet-checked",
    "spec-hold-broken",
    "spec-step-unreached",
    "spec-test-outcome-missing",
    "spec-test-outcome-not-admitted",
    "spec-premise-unreached",
    # an attribute a decision reads that no Effect sets from the code (`mtk-dq6.37`)
    "spec-decision-unset",
    # an exit of a way in no tie quotes and no statement leaves out (`mtk-dq6.45`)
    "spec-exit-unaccounted",
    # what the specification's generator cannot follow, refused where it is written (rulings R39)
    "items-share-a-type",
    "send-not-an-item",
    "perform-untyped",
    # a Fill for a module MAGE did not generate (rulings R39, point 3)
    "spec-fill-not-generated",
    # review catches held in code (ruling R43, point 3)
    "send-constant-field",
    "document-unaccounted",
    # what a specification states is owed, not chosen (rulings R43)
    "spec-requirement-unstated",
    "spec-shared-invariant-missing",
    "spec-shared-writers-missing",
    "spec-test-outcome-unasserted",
    # a part's short name that is another's with an ending of its specification's modules
    "part-name-collides",
    # a planned element carrying realization or way-in ties simultaneously
    "planned-already-realized",
]


@dataclass(frozen=True)
class Problem:
    code: ProblemCode
    where: str
    message: str
    also: str | None = None  # a second file the problem lies in: a repeat's first declaration's
    witness_key: tuple[str, ...] | None = field(default=None, compare=False)


MAX_RENDERED = 6_000
"""The most characters of the text an agent is shown, its last line included."""


ELEMENT = "<element>"


def codes_of(text: str) -> frozenset[str]:
    """The problem codes a text `render` wrote names: the code that starts each of its blocks
    (every line that starts with a code is the start of that code's block). What a runner reads
    of a turn's checks to tell what is left (`mtk-dq6.55`)."""
    codes = frozenset(get_args(ProblemCode))
    found = (line.split(" ", 1)[0] for line in text.splitlines())
    return frozenset(code for code in found if code in codes)


def render(
    problems: Sequence[Problem],
    *,
    pointers: Sequence[tuple[ProblemCode, str]] = (),
) -> str:
    """The problems as an agent is shown them: `0 problems` when there are none; otherwise one
    block for each code, in the order the codes first come. A code with one problem is the line
    `<code> <where>: <message>`. A code with more is a line that starts `<code> (<n> problems`,
    then its elements indented: with the message given once in the first line when every message
    is the same but for its own element (`ELEMENT` standing for it), else each element with its
    message. When `pointers` maps a code to a reference path, a `  Reference: <path>` line closes
    that code's block once. Every line that starts with a code is the start of that code's block.

    Within `MAX_RENDERED` characters every problem is shown. Past it, no code is hidden and no
    problem is cut in the middle (`mtk-dq6.55`): each code keeps its block with its count, the
    codes take their problems in turn, one at a time, while the text stays within the limit,
    each block says how many of its problems are not shown (`and <k> more`), and the last line
    counts every problem and, for each code, how many are not shown."""
    if not problems:
        return "0 problems"
    pointer_map: dict[str, str] = dict(pointers)
    by_code = _by_code(problems)
    every = {code: len(found) for code, found in by_code.items()}
    whole = _shown(by_code, every, pointers=pointer_map)
    if len(whole) <= MAX_RENDERED:
        return whole
    shown = {code: 1 for code in by_code}
    grown = True
    while grown:
        grown = False
        for code, found in by_code.items():
            if shown[code] >= len(found):
                continue
            more = {**shown, code: shown[code] + 1}
            if len(_capped(by_code, more, len(problems), pointers=pointer_map)) <= MAX_RENDERED:
                shown, grown = more, True
    return _capped(by_code, shown, len(problems), pointers=pointer_map)


def _by_code(problems: Sequence[Problem]) -> dict[str, list[Problem]]:
    found: dict[str, list[Problem]] = {}
    for problem in problems:
        found.setdefault(problem.code, []).append(problem)
    return found


def _shown(
    by_code: Mapping[str, Sequence[Problem]],
    shown: Mapping[str, int],
    *,
    pointers: Mapping[str, str],
) -> str:
    return "\n".join(
        line
        for code, found in by_code.items()
        for line in _block(code, found, shown[code], pointer=pointers.get(code))
    )


def _capped(
    by_code: Mapping[str, Sequence[Problem]],
    shown: Mapping[str, int],
    total: int,
    *,
    pointers: Mapping[str, str],
) -> str:
    unshown = [
        f"{code}: {len(found) - shown[code]}"
        for code, found in by_code.items()
        if len(found) > shown[code]
    ]
    tail = (
        f"{total} problems in all; not shown: {', '.join(unshown)}. Fix those shown and run the "
        "checks again."
    )
    return f"{_shown(by_code, shown, pointers=pointers)}\n{tail}"


def _block(
    code: str,
    found: Sequence[Problem],
    shown: int,
    *,
    pointer: str | None = None,
) -> list[str]:
    if len(found) == 1:
        (problem,) = found
        lines = [f"{code} {problem.where}: {problem.message}"]
    else:
        templates = {problem.message.replace(problem.where, ELEMENT) for problem in found}
        named = found[:shown]
        if len(templates) == 1:
            (template,) = templates
            standing = (
                f", {ELEMENT} standing for each" if any(p.where in p.message for p in found) else ""
            )
            lines = [f"{code} ({len(found)} problems, one message for all{standing}): {template}"]
            lines += [f"  {problem.where}" for problem in named]
        else:
            lines = [f"{code} ({len(found)} problems):"]
            lines += [f"  {problem.where}: {problem.message}" for problem in named]
        if len(found) > shown:
            lines.append(f"  and {len(found) - shown} more")
    if pointer is not None:
        lines.append(f"  Reference: {pointer}")
    return lines


MODEL_FILE_SUFFIXES = (".sysml", ".tla", ".cfg")
"""The files of the model's store a problem can lie in: its SysML files and its TLA+ modules and
configurations."""


def places(problem: Problem, packages: Mapping[str, str]) -> frozenset[str]:
    """The model files a problem lies in: the file of its `where` when that is a path ending in
    `.sysml`, `.tla` or `.cfg`, with or without `:line`, else, for a qualified name, the file that
    declares its first segment's package (`packages`: package name to file); plus `also`. Empty
    when `where` names no model file (a code file, an id, `model`)."""
    found: set[str] = set()
    path = problem.where
    if any(f"{suffix}:" in path for suffix in MODEL_FILE_SUFFIXES):
        path = path.rsplit(":", 1)[0]
    if path.endswith(MODEL_FILE_SUFFIXES):
        found.add(path)
    elif "::" in problem.where:
        file = packages.get(problem.where.split("::", 1)[0])
        if file is not None:
            found.add(file)
    if problem.also is not None:
        found.add(problem.also)
    return frozenset(found)


def render_owned(mine: Sequence[Problem], others: Sequence[Problem]) -> str:
    """The problems as an agent is shown them: its own, then those set aside."""
    text = f"In your files:\n{render(mine)}"
    if others:
        text += (
            "\nIn files you may not write (set aside: the agent that owns each answers for it):\n"
            f"{render(others)}"
        )
    return text
