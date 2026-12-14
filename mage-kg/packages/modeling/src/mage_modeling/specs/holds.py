"""The rules that hold a part's TLA+ specification to the model and to the code graph (plan "Taming
the turns", group 4). Pure functions over the checker's reading of a module, the tags its files
carry, the model's facts, the frozen graph and the text of the code files; no IO.

`element_problems` is the ties of every element: that code's own files are what code writes, that
every element names what it is in the model and, where it is the agent's, what it is in the code,
and that every property states a requirement or says why it states none.

`graph_problems` is the graph's own rules over every part's specification: each relation across a
leaf part's boundary is answered, the two actions of each crossing of a joined port cite code the
graph relates (unless the joining states why the graph does not see it), and each test file of a
part has an outcome or a reason; `crossings` gives each crossing with how the graph relates it,
for the trace.
"""

import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.specs import SpecOperator, SpecReading
from mage_core.sysml import ModelFacts, PortTyping, Step, SysmlDocument

from mage_modeling.cases import whose_test
from mage_modeling.patterns import PatternError, matched
from mage_modeling.problems import Problem, ProblemCode
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.layout import own_files
from mage_modeling.specs.names import own_module, short_name, symbol_token
from mage_modeling.specs.skeleton import GENERATED_KINDS, port_elements
from mage_modeling.specs.tags import CodeTie, SpecTags, Tagged

_RESERVED = frozenset({"agentVars", "AgentInit", "AgentNext"})
_RESERVED_PREFIXES = ("Bound_", "Scenario_", "TestBound_", "Outcome_")
_RESERVED_SUFFIXES = ("_Guard", "_Effect")
type _Refuse = Callable[[ProblemCode, int | None, str], None]
"""What a rule reports a problem with: its code, the line it lies at (None: the file) and its
message."""

_FILL = "Fill.tla"
_SYSTEM = "System.tla"
_INSTANCE = re.compile(r"^(\w+) == INSTANCE (\w+) WITH\n((?:[ \t]+.*\n?)+)", re.MULTILINE)
_SUBSTITUTION = re.compile(r"^\s*(\w+)\s*<-\s*(\w+)\s*,?\s*$")


def element_problems(
    spec: PartSpec,
    tags: SpecTags,
    facts: ModelFacts,
    graph: CodeGraph,
    texts: Mapping[str, str],
    generated: Mapping[str, str],
) -> list[Problem]:
    """The problems of a part's specification that lie in its elements, sorted. Each problem's
    `where` is the part's `Fill` file and a line: the tag's, or the operator's. A specification the
    checker could not read (`spec.reading is None`) is held only to what its tags say."""
    fill = _fill_path(spec)
    problems: list[Problem] = []

    def refuse(code: ProblemCode, line: int | None, message: str) -> None:
        problems.append(Problem(code, fill if line is None else f"{fill}:{line}", message))

    own = _own_generated(spec, fill, generated)
    _generated_changed(spec, own, refuse)
    _model_ties_exist(tags, {e.qualified_name for e in facts.elements}, refuse)
    _code_ties_hold(tags, _CodeIndex(graph, texts), refuse)
    if spec.reading is not None:
        renamed, _ = instance_renaming(spec)
        _elements_are_tied(spec.reading, tags, facts, own, frozenset(renamed), refuse)
    return sorted(problems, key=lambda p: (p.code, p.where, p.message))


def instance_renaming(part: PartSpec) -> tuple[dict[str, list[tuple[str, str]]], frozenset[str]]:
    """Read the `INSTANCE ... WITH` substitutions of the part's `<N>System.tla`, if it has one:
    each leaf's variable is renamed to the composition's (the two ends of a connection share one).
    Gives the composition's variable to the `(leaf module, leaf variable)` pairs it stands for, and
    the leaf modules."""
    found: dict[str, list[tuple[str, str]]] = {}
    leaves: set[str] = set()
    for file in part.files:
        if not file.path.endswith(_SYSTEM):
            continue
        for instance, module, body in _INSTANCE.findall(file.text):
            if instance != module:  # `Bounds_<Leaf>` reads a Fill's bounds, no variable
                continue
            leaves.add(module)
            for line in body.splitlines():
                match = _SUBSTITUTION.match(line)
                if match and match[2] != match[1]:
                    found.setdefault(match[2], []).append((module, match[1]))
    return found, frozenset(leaves)


def _fill_path(spec: PartSpec) -> str:
    for file in spec.files:
        if file.path.endswith(_FILL):
            return file.path
    return f"{spec.module}{_FILL}"


def _own_generated(spec: PartSpec, fill: str, generated: Mapping[str, str]) -> dict[str, str]:
    """The generated paths of this part's module, read as the part's files are (`own_files`):
    its run module, its state, its composition and its configurations, in its Fill's folder. A
    file of another folder is another part's, whatever its name (a system named `PaymentsSystem`
    has its run module where a composition of `Payments` would be named)."""
    given = [SysmlDocument(path, text) for path, text in generated.items()]
    return {file.path: file.text for file in own_files(spec.module, fill, given)}


def _generated_changed(spec: PartSpec, own: Mapping[str, str], refuse: _Refuse) -> None:
    present = {file.path: file.text for file in spec.files}
    for path, text in sorted(own.items()):
        if path not in present:
            refuse("spec-generated-changed", None, f"{path} is missing: code writes it.")
        elif present[path] != text:
            refuse(
                "spec-generated-changed",
                None,
                f"{path} is not what code writes: only the Fill file is yours to change.",
            )


def _model_ties_exist(tags: SpecTags, names: set[str], refuse: _Refuse) -> None:
    for element, ties in tags.model.items():
        for tie in ties:
            if tie.text not in names:
                refuse(
                    "spec-model-unknown",
                    tie.line,
                    f"{element}: @model names {tie.text}, which is no element of the model.",
                )


# The code ties


class _CodeIndex:
    """The graph's nodes by file and the text of the code files."""

    def __init__(self, graph: CodeGraph, texts: Mapping[str, str]) -> None:
        self.texts = texts
        self.nodes = graph.nodes
        self.relations = graph.relations
        self.by_file: dict[str, list[GraphNode]] = defaultdict(list)
        for node in graph.nodes:
            if node.file is not None:
                self.by_file[node.file].append(node)

    def placed(self, path: str, symbol: str) -> list[tuple[GraphNode, int, int]]:
        """The nodes of the file that `symbol` names, each with its line range `(first, end)`
        (exclusive); a file's own node, or a node with no line, holds the whole file."""
        out: list[tuple[GraphNode, int, int]] = []
        for node in self.by_file[path]:
            if not _names(node, symbol, path):
                continue
            if node.kind == "file" or node.line is None:
                out.append((node, 0, _END))
                continue
            end = (node.end_line if node.end_line is not None else node.line) + 1
            out.append((node, node.line, end))
        return out

    def extents(self, path: str, symbol: str) -> list[tuple[int, int]]:
        return [(first, end) for _, first, end in self.placed(path, symbol)]

    def tokens(self, path: str) -> tuple[str, ...]:
        """The symbol tokens `_names` accepts for `path`, unique and sorted."""
        found: set[str] = set()
        for node in self.by_file.get(path, ()):
            if node.kind == "file":
                found.add(PurePosixPath(path).name)
                if node.label:
                    found.add(node.label)
            else:
                token = symbol_token(node.label)
                if token:
                    found.add(token)
        return tuple(sorted(found))


_END = 10**9


def _names(node: GraphNode, symbol: str, path: str) -> bool:
    if node.kind == "file":
        return symbol in (node.label, PurePosixPath(path).name)
    return symbol_token(node.label) == symbol


def occurrences(quote: str, text: str) -> list[tuple[int, int]]:
    """The first and last line of each place `quote` is in `text`, white space collapsed: the
    occurrence check of a `@code` tie, and of the quote of a review's objection."""
    wanted = " ".join(quote.split())
    if not wanted:
        return []
    tokens = [(m.start(), m.group()) for m in re.finditer(r"\S+", text)]
    newlines = [m.start() for m in re.finditer(r"\n", text)]
    collapsed = " ".join(token for _, token in tokens)
    starts: list[int] = []
    lines: list[int] = []
    offset = 0
    for start, token in tokens:
        starts.append(offset)
        lines.append(bisect_right(newlines, start) + 1)
        offset += len(token) + 1
    found: list[tuple[int, int]] = []
    at = collapsed.find(wanted)
    while at != -1:
        first = lines[bisect_right(starts, at) - 1]
        last = lines[bisect_right(starts, at + len(wanted) - 1) - 1]
        found.append((first, last))
        at = collapsed.find(wanted, at + 1)
    return found


def _code_ties_hold(tags: SpecTags, index: _CodeIndex, refuse: _Refuse) -> None:
    for element, ties in tags.code.items():
        for tie in ties:
            _code_tie_holds(element, tie, index, refuse)
    for variable, (tie, _) in tags.one_at_a_time.items():  # the lock or the single caller
        _code_tie_holds(variable, tie, index, refuse, tag="@one-at-a-time")


def _code_tie_holds(
    element: str, tie: CodeTie, index: _CodeIndex, refuse: _Refuse, *, tag: str = "@code"
) -> None:
    where = f"{element}: {tag} {tie.path} {tie.symbol}"
    if tie.path not in index.by_file:
        refuse("spec-code-path", tie.line, f"{where}: {tie.path} is no code file of the graph.")
        return
    extents = index.extents(tie.path, tie.symbol)
    if not extents:
        accepted = ", ".join(index.tokens(tie.path))
        tail = f" Accepted symbols in {tie.path}: {accepted}." if accepted else ""
        refuse(
            "spec-code-symbol",
            tie.line,
            f"{where}: the graph has no node {tie.symbol} in {tie.path}.{tail}",
        )
        return
    text = index.texts.get(tie.path)
    found = [] if text is None else occurrences(tie.quote, text)
    if not found:
        refuse("spec-code-quote", tie.line, f"{where}: the quote is not in {tie.path}.")
        return
    if not any(first <= start and last < end for first, end in extents for start, last in found):
        refuse(
            "spec-code-outside",
            tie.line,
            f"{where}: the quote is in {tie.path}, but outside {tie.symbol}.",
        )


def resolve_code_ties(
    graph: CodeGraph, texts: Mapping[str, str], ties: Iterable[CodeTie]
) -> dict[CodeTie, tuple[GraphNode, ...]]:
    """The graph nodes each tie names, where the tie holds (the rules of `spec-code-path`,
    `-symbol`, `-quote` and `-outside`): the nodes whose own extent holds the quote. A tie any of
    those rules refuses resolves to no node."""
    index = _CodeIndex(graph, texts)
    resolved: dict[CodeTie, tuple[GraphNode, ...]] = {}
    for tie in ties:
        text = texts.get(tie.path)
        found = [] if text is None else occurrences(tie.quote, text)
        resolved[tie] = tuple(
            node
            for node, first, end in index.placed(tie.path, tie.symbol)
            if any(first <= start and last < end for start, last in found)
        )
    return resolved


# The elements


@dataclass(frozen=True)
class _Element:
    name: str
    line: int | None  # the operator's line, where the element is one
    needs_code: bool


def _elements_are_tied(
    reading: SpecReading,
    tags: SpecTags,
    facts: ModelFacts,
    own: Mapping[str, str],
    renamed: frozenset[str],
    refuse: _Refuse,
) -> None:
    """Every element needs its ties, but a composition's variable that renames a leaf's
    (`Checkout_answered` for Checkout's `answered`) is tied through the leaf: the leaf's own tag
    is its one tie, held by the leaf's check, and the trace follows the rename to it."""
    declared = _Declared.of(text for path, text in sorted(own.items()) if path.endswith(".tla"))
    # its own composition module, `<N>System.tla`: a leaf named `BillingSystem` is none
    composition = any(PurePosixPath(path).name == f"{reading.module}{_SYSTEM}" for path in own)
    operators = {op.name: op for op in reading.operators}
    requirements = {e.qualified_name for e in facts.elements if e.kind == "requirement"}

    needed: list[_Element] = [_Element(reading.module, None, False)]
    for variable in reading.variables:
        if variable in renamed:
            continue
        generated = variable in declared.variables
        needed.append(_Element(variable, None, not generated or variable.startswith("ch_")))
    for constant in reading.constants:
        if constant not in declared.constants:
            needed.append(_Element(constant, None, True))
    for action in _generated_actions(operators, facts, declared):
        needed.append(_Element(action.name, action.line, not composition))
    agent_actions = _agent_actions(operators, declared)
    for action in agent_actions:
        needed.append(_Element(action.name, action.line, True))
    properties = _properties(reading, declared, agent_actions)

    for element in sorted(needed, key=lambda e: e.name):
        _tied(element, tags, refuse)
    for prop in properties:
        _tied(_Element(prop.name, prop.line, False), tags, refuse)
        _states_a_requirement(prop, tags, requirements, refuse)


def _tied(element: _Element, tags: SpecTags, refuse: _Refuse) -> None:
    name = element.name
    if not tags.model.get(name):
        refuse("spec-tie-missing", element.line, f"{name} has no @model tie.")
    if element.needs_code and not tags.code.get(name) and not tags.bound.get(name):
        refuse(
            "spec-tie-missing",
            element.line,
            f"{name} has no @code tie (or a @bound with a reason, for a bound of the checking).",
        )


def _states_a_requirement(
    prop: SpecOperator, tags: SpecTags, requirements: set[str], refuse: _Refuse
) -> None:
    name = prop.name
    stated = tags.requirement.get(name, ())
    unknown = [t for t in stated if t.text not in requirements]
    if requirements:
        available = f" Requirement usages in the model: {', '.join(sorted(requirements))}."
    else:
        available = " The model has no requirement usages (use @unstated with a reason and @says)."
    for tie in unknown:
        refuse(
            "spec-property-untied",
            tie.line,
            f"{name}: @requirement names {tie.text}, which is no requirement usage of the "
            f"model.{available}",
        )
    if unknown or any(t.text in requirements for t in stated):
        return
    reason = _filled(tags.unstated.get(name, ()))
    says = _filled(tags.says.get(name, ()))
    if not (reason and says):
        refuse(
            "spec-property-untied",
            prop.line,
            f"{name} states no requirement: give it a @requirement of the model, or an "
            "@unstated with a reason and a @says.",
        )


def _filled(ties: Iterable[Tagged]) -> bool:
    return any(t.text.strip().strip('"').strip() for t in ties)


@dataclass(frozen=True)
class _Declared:
    constants: frozenset[str]
    variables: frozenset[str]
    operators: frozenset[str]

    @staticmethod
    def of(texts: Iterable[str]) -> _Declared:
        constants: set[str] = set()
        variables: set[str] = set()
        operators: set[str] = set()
        for text in texts:
            into: set[str] | None = None
            for raw in text.splitlines():
                line = raw.split("\\*")[0].rstrip()
                if into is not None:
                    into.update(_names_in(line))
                    if not line.endswith(","):
                        into = None
                    continue
                head = re.match(r"^(CONSTANTS?|VARIABLES?)\s+(.*)$", line)
                if head:
                    into = constants if head[1].startswith("C") else variables
                    into.update(_names_in(head[2]))
                    if not line.endswith(","):
                        into = None
                    continue
                op = re.match(r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*==", line)
                if op:
                    operators.add(op[1])
        return _Declared(frozenset(constants), frozenset(variables), frozenset(operators))


def declared_names(text: str) -> frozenset[str]:
    """The constants, variables and operators one TLA+ module declares, read as the checks read
    them (`_Declared`)."""
    declared = _Declared.of([text])
    return declared.constants | declared.variables | declared.operators


def _names_in(text: str) -> list[str]:
    return [name for name in (part.strip() for part in text.split(",")) if name]


def _generated_actions(
    operators: Mapping[str, SpecOperator], facts: ModelFacts, declared: _Declared
) -> list[SpecOperator]:
    """The operators code writes for the model's accepts, sends and steps with no body,
    `<Action>_<step>`."""
    names = {
        f"{step.action.rsplit('::', 1)[-1]}_{step.name}"
        for step in facts.steps
        if step.kind in GENERATED_KINDS
    }
    return [operators[n] for n in sorted(names) if n in declared.operators and n in operators]


def _is_plumbing(name: str) -> bool:
    return (
        name in _RESERVED
        or name.startswith(_RESERVED_PREFIXES)
        or name.endswith(_RESERVED_SUFFIXES)
    )


def _agent_actions(
    operators: Mapping[str, SpecOperator], declared: _Declared
) -> list[SpecOperator]:
    """The operators the agent's `AgentNext` calls that its own file defines."""
    next_ = operators.get("AgentNext")
    if next_ is None:
        return []
    return [
        operators[name]
        for name in sorted(next_.calls)
        if name in operators and name not in declared.operators and not _is_plumbing(name)
    ]


def _properties(
    reading: SpecReading, declared: _Declared, agent_actions: list[SpecOperator]
) -> list[SpecOperator]:
    """The operators of the agent's own file that are none of its plumbing, none of its actions
    and are called by no other operator: what is left is checked as a property."""
    called = {call for op in reading.operators for call in op.calls}
    actions = {a.name for a in agent_actions}
    return sorted(
        (
            op
            for op in reading.operators
            if op.name not in declared.operators
            and not _is_plumbing(op.name)
            and op.name not in actions
            and op.name not in called
        ),
        key=lambda op: (op.line, op.name),
    )


# The graph's own rules

_CALLS = frozenset({"calls", "indirect_call"})

type Level = Literal["symbol", "file", "none"]
"""How the graph relates the code two actions cite: a relation between the cited symbols
themselves (either way, any relation), else one between their files, else none."""


@dataclass(frozen=True)
class SpecCrossing:
    """A sending action and the receiving action across one joined port, each as `(part, action)`,
    and how the graph relates the code they cite."""

    joining: str
    sender: tuple[str, str]
    receiver: tuple[str, str]
    level: Level
    stated: str | None = None
    # the reason of the joining's `Mage::NotInGraph` when it has one that is not blank: the code
    # joins the two out of the graph's sight, so the crossing is taken on that reason, not on the
    # graph; None for an ordinary joining


def graph_problems(
    specs: SpecInputs,
    tags: Mapping[str, SpecTags],
    facts: ModelFacts,
    tests: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]],
) -> list[Problem]:
    """The problems of the parts' specifications that the code graph shows, sorted: the boundary
    of each leaf part, the crossings of the joined ports and each part's test outcomes. `tags`
    holds the tags of each part's `Fill` file, by part definition; `test_reach` is each test
    file's relations by part definition (`CheckInput.test_reach`), counted at least against the
    parts that have a specification. Each problem lies in the `Fill` file of the part whose
    agent answers it."""
    index = _CodeIndex(specs.graph, specs.texts)
    code = frozenset(index.by_file) - tests
    files = {part: _files(facts, part, code) for part in _candidates(specs, test_reach)}
    files = {part: held for part, held in files.items() if held}
    problems: list[Problem] = []
    for spec in specs.parts:
        part_tags = tags.get(spec.part, SpecTags())
        fill = _fill_path(spec)

        def refuse(code_: ProblemCode, line: int | None, message: str, fill: str = fill) -> None:
            problems.append(Problem(code_, fill if line is None else f"{fill}:{line}", message))

        if is_own(spec):  # a part's own actions: a leaf's boundary, at the code that is its own
            _boundary(
                spec, part_tags, facts, index, _own_files(facts, spec.part, code), tests, refuse
            )
            continue  # the part's test outcomes are its composition's
        if _is_leaf(facts, spec.part):
            held = files.get(spec.part, frozenset())
            _boundary(spec, part_tags, facts, index, held, tests, refuse)
        owned = frozenset(t for t in tests if whose_test(test_reach.get(t, {}), files) == spec.part)
        _test_outcomes(part_tags, owned, tests, index, refuse)
    fills = _action_fills(specs)
    for crossing in crossings(specs, tags, facts):
        if crossing.level != "none" or crossing.stated is not None:
            continue
        part, action = crossing.sender
        ties = tags[part].code.get(action, ())
        line = ties[0].line if ties else None
        fill = fills[part]
        problems.append(
            Problem(
                "spec-crossing-unrelated",
                fill if line is None else f"{fill}:{line}",
                f"{action} sends across {crossing.joining} to {crossing.receiver[1]} of "
                f"{crossing.receiver[0]}, but the graph relates neither the code they cite nor "
                "their files: cite the code that sends it and the code that takes it in.",
            )
        )
    return sorted(problems, key=lambda p: (p.code, p.where, p.message))


def crossings(
    specs: SpecInputs, tags: Mapping[str, SpecTags], facts: ModelFacts
) -> tuple[SpecCrossing, ...]:
    """Every pair of a sending action and a receiving action across each joined port, of parts
    that have a specification, with how the graph relates the code each cites and the joining's
    stated reason for a join the graph does not see (`SpecCrossing.stated`), sorted. A pair one
    of whose actions cites no code is left out: its element's ties report it."""
    index = _CodeIndex(specs.graph, specs.texts)
    specified = {spec.part for spec in specs.parts if spec.part in tags}
    found: set[SpecCrossing] = set()
    for joining in facts.joinings:
        one, other = joining.ports
        if one is None or other is None:
            continue
        ends = (_reached(facts, one), _reached(facts, other))
        stated = joining.not_in_graph if (joining.not_in_graph or "").strip() else None
        for side in (0, 1):
            for sender, sending, sent_on in _actions_at(facts, ends[side], "send"):
                for receiver, receiving, taken_on in _actions_at(facts, ends[1 - side], "accept"):
                    if sender == receiver or not {sender, receiver} <= specified:
                        continue
                    if None not in (sent_on, taken_on) and sent_on != taken_on:
                        continue  # two messages of two elements: no channel joins them
                    sent = _cited(tags[sender].code.get(sending, ()), index)
                    taken = _cited(tags[receiver].code.get(receiving, ()), index)
                    if not sent or not taken:
                        continue
                    level = _level(sent, taken, index, specs.graph.relations)
                    found.add(
                        SpecCrossing(
                            joining.qualified_name,
                            (sender, sending),
                            (receiver, receiving),
                            level,
                            stated,
                        )
                    )
    return tuple(sorted(found, key=lambda c: (c.joining, c.sender, c.receiver)))


def is_own(spec: PartSpec) -> bool:
    """Whether `spec` is the module of a part with pieces' own actions (`names.own_module`,
    rulings R40), beside the part's composition."""
    return spec.module == own_module(spec.part) != short_name(spec.part)


def action_specs(parts: Iterable[PartSpec]) -> dict[str, PartSpec]:
    """The specification each part's actions lie in, by part: a leaf's own, and for a part with
    pieces that performs, its own module's (`is_own`), never its composition's."""
    return {spec.part: spec for spec in sorted(parts, key=is_own)}


def _action_fills(specs: SpecInputs) -> dict[str, str]:
    """The Fill each part's actions' ties lie in, by part (`action_specs`)."""
    return {part: _fill_path(spec) for part, spec in action_specs(specs.parts).items()}


def _own_files(facts: ModelFacts, part: str, code: frozenset[str]) -> frozenset[str]:
    """The code files of a part with pieces that are its own: those its realization patterns
    match and no piece's do."""
    types = dict(facts.references)
    pieces = {
        types[e.qualified_name]
        for e in facts.elements
        if e.kind == "part"
        and e.qualified_name.rsplit("::", 1)[0] == part
        and e.qualified_name in types
    }
    held = frozenset[str]().union(*(_files(facts, piece, code) for piece in pieces))
    return _files(facts, part, code) - held


def _candidates(specs: SpecInputs, test_reach: Mapping[str, Mapping[str, int]]) -> set[str]:
    """The parts a test file may belong to: those with a specification and those it is counted
    against."""
    return {spec.part for spec in specs.parts} | {
        part for reach in test_reach.values() for part in reach
    }


def _files(facts: ModelFacts, definition: str, code: frozenset[str]) -> frozenset[str]:
    """The code files the definition's realization patterns match; a malformed one matches
    nothing here (`pattern-invalid` reports it)."""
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


def _is_leaf(facts: ModelFacts, definition: str) -> bool:
    """Whether the definition has no part usage of its own (no piece)."""
    prefix = f"{definition}::"
    return not any(
        e.kind == "part"
        and e.qualified_name.startswith(prefix)
        and "::" not in e.qualified_name[len(prefix) :]
        for e in facts.elements
    )


def _cited(ties: Iterable[CodeTie], index: _CodeIndex) -> set[str]:
    """The ids of the graph's nodes the ties name."""
    return {
        node.id
        for tie in ties
        for node in index.by_file.get(tie.path, ())
        if _names(node, tie.symbol, tie.path)
    }


def _actions(facts: ModelFacts, part: str, reading: SpecReading | None) -> set[str]:
    """The names of the part's actions in its specification: one per accept, send and step with
    no body of each action it performs (`<Action>_<step>`), and, where the checker read the
    module, the operators its `AgentNext` calls that are none of its plumbing."""
    performed = {p.action for p in facts.performs if p.performer == part and p.action}
    names = {
        f"{step.action.rsplit('::', 1)[-1]}_{step.name}"
        for step in facts.steps
        if step.action in performed and step.kind in GENERATED_KINDS
    }
    if reading is not None:
        for op in reading.operators:
            if op.name == "AgentNext":
                names |= {name for name in op.calls if not _is_plumbing(name)}
    return names


def _boundary(
    spec: PartSpec,
    tags: SpecTags,
    facts: ModelFacts,
    index: _CodeIndex,
    files: frozenset[str],
    tests: frozenset[str],
    refuse: _Refuse,
) -> None:
    cited: set[str] = set()
    for action in _actions(facts, spec.part, spec.reading):
        cited |= _cited(tags.code.get(action, ()), index)
    stated = [(s, t, r) for s, t, r in tags.not_specified]
    crossing = _across(index, files, tests)

    def pair(statement: tuple[str, str, str], source: GraphNode, target: GraphNode) -> bool:
        ends = {statement[0], statement[1]}
        return ends == {symbol_token(source.label), symbol_token(target.label)}

    for source, target, relation in crossing:
        if source.id in cited or target.id in cited:
            continue
        if any(pair(s, source, target) and s[2].strip() for s in stated):
            continue
        one, other = symbol_token(source.label), symbol_token(target.label)
        refuse(
            "spec-boundary-unanswered",
            None,
            f"{one} ({source.file}) {relation.relation} {other} ({target.file}) across the "
            "part's boundary, and no action cites either end: cite it in an action's @code, or "
            f'state why it is left out: \\* @not-specified {one} {other} "<reason>"',
        )
    for statement in stated:
        matching = [(s, t) for s, t, _ in crossing if pair(statement, s, t)]
        if not matching:
            why = "the graph has no call between them across the part's boundary"
        elif all(s.id in cited or t.id in cited for s, t in matching):
            why = "an action of the part cites it"
        else:
            continue
        refuse(
            "statement-unneeded",
            None,
            f"@not-specified {statement[0]} {statement[1]} is not needed: {why}. Remove it.",
        )


def _across(
    index: _CodeIndex, files: frozenset[str], tests: frozenset[str]
) -> list[tuple[GraphNode, GraphNode, GraphRelation]]:
    """The calls of the graph with one end in `files` and the other outside them, test files left
    out."""
    nodes = {node.id: node for node in index.nodes}
    found: list[tuple[GraphNode, GraphNode, GraphRelation]] = []
    for relation in index.relations:
        if relation.relation not in _CALLS:
            continue
        source, target = nodes.get(relation.source), nodes.get(relation.target)
        if source is None or target is None or source.file is None or target.file is None:
            continue
        if source.file in tests or target.file in tests:
            continue
        if (source.file in files) == (target.file in files):
            continue
        found.append((source, target, relation))
    return found


@dataclass(frozen=True)
class BoundaryRelation:
    """A call across a leaf part's boundary that its specification answers or states."""

    part: str
    source: GraphNode
    target: GraphNode
    relation: str
    answered_by: tuple[str, ...]  # the part's actions that cite either end, sorted
    unspecified: str | None  # the reason of a `@not-specified` that names the pair, if filled


def boundary_relations(
    specs: SpecInputs,
    tags: Mapping[str, SpecTags],
    facts: ModelFacts,
    tests: frozenset[str],
) -> tuple[BoundaryRelation, ...]:
    """The calls across the boundary of each leaf part that its specification answers (an action
    cites either end) or states (`@not-specified` with a reason), by the rules of
    `graph_problems`; one no action cites and no statement names is left out (it is a problem
    there), sorted. `tags` is as `graph_problems` takes it."""
    index = _CodeIndex(specs.graph, specs.texts)
    code = frozenset(index.by_file) - tests
    found: list[BoundaryRelation] = []
    for spec in specs.parts:
        part_tags = tags.get(spec.part)
        if part_tags is None or not (_is_leaf(facts, spec.part) or is_own(spec)):
            continue
        citing = {
            action: _cited(part_tags.code.get(action, ()), index)
            for action in _actions(facts, spec.part, spec.reading)
        }
        files = (
            _own_files(facts, spec.part, code) if is_own(spec) else _files(facts, spec.part, code)
        )
        for source, target, relation in _across(index, files, tests):
            ends = {source.id, target.id}
            answered = tuple(sorted(a for a, cited in citing.items() if cited & ends))
            ours = {symbol_token(source.label), symbol_token(target.label)}
            reason = next(
                (r for s, t, r in part_tags.not_specified if {s, t} == ours and r.strip()), None
            )
            if answered or reason is not None:
                found.append(
                    BoundaryRelation(spec.part, source, target, relation.relation, answered, reason)
                )
    return tuple(sorted(found, key=lambda b: (b.part, b.source.id, b.target.id)))


def _test_outcomes(
    tags: SpecTags,
    owned: frozenset[str],
    tests: frozenset[str],
    index: _CodeIndex,
    refuse: _Refuse,
) -> None:
    for outcome in tags.tests:
        name = f"Outcome_{outcome.outcome}"
        if outcome.path not in tests:
            refuse(
                "spec-code-path",
                outcome.line,
                f"{name}: @test {outcome.path} {outcome.symbol}: {outcome.path} is no test file.",
            )
            continue
        tie = CodeTie(outcome.path, outcome.symbol, outcome.quote, outcome.line)
        _code_tie_holds(name, tie, index, refuse, tag="@test")
    answered = {o.path for o in tags.tests} | {
        path for path, reason in tags.not_a_test_outcome.items() if reason.strip()
    }
    for test in sorted(owned - answered):
        refuse(
            "spec-test-outcome-missing",
            None,
            f"The test file {test} is the part's, and no @test names an outcome of it: add "
            f'\\* @test <outcome> {test} <test> "<quote>" with an Outcome_<outcome> the module '
            f'must reach, or state why it has none: \\* @not-a-test-outcome {test} "<reason>"',
        )
    for path in sorted(tags.not_a_test_outcome.keys() - owned):
        refuse(
            "statement-unneeded",
            None,
            f"@not-a-test-outcome {path} is not needed: {path} is no test file of the part. "
            "Remove it.",
        )


def _reached(facts: ModelFacts, port: str) -> set[tuple[str, str]]:
    """The ports `(definition, port name)` a joined port leads to: itself, and through every
    `bind` of it, the piece's port it is bound to, and on."""
    found: set[str] = set()
    todo = [port]
    while todo:
        current = todo.pop()
        if current in found:
            continue
        found.add(current)
        for bind in facts.binds:
            if current in bind.ports:
                todo.extend(p for p in bind.ports if p is not None and p != current)
    return {(p.rsplit("::", 1)[0], p.rsplit("::", 1)[-1]) for p in found if "::" in p}


def _actions_at(
    facts: ModelFacts, ports: set[tuple[str, str]], kind: str
) -> set[tuple[str, str, str | None]]:
    """The `(part, <Action>_<step>, element)` of each step of `kind` whose `via` is a port
    parameter that a perform of the part binds to one of `ports` (by name; a parameter it does
    not bind is the part's port of the same name), with the element of the port the step
    carries its message on (`_element`)."""
    typings = {typing.port: typing for typing in facts.ports}
    found: set[tuple[str, str, str | None]] = set()
    for perform in facts.performs:
        names = {name for part, name in ports if part == perform.performer}
        if not names or perform.action is None:
            continue
        bound = {param: short_name(feature or "") for param, feature in perform.bindings}
        for step in facts.steps:
            if step.action != perform.action or step.kind != kind or step.via is None:
                continue
            port = bound.get(short_name(step.via), short_name(step.via))
            if port in names:
                element = _element(facts, typings.get(f"{perform.performer}::{port}"), step)
                found.add(
                    (perform.performer, f"{step.action.rsplit('::', 1)[-1]}_{step.name}", element)
                )
    return found


def _element(facts: ModelFacts, typing: PortTyping | None, step: Step) -> str | None:
    """The element of the port a send or an accept carries its message on, as the skeleton
    finds its channel: the port's one element in the step's direction (`in` for an accept,
    `out` for a send, as the part sees its port), else the one of those whose type the step
    carries (an accept's payload, a send's `new` type). None where that tells no one element:
    the step is then compared with every step across, as before (rulings R34)."""
    if typing is None:
        return None
    direction = "in" if step.kind == "accept" else "out"
    found = [
        feature
        for feature, towards in port_elements(facts, typing.definition, typing.conjugated)
        if towards == direction
    ]
    if len(found) > 1:
        wanted = step.payload if step.kind == "accept" else _new_type(step.sends)
        found = [f for f in found if f.type == wanted] if wanted else []
    return found[0].name if len(found) == 1 else None


def _new_type(sends: str | None) -> str | None:
    """The type a send constructs (`new T`), or None for a send of anything else."""
    return sends.removeprefix("new ") if sends is not None and sends.startswith("new ") else None


def _level(
    sent: set[str], taken: set[str], index: _CodeIndex, relations: Iterable[GraphRelation]
) -> Level:
    files = {node.id: node.file for node in index.nodes}
    sent_files = {files.get(n) for n in sent} - {None}
    taken_files = {files.get(n) for n in taken} - {None}
    by_file = False
    for relation in relations:
        a, b = relation.source, relation.target
        if (a in sent and b in taken) or (a in taken and b in sent):
            return "symbol"
        fa, fb = files.get(a), files.get(b)
        if (fa in sent_files and fb in taken_files) or (fa in taken_files and fb in sent_files):
            by_file = True
    return "file" if by_file else "none"
