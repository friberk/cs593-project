"""What a specification turn starts from, read by code out of the model and the code graph (plan
"Taming the turns", group 4, g4.16): the part's code files and the symbols the graph has in them,
the calls inside the part and across its boundary, its actions as the generator reads them, its
ports, the requirements its part or its system satisfies, its own test files and the verdicts the
checks have given so far. `mage_modeling.evidence` words it. No IO.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal

from mage_core.index.graph import CodeGraph, GraphNode
from mage_core.sysml import ActionAttribute, ModelFacts, Source, SuccessionGuard

from mage_modeling.cases import whose_test
from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs.generate import specified_here
from mage_modeling.specs.names import short_name
from mage_modeling.specs.skeleton import GENERATED_KINDS, FreeGuard, free_guards
from mage_modeling.specs.verdicts import Verdict

_CALLS = frozenset({"calls", "indirect_call"})
_SUFFIX = ".sysml"


@dataclass(frozen=True)
class Symbol:
    """A symbol of a code file, as the graph has it."""

    label: str
    line: int | None


@dataclass(frozen=True)
class CodeFile:
    path: str
    symbols: tuple[Symbol, ...]  # by line, then label


@dataclass(frozen=True)
class CallEnd:
    label: str
    file: str


@dataclass(frozen=True)
class Call:
    """A relation of the graph that calls: `calls`, or `indirect_call`."""

    source: CallEnd
    target: CallEnd
    relation: str


@dataclass(frozen=True)
class StepContext:
    """A step of a performed action. `generated` is the action the generator writes for it
    (`<Action>_<step>`, for an accept and a send), None for any other step."""

    name: str
    kind: str
    generated: str | None
    port: str | None  # the action's port parameter an accept or a send goes through
    payload: str | None
    payload_name: str | None
    sends: str | None


@dataclass(frozen=True)
class SuccessionContext:
    source: str
    target: str
    guard: SuccessionGuard | None
    free: str | None = None  # what of its guard MAGE's generated actions leave a free choice


@dataclass(frozen=True)
class ActionContext:
    definition: str  # the action definition
    performed_as: tuple[str, ...]  # the part's performs of it, by qualified name
    steps: tuple[StepContext, ...]  # in the model's order
    successions: tuple[SuccessionContext, ...]
    attributes: tuple[ActionAttribute, ...]


@dataclass(frozen=True)
class ElementContext:
    """What a port carries, from the part's side: `in` is taken in and `out` is sent."""

    name: str
    direction: Literal["in", "out", "inout"]
    kind: str
    type: str | None


@dataclass(frozen=True)
class PortContext:
    name: str
    definition: str
    conjugated: bool
    elements: tuple[ElementContext, ...]


@dataclass(frozen=True)
class RequirementContext:
    """A requirement satisfied by the part or its system: its definition (`name`), its quoted
    sources and the requirement usages typed by it (`usages`, what `@requirement` accepts)."""

    name: str
    sources: tuple[Source, ...]
    usages: tuple[str, ...] = ()


@dataclass(frozen=True)
class OwnTest:
    """A test file the part owns, and how many relations it has with each part it reaches."""

    path: str
    reaches: tuple[tuple[str, int], ...]  # the most first, then by name


@dataclass(frozen=True)
class SpecContext:
    part: str
    files: tuple[CodeFile, ...]
    inside: tuple[Call, ...]  # between two of the part's files
    into: tuple[Call, ...]  # from outside the part to it
    out_of: tuple[Call, ...]  # from the part to outside
    actions: tuple[ActionContext, ...]
    ports: tuple[PortContext, ...]
    requirements: tuple[RequirementContext, ...]
    tests: tuple[OwnTest, ...]
    verdicts: tuple[Verdict, ...]
    free: tuple[FreeGuard, ...] = ()
    # the guards the generated actions of the turn's specifications leave a free choice


def spec_context(
    part: str,
    facts: ModelFacts,
    graph: CodeGraph,
    tests: Collection[str],
    test_reach: Mapping[str, Mapping[str, int]],
    verdicts: Collection[Verdict],
) -> SpecContext:
    """What the turn of the part definition `part` starts from. `tests` are the test files of the
    frozen index, left out of the part's code; `test_reach` is each test file's relations by part
    definition (`CheckInput.test_reach`); `verdicts` are those the checks have given so far (of
    any part: the part's own are kept). The same input gives the same context, whatever the order
    of the graph."""
    code = frozenset(n.file for n in graph.nodes if n.file is not None) - frozenset(tests)
    held = _files(facts, part, code)
    inside, into, out_of = _calls(graph, held, frozenset(tests))
    return SpecContext(
        part=part,
        files=_code_files(graph, held),
        inside=inside,
        into=into,
        out_of=out_of,
        actions=_actions(facts, part),
        ports=_ports(facts, part),
        requirements=satisfied_requirements(facts, part),
        tests=_own_tests(facts, part, code, tests, test_reach),
        verdicts=tuple(v for v in verdicts if v.part == part),
        free=tuple(found for here in specified_here(part, facts) for found in _free(here, facts)),
    )


def _files(facts: ModelFacts, definition: str, code: frozenset[str]) -> frozenset[str]:
    """The files of `code` the definition's realization patterns match; a malformed pattern
    matches nothing here (`pattern-invalid` reports it)."""
    found = frozenset[str]()
    for element in facts.elements:
        if element.qualified_name != definition:
            continue
        for pattern in element.realizations:
            try:
                found |= matched(pattern, code)
            except PatternError:
                continue
    return found


def _code_files(graph: CodeGraph, held: frozenset[str]) -> tuple[CodeFile, ...]:
    symbols: dict[str, list[Symbol]] = defaultdict(list)
    for node in graph.nodes:
        if node.file in held and node.kind not in ("file", "external"):
            symbols[node.file].append(Symbol(node.label, node.line))
    return tuple(
        CodeFile(path, tuple(sorted(found, key=lambda s: (s.line or 0, s.label))))
        for path, found in sorted(symbols.items())
    )


def _calls(
    graph: CodeGraph, held: frozenset[str], tests: frozenset[str]
) -> tuple[tuple[Call, ...], tuple[Call, ...], tuple[Call, ...]]:
    nodes: dict[str, GraphNode] = {n.id: n for n in graph.nodes}
    inside: set[Call] = set()
    into: set[Call] = set()
    out_of: set[Call] = set()
    for relation in graph.relations:
        if relation.relation not in _CALLS:
            continue
        source, target = nodes.get(relation.source), nodes.get(relation.target)
        if source is None or target is None or source.file is None or target.file is None:
            continue  # an end that is no code file's: an external
        if source.file in tests or target.file in tests:
            continue
        in_source, in_target = source.file in held, target.file in held
        if not (in_source or in_target):
            continue
        call = Call(
            CallEnd(source.label, source.file),
            CallEnd(target.label, target.file),
            relation.relation,
        )
        (inside if in_source and in_target else out_of if in_source else into).add(call)
    return _sorted(inside), _sorted(into), _sorted(out_of)


def _sorted(calls: set[Call]) -> tuple[Call, ...]:
    return tuple(
        sorted(
            calls,
            key=lambda c: (
                c.source.file,
                c.source.label,
                c.target.file,
                c.target.label,
                c.relation,
            ),
        )
    )


def _free(part: str, facts: ModelFacts) -> tuple[FreeGuard, ...]:
    """The guards the part's generated actions leave free; none for no part definition."""
    known = any(e.qualified_name == part and e.kind == "part def" for e in facts.elements)
    return free_guards(part, facts) if known else ()


def _actions(facts: ModelFacts, part: str) -> tuple[ActionContext, ...]:
    free = {(f.source, f.target): f.text for f in _free(part, facts)}
    performs: dict[str, list[str]] = defaultdict(list)
    for perform in facts.performs:
        if perform.performer == part and perform.action:
            performs[perform.action].append(perform.name)
    found: list[ActionContext] = []
    for action in sorted(performs):
        steps = tuple(
            StepContext(
                step.name,
                step.kind,
                f"{short_name(action)}_{step.name}" if step.kind in GENERATED_KINDS else None,
                None if step.via is None else short_name(step.via),
                step.payload,
                step.payload_name,
                step.sends,
            )
            for step in facts.steps
            if step.action == action
        )
        successions = tuple(
            SuccessionContext(
                s.source,
                s.target,
                s.guard,
                free.get((f"{action}::{s.source}", f"{action}::{s.target}")),
            )
            for s in facts.successions
            if s.action == action
        )
        attributes = tuple(a for a in facts.attributes if a.action == action)
        found.append(
            ActionContext(action, tuple(sorted(performs[action])), steps, successions, attributes)
        )
    return tuple(found)


_FLIPPED: dict[Literal["in", "out", "inout"], Literal["in", "out", "inout"]] = {
    "in": "out",
    "out": "in",
    "inout": "inout",
}


def _ports(facts: ModelFacts, part: str) -> tuple[PortContext, ...]:
    found: list[PortContext] = []
    for typing in facts.ports:
        owner, _, name = typing.port.rpartition("::")
        if owner != part:
            continue
        elements = tuple(
            ElementContext(
                feature.name,
                _FLIPPED[feature.direction] if typing.conjugated else feature.direction,
                feature.kind,
                feature.type,
            )
            for feature in facts.directed
            if feature.owner == typing.definition and feature.kind in ("item", "attribute")
        )
        found.append(PortContext(name, typing.definition, typing.conjugated, elements))
    return tuple(sorted(found, key=lambda p: p.name))


def _system(facts: ModelFacts) -> str | None:
    """The system's part definition: `<Name>::<Name>` declared in the model's one file at its
    top, `<Name>.sysml`."""
    for element in facts.elements:
        stem = element.document.removesuffix(_SUFFIX)
        if (
            element.kind == "part def"
            and "/" not in element.document
            and element.qualified_name == f"{stem}::{stem}"
        ):
            return element.qualified_name
    return None


def satisfied_requirements(facts: ModelFacts, part: str) -> tuple[RequirementContext, ...]:
    """The requirements `part` or its system satisfies, by name, each with its sources and its
    usages: what the part's specification owes a property for, or a reason (rulings R43)."""
    by = {part, _system(facts)} - {None}
    kinds = {e.qualified_name: e.kind for e in facts.elements}
    sources = {e.qualified_name: e.sources for e in facts.elements if e.kind == "requirement def"}
    usages: dict[str, list[str]] = {}
    for usage, definition in sorted(facts.references):
        if kinds.get(usage) == "requirement":
            usages.setdefault(definition, []).append(usage)
    names = {s.requirement for s in facts.satisfactions if s.by in by}
    return tuple(
        RequirementContext(
            name,
            sources.get(name, ()),
            (name,) if kinds.get(name) == "requirement" else tuple(usages.get(name, ())),
        )
        for name in sorted(names)
    )


def _own_tests(
    facts: ModelFacts,
    part: str,
    code: frozenset[str],
    tests: Collection[str],
    test_reach: Mapping[str, Mapping[str, int]],
) -> tuple[OwnTest, ...]:
    parts = {part, *(p for reach in test_reach.values() for p in reach)}
    held = {p: _files(facts, p, code) for p in sorted(parts)}
    groups = {p: files for p, files in held.items() if files}
    found: list[OwnTest] = []
    for test in sorted(tests):
        reach = test_reach.get(test, {})
        if whose_test(reach, groups) != part:
            continue
        reaches = sorted(((p, n) for p, n in reach.items() if n), key=lambda e: (-e[1], e[0]))
        found.append(OwnTest(test, tuple(reaches)))
    return tuple(found)
