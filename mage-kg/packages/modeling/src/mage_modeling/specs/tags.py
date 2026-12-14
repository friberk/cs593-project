"""The tags a TLA+ specification file carries in its comments: each names an element and says what
ties it to the model, the code or a test. No IO."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar

_QUOTE = r'"((?:[^"\\]|\\.)*)"'
_WORD = r"(\S+)"
_LINE = re.compile(r"^\s*\\\*\s*@([a-z-]+)(?:\s+(.*?))?\s*$")

# the arguments of each tag, as a pattern over the text after its name
_FORMS: dict[str, re.Pattern[str]] = {
    "model": re.compile(rf"^{_WORD}\s+{_WORD}$"),
    "code": re.compile(rf"^{_WORD}\s+{_WORD}\s+{_WORD}\s+{_QUOTE}$"),
    "files": re.compile(rf"^{_WORD}\s+{_WORD}$"),
    "requirement": re.compile(rf"^{_WORD}\s+{_WORD}$"),
    "unstated": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "says": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "bound": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "assumption": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "premise": re.compile(rf"^{_WORD}\s+{_WORD}$"),
    "test": re.compile(rf"^{_WORD}\s+{_WORD}\s+{_WORD}\s+{_QUOTE}$"),
    "not-a-test-outcome": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "not-specified": re.compile(rf"^{_WORD}\s+{_WORD}\s+{_QUOTE}$"),
    "nothing": re.compile(rf"^{_QUOTE}$"),
    "no-property": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "shared": re.compile(rf"^{_WORD}\s+{_WORD}$"),
    "no-invariant": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "one-at-a-time": re.compile(rf"^{_WORD}\s+{_WORD}\s+{_WORD}\s+{_QUOTE}\s+{_QUOTE}$"),
    "not-expressible": re.compile(rf"^{_WORD}\s+{_QUOTE}$"),
    "exit-not-modelled": re.compile(rf"^{_WORD}\s+{_WORD}\s+{_QUOTE}\s+{_QUOTE}$"),
    "open": re.compile(rf"^{_WORD}\s+{_WORD}\s+{_QUOTE}$"),
    "not-kept": re.compile(rf"^{_QUOTE}$"),
}


@dataclass(frozen=True)
class Tagged:
    """The argument text of one tag line, and the line it is on (1-based)."""

    text: str
    line: int


@dataclass(frozen=True)
class CodeTie:
    """An element tied to a symbol of a code file, with a quote of its code."""

    path: str
    symbol: str
    quote: str
    line: int


@dataclass(frozen=True)
class TestOutcome:
    """A test outcome the module must reach, tied to a test."""

    __test__: ClassVar[bool] = False  # pytest: not a test class

    outcome: str
    path: str
    symbol: str
    quote: str
    line: int


@dataclass(frozen=True)
class SpecTags:
    """Every tag of one file, by the element each names, in the order written."""

    model: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    code: Mapping[str, tuple[CodeTie, ...]] = field(default_factory=dict[str, tuple[CodeTie, ...]])
    files: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    requirement: Mapping[str, tuple[Tagged, ...]] = field(
        default_factory=dict[str, tuple[Tagged, ...]]
    )
    unstated: Mapping[str, tuple[Tagged, ...]] = field(
        default_factory=dict[str, tuple[Tagged, ...]]
    )
    says: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    bound: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    premise: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    assumptions: Mapping[str, str] = field(default_factory=dict[str, str])
    tests: tuple[TestOutcome, ...] = ()
    not_a_test_outcome: Mapping[str, str] = field(default_factory=dict[str, str])
    not_specified: tuple[tuple[str, str, str], ...] = ()  # (source, target, reason)
    nothing: str | None = None
    no_property: Mapping[str, str] = field(default_factory=dict[str, str])
    # requirement -> why no property of this part states it (rulings R43)
    shared: Mapping[str, tuple[Tagged, ...]] = field(default_factory=dict[str, tuple[Tagged, ...]])
    # shared variable -> the properties that state what must hold of it across instances
    no_invariant: Mapping[str, str] = field(default_factory=dict[str, str])
    # shared variable -> why no property holds it across instances
    one_at_a_time: Mapping[str, tuple[CodeTie, str]] = field(
        default_factory=dict[str, tuple[CodeTie, str]]
    )
    # shared variable -> the code that keeps its writers one at a time, and why
    not_expressible: Mapping[str, str] = field(default_factory=dict[str, str])
    # test outcome -> why the specification cannot express what its test asserts
    exit_not_modelled: tuple[tuple[CodeTie, str], ...] = ()
    # an exit of a way in the specification leaves out: the exit's line, as a tie quotes it, and why
    open: tuple[tuple[str, str, str], ...] = ()
    # (code, where, message) of each obligation MAGE stated open when the turn ended (mtk-dq6.49)
    not_kept: tuple[str, ...] = ()
    # why the agent's specification was not kept: the problem MAGE could not state open
    # (mtk-dq6.55)
    unreadable: tuple[tuple[int, str], ...] = ()  # (line, text) of a tag line not in its form


def _unquote(text: str) -> str:
    return text.replace('\\"', '"')


def _frozen(tags: dict[str, list[Tagged]]) -> dict[str, tuple[Tagged, ...]]:
    return {key: tuple(values) for key, values in tags.items()}


def read_tags(text: str, path: str) -> SpecTags:
    """Read every tag line of `text`. `path` names the file (kept for the callers' messages)."""
    del path
    code: dict[str, list[CodeTie]] = {}
    model: dict[str, list[Tagged]] = {}
    files: dict[str, list[Tagged]] = {}
    requirement: dict[str, list[Tagged]] = {}
    unstated: dict[str, list[Tagged]] = {}
    says: dict[str, list[Tagged]] = {}
    bound: dict[str, list[Tagged]] = {}
    premise: dict[str, list[Tagged]] = {}
    assumptions: dict[str, str] = {}
    tests: list[TestOutcome] = []
    not_a_test: dict[str, str] = {}
    not_specified: list[tuple[str, str, str]] = []
    nothing: str | None = None
    no_property: dict[str, str] = {}
    shared: dict[str, list[Tagged]] = {}
    no_invariant: dict[str, str] = {}
    one_at_a_time: dict[str, tuple[CodeTie, str]] = {}
    not_expressible: dict[str, str] = {}
    exit_not_modelled: list[tuple[CodeTie, str]] = []
    opened: list[tuple[str, str, str]] = []
    not_kept: list[str] = []
    unreadable: list[tuple[int, str]] = []

    for number, raw in enumerate(text.splitlines(), start=1):
        found = _LINE.match(raw)
        if found is None or found.group(1) not in _FORMS:
            continue
        tag, rest = found.group(1), found.group(2) or ""
        if tag == "code" and re.fullmatch(rf"{_WORD}\s+TODO", rest):
            continue
        args = _FORMS[tag].match(rest)
        if args is None:
            unreadable.append((number, raw.strip()))
            continue
        g = args.groups()
        match tag:
            case "model":
                model.setdefault(g[0], []).append(Tagged(g[1], number))
            case "code":
                code.setdefault(g[0], []).append(CodeTie(g[1], g[2], _unquote(g[3]), number))
            case "files":
                files.setdefault(g[0], []).append(Tagged(g[1], number))
            case "requirement":
                requirement.setdefault(g[0], []).append(Tagged(g[1], number))
            case "unstated":
                unstated.setdefault(g[0], []).append(Tagged(_unquote(g[1]), number))
            case "says":
                says.setdefault(g[0], []).append(Tagged(_unquote(g[1]), number))
            case "bound":
                bound.setdefault(g[0], []).append(Tagged(_unquote(g[1]), number))
            case "premise":
                premise.setdefault(g[0], []).append(Tagged(g[1], number))
            case "assumption":
                assumptions.setdefault(g[0], _unquote(g[1]))
            case "test":
                tests.append(TestOutcome(g[0], g[1], g[2], _unquote(g[3]), number))
            case "not-a-test-outcome":
                not_a_test.setdefault(g[0], _unquote(g[1]))
            case "not-specified":
                not_specified.append((g[0], g[1], _unquote(g[2])))
            case "no-property":
                no_property.setdefault(g[0], _unquote(g[1]))
            case "shared":
                shared.setdefault(g[0], []).append(Tagged(g[1], number))
            case "no-invariant":
                no_invariant.setdefault(g[0], _unquote(g[1]))
            case "one-at-a-time":
                tie = CodeTie(g[1], g[2], _unquote(g[3]), number)
                one_at_a_time.setdefault(g[0], (tie, _unquote(g[4])))
            case "not-expressible":
                not_expressible.setdefault(g[0], _unquote(g[1]))
            case "exit-not-modelled":
                exit_not_modelled.append(
                    (CodeTie(g[0], g[1], _unquote(g[2]), number), _unquote(g[3]))
                )
            case "open":
                opened.append((g[0], g[1], _unquote(g[2])))
            case "not-kept":
                not_kept.append(_unquote(g[0]))
            case _:  # nothing
                nothing = _unquote(g[0]) if nothing is None else nothing

    return SpecTags(
        model=_frozen(model),
        code={element: tuple(ties) for element, ties in code.items()},
        files=_frozen(files),
        requirement=_frozen(requirement),
        unstated=_frozen(unstated),
        says=_frozen(says),
        bound=_frozen(bound),
        premise=_frozen(premise),
        assumptions=assumptions,
        tests=tuple(tests),
        not_a_test_outcome=not_a_test,
        not_specified=tuple(not_specified),
        nothing=nothing,
        no_property=no_property,
        shared=_frozen(shared),
        no_invariant=no_invariant,
        one_at_a_time=one_at_a_time,
        not_expressible=not_expressible,
        exit_not_modelled=tuple(exit_not_modelled),
        open=tuple(opened),
        not_kept=tuple(not_kept),
        unreadable=tuple(unreadable),
    )
