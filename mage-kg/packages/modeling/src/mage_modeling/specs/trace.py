"""The trace of the TLA+ specifications, as data (plan "Taming the turns", group 4): from a
requirement to the properties that state it, the variables they read, the actions that write them,
those actions' elements of the model and the code they are tied to, and back from a code symbol to
everything that rests on it. No IO.

The trace is a graph of `TraceNode`s and `TraceEdge`s built from the ties the specifications carry
(`build_trace`), served whole or walked from one node (`walk`) and kept as JSON.

Nodes (`TraceNode.kind`; the id is `<kind>:<name>`):
- `requirement`: a requirement usage of the model;
- `model`: another element of the model a spec element is tied to;
- `spec`: a module, variable, constant, action or property, named `<Module>.<name>`;
- `code`: a symbol of the code graph, `<path>#<symbol>`, or a file, `<path>`; its detail holds the
  graph's ids;
- `relation`: a call of the graph across a leaf part's boundary that the specification answers or
  states left out.

Edges (`TraceEdge.relation`): `holds` (module to its element), `model` and `code` (an element to
what its tie names), `files` (an element to the files its `@files` pattern matches), `states`
(a property to the requirement it states), `reads` (a property to a variable), `writes` (an action
to a variable), `answers` (an action to a boundary relation it cites), `states-not-specified` (a
module to a boundary relation it leaves out, with a reason), `crosses-symbol` and
`crosses-file` (a sending action to the receiving action across a joined port, when the graph
relates the code they cite by symbol, or only by file), and `crosses-stated` (a crossing the graph
does not relate, over a joining kept with `@Mage::NotInGraph` and a reason: from the sending
action to the joining's `model` node, whose detail holds the reason, and from there to the
receiving action, so that a reader sees it was taken on that reason and not on the graph), and
`free-choice` (a leaf's module, or a part's own, to the `model` node of each decision whose guard
its generated actions leave a free choice, in part or whole, the node's detail saying to which
step and what is free: a reader of "holds" sees what the specification did not constrain).

A tie the rules of the ties refuse (`spec-code-*`, `spec-model-unknown`) makes no edge: the trace is
as good as the ties, and those problems are reported where they lie.
"""

import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from mage_core.index.graph import GraphNode, LoadedGraph
from mage_core.index.graph import NodeKind as GraphNodeKind
from mage_core.specs import SpecOperator
from mage_core.sysml import ModelFacts

from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.holds import (
    SpecCrossing,
    action_specs,
    boundary_relations,
    instance_renaming,
    resolve_code_ties,
)
from mage_modeling.specs.names import own_module, short_name
from mage_modeling.specs.skeleton import free_guards, port_elements
from mage_modeling.specs.tags import SpecTags

type NodeKind = Literal["requirement", "model", "spec", "code", "relation"]
type Relation = Literal[
    "holds",
    "model",
    "code",
    "files",
    "states",
    "reads",
    "writes",
    "answers",
    "states-not-specified",
    "crosses-symbol",
    "crosses-file",
    "crosses-stated",
    "free-choice",
]
type Direction = Literal["down", "up"]
type TraceabilityDirection = Literal["down", "up", "both"]
type CallDirection = Literal["callers", "callees"]
type ConfidenceLevel = Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"]

_KINDS: tuple[NodeKind, ...] = ("requirement", "model", "spec", "code", "relation")
_RELATIONS: tuple[Relation, ...] = (
    "holds",
    "model",
    "code",
    "files",
    "states",
    "reads",
    "writes",
    "answers",
    "states-not-specified",
    "crosses-symbol",
    "crosses-file",
    "crosses-stated",
    "free-choice",
)
_SYSTEM = "System.tla"


@dataclass(frozen=True)
class TraceNode:
    id: str
    kind: NodeKind
    label: str
    detail: str


@dataclass(frozen=True)
class TraceEdge:
    source: str
    relation: Relation
    target: str
    pair: tuple[str, str] | None = None


@dataclass(frozen=True)
class Trace:
    nodes: tuple[TraceNode, ...]
    edges: tuple[TraceEdge, ...]


# --- building ----------------------------------------------------------------------------------


def build_trace(
    specs: SpecInputs,
    tags: Mapping[str, SpecTags],
    facts: ModelFacts,
    levels: Sequence[SpecCrossing],
    *,
    tests: frozenset[str] = frozenset(),
) -> Trace:
    """The trace of the parts' specifications, sorted, so that the same input gives the same trace.

    `tags` holds each part's tags by part definition, read from all the part's files together (the
    generated ones carry the `@model` of the elements code writes); a part with no tags or no
    reading adds nothing. `levels` are the crossings of `holds.crossings`. `tests` are the test
    files of the code graph, left out of the boundary relations as `graph_problems` leaves them."""
    return _Builder(specs, tags, facts, levels, tests).build()


class _Builder:
    def __init__(
        self,
        specs: SpecInputs,
        tags: Mapping[str, SpecTags],
        facts: ModelFacts,
        levels: Sequence[SpecCrossing],
        tests: frozenset[str],
    ) -> None:
        self.specs = specs
        self.tags = tags
        self.facts = facts
        self.levels = levels
        self.tests = tests
        self.nodes: dict[str, TraceNode] = {}
        self.edges: set[TraceEdge] = set()
        self.graph_ids: dict[str, set[str]] = defaultdict(set)  # a code node's graph ids
        self.code_kinds: dict[str, str] = {}  # a code node's `file` or `symbol`
        self.elements = {e.qualified_name: e for e in facts.elements}
        self.parts = [p for p in specs.parts if p.reading is not None and p.part in tags]
        self.variables = {
            p.module: set(p.reading.variables) for p in self.parts if p.reading is not None
        }
        self.operators = {
            p.module: {op.name for op in p.reading.operators}
            for p in self.parts
            if p.reading is not None
        }
        all_ties = [tie for p in self.parts for ties in tags[p.part].code.values() for tie in ties]
        self.resolved = resolve_code_ties(specs.graph, specs.texts, all_ties)
        self.files = sorted({n.file for n in specs.graph.nodes if n.kind == "file" and n.file})

    def build(self) -> Trace:
        for element in self.facts.elements:
            if element.kind == "requirement":
                self._node("requirement", element.qualified_name, element.doc or "")
        for part in self.parts:
            self._part(part)
        self._crossings()
        self._boundary()
        nodes = [self._finished(n) for n in self.nodes.values()]
        return Trace(
            tuple(sorted(nodes, key=lambda n: n.id)),
            tuple(sorted(self.edges, key=lambda e: (e.source, e.relation, e.target, e.pair or ()))),
        )

    # nodes and edges

    def _node(self, kind: NodeKind, name: str, detail: str, label: str | None = None) -> str:
        id_ = f"{kind}:{name}"
        self.nodes.setdefault(id_, TraceNode(id_, kind, label or name, detail))
        return id_

    def _edge(
        self,
        source: str,
        relation: Relation,
        target: str,
        *,
        pair: tuple[str, str] | None = None,
    ) -> None:
        self.edges.add(TraceEdge(source, relation, target, pair))

    def _spec_node(self, module: str, name: str, detail: str) -> str:
        return self._node("spec", f"{module}.{name}", detail)

    # one part

    def _part(self, part: PartSpec) -> None:
        reading = part.reading
        if reading is None:
            return
        tags = self.tags[part.part]
        module = self._node("spec", part.module, "module")
        self._attach(module, part.module, tags)
        rename, leaves = instance_renaming(part)
        operators = {op.name: op for op in reading.operators}
        for variable in reading.variables:
            if variable not in rename:
                self._element(
                    module, self._spec_node(part.module, variable, "variable"), variable, tags
                )
        for constant in reading.constants:
            if _tied(tags, constant):
                self._element(
                    module, self._spec_node(part.module, constant, "constant"), constant, tags
                )
        # a composition's wrappers and aliases of a leaf's operators are the leaf's own
        of_leaves = {f"{leaf}_{name}" for leaf in leaves for name in self.operators.get(leaf, ())}
        for op in reading.operators:
            if op.name not in of_leaves and _tied(tags, op.name):
                self._operator(module, part, op, operators, rename, tags)
        if not any(f.path.endswith(f"{part.module}{_SYSTEM}") for f in part.files):
            self._free_choices(module, part.part)

    def _free_choices(self, module: str, part: str) -> None:
        """An edge from a leaf's module (or a part's own) to each decision whose guard its
        generated actions leave free, the decision's node saying to which step and what."""
        element = self.elements.get(part)
        if element is None or element.kind != "part def":
            return
        for free in free_guards(part, self.facts):
            id_ = f"model:{free.source}"
            said = f"a free choice to {free.target}: {free.text or 'the guard is not read'}"
            known = self.nodes.get(id_)
            if known is None or said not in known.detail:
                detail = said if known is None else f"{known.detail}; {said}"
                self.nodes[id_] = TraceNode(id_, "model", free.source, detail)
            self._edge(module, "free-choice", id_)

    def _files_of(self, tags: SpecTags, element: str) -> list[str]:
        found: set[str] = set()
        for tie in tags.files.get(element, ()):
            try:
                found |= matched(tie.text, self.files)
            except PatternError:
                continue  # `pattern-invalid` reports it
        return sorted(found)

    def _element(self, holder: str, node: str, name: str, tags: SpecTags) -> None:
        self._edge(holder, "holds", node)
        self._attach(node, name, tags)

    def _attach(self, node: str, name: str, tags: SpecTags) -> None:
        """The edges of the ties `name` carries: its model elements, the code its quotes lie in and
        the files its patterns match."""
        for tie in tags.model.get(name, ()):
            target = self.elements.get(tie.text)
            if target is not None and target.kind != "requirement":
                self._edge(node, "model", self._node("model", tie.text, target.kind))
        for code in tags.code.get(name, ()):
            for graph_node in self.resolved.get(code, ()):
                self._edge(node, "code", self._code_node(code.symbol, graph_node))
        for path in self._files_of(tags, name):
            self._edge(node, "files", self._code_file(path))

    def _code_node(self, symbol: str, graph_node: GraphNode) -> str:
        path = graph_node.file or ""
        if graph_node.kind == "file":
            id_ = self._node("code", path, "")
            self.code_kinds[id_] = "file"
        else:
            id_ = self._node("code", f"{path}#{symbol}", "")
            self.code_kinds.setdefault(id_, "symbol")
        self.graph_ids[id_].add(graph_node.id)
        return id_

    def _code_file(self, path: str) -> str:
        id_ = self._node("code", path, "")
        self.code_kinds[id_] = "file"
        self.graph_ids[id_] |= {
            n.id for n in self.specs.graph.nodes if n.kind == "file" and n.file == path
        }
        return id_

    def _finished(self, node: TraceNode) -> TraceNode:
        """A code node's detail names the graph's node or nodes it stands for."""
        ids = self.graph_ids.get(node.id)
        if node.kind != "code" or not ids:
            return node
        detail = f"{self.code_kinds[node.id]}, graph {', '.join(sorted(ids))}"
        return TraceNode(node.id, node.kind, node.label, detail)

    def _operator(
        self,
        holder: str,
        part: PartSpec,
        op: SpecOperator,
        operators: Mapping[str, SpecOperator],
        rename: Mapping[str, list[tuple[str, str]]],
        tags: SpecTags,
    ) -> None:
        name = op.name
        stated = [t for t in tags.requirement.get(name, ()) if self._requirement(t.text)]
        is_property = bool(tags.requirement.get(name) or tags.unstated.get(name))
        detail = "property" if is_property else "action"
        if not stated and is_property and tags.unstated.get(name):
            reason = tags.unstated[name][0].text
            says = tags.says.get(name, ())
            detail = f"property, unstated: {reason}" + (f" Says: {says[0].text}" if says else "")
        node = self._spec_node(part.module, name, detail)
        self._element(holder, node, name, tags)
        for tie in stated:
            self._edge(node, "states", f"requirement:{tie.text}")
        reads, writes = _closure(op, operators)
        if is_property:
            for variable in sorted(reads | writes):
                for target in self._variable(part.module, variable, rename):
                    self._edge(node, "reads", target)
        else:
            for variable in sorted(writes):
                for target in self._variable(part.module, variable, rename):
                    self._edge(node, "writes", target)

    def _requirement(self, name: str) -> bool:
        element = self.elements.get(name)
        return element is not None and element.kind == "requirement"

    def _variable(
        self, module: str, variable: str, rename: Mapping[str, list[tuple[str, str]]]
    ) -> list[str]:
        """The spec nodes of a variable a module names: its own, or, through the composition's
        instance renaming, the leaves' variables."""
        if variable in rename:
            return sorted(
                f"spec:{leaf}.{inner}"
                for leaf, inner in rename[variable]
                if inner in self.variables.get(leaf, ())
            )
        if variable in self.variables.get(module, ()):
            return [f"spec:{module}.{variable}"]
        return []

    # crossings and the boundary

    def _crossings(self) -> None:
        module = {part: spec.module for part, spec in action_specs(self.parts).items()}
        for crossing in self.levels:
            if crossing.level == "none" and crossing.stated is None:
                continue
            (sender_part, sender), (receiver_part, receiver) = crossing.sender, crossing.receiver
            if sender_part not in module or receiver_part not in module:
                continue
            one = f"spec:{module[sender_part]}.{sender}"
            other = f"spec:{module[receiver_part]}.{receiver}"
            if one not in self.nodes or other not in self.nodes:
                continue
            if crossing.level == "none" and crossing.stated is not None:
                joining = self._stated_joining(crossing.joining, crossing.stated)
                pair = (one, other)
                self._edge(one, "crosses-stated", joining, pair=pair)
                self._edge(joining, "crosses-stated", other, pair=pair)
            else:
                level: Relation = "crosses-symbol" if crossing.level == "symbol" else "crosses-file"
                self._edge(one, level, other)

    def _stated_joining(self, joining: str, reason: str) -> str:
        """The `model` node of a joining kept with a reason the graph does not see, its detail
        holding that reason (after what it already said, when another tie made the node)."""
        id_ = f"model:{joining}"
        stated = f"not in the code graph: {reason}"
        known = self.nodes.get(id_)
        if known is not None and stated in known.detail:
            return id_
        detail = stated if known is None else f"{known.detail}; {stated}"
        self.nodes[id_] = TraceNode(id_, "model", joining, detail)
        return id_

    def _boundary(self) -> None:
        module = {part: spec.module for part, spec in action_specs(self.parts).items()}
        for found in boundary_relations(self.specs, self.tags, self.facts, self.tests):
            if found.part not in module:
                continue
            where = f"{found.source.file} to {found.target.file}"
            if found.unspecified is not None:
                where += f"; not specified: {found.unspecified}"
            name = f"{found.source.id}->{found.target.id}"
            label = f"{found.source.label} {found.relation} {found.target.label}"
            relation = self._node("relation", name, where, label)
            for action in found.answered_by:
                node = f"spec:{module[found.part]}.{action}"
                if node in self.nodes:
                    self._edge(node, "answers", relation)
            if found.unspecified is not None:
                self._edge(f"spec:{module[found.part]}", "states-not-specified", relation)


def _tied(tags: SpecTags, name: str) -> bool:
    return bool(
        tags.model.get(name)
        or tags.code.get(name)
        or tags.requirement.get(name)
        or tags.unstated.get(name)
    )


def _closure(op: SpecOperator, operators: Mapping[str, SpecOperator]) -> tuple[set[str], set[str]]:
    """The variables an operator reads and writes, through the operators it calls."""
    reads: set[str] = set()
    writes: set[str] = set()
    seen: set[str] = set()
    todo = [op.name]
    while todo:
        current = operators.get(todo.pop())
        if current is None or current.name in seen:
            continue
        seen.add(current.name)
        reads |= current.reads
        writes |= current.writes
        todo.extend(current.calls)
    return reads, writes


# --- walking -----------------------------------------------------------------------------------

# What each direction follows, as (relation, whether the edge is followed from its source to its
# target). Down goes from a requirement towards the code; up goes from the code towards the
# requirements.
_DOWN: tuple[tuple[str, bool], ...] = (
    ("states", False),
    ("reads", True),
    ("writes", False),
    ("holds", True),
    ("model", True),
    ("code", True),
    ("files", True),
)
_UP: tuple[tuple[str, bool], ...] = (
    ("code", False),
    ("files", False),
    ("model", False),
    ("writes", True),
    ("reads", False),
    ("states", True),
)


def walk(trace: Trace, start: str, direction: Direction) -> Trace:
    """The part of the trace reached from `start`, with the edges between what was reached. `start`
    is a node id or a bare name (a requirement's or an element's qualified name, `<path>#<symbol>`,
    `<Module>.<name>`), tried as each kind in that order. A start that is no node gives an empty
    trace.

    Down follows a requirement to the properties that state it, the variables they read, the
    actions that write those, and what each is tied to in the model and the code. Up follows a
    symbol (or an element of the model) to the elements tied to it, the variables they write, the
    properties that read those and the requirements they state; each element reached shows the
    model elements it is tied to."""
    origin = _resolve(trace, start)
    if origin is None:
        return Trace((), ())
    rules = _DOWN if direction == "down" else _UP
    forward: dict[str, list[TraceEdge]] = defaultdict(list)
    backward: dict[str, list[TraceEdge]] = defaultdict(list)
    for edge in trace.edges:
        forward[edge.source].append(edge)
        backward[edge.target].append(edge)
    reached = {origin}
    todo = [origin]
    while todo:
        here = todo.pop()
        for relation, onward in rules:
            edges = forward[here] if onward else backward[here]
            for edge in edges:
                if edge.relation != relation:
                    continue
                there = edge.target if onward else edge.source
                if there not in reached:
                    reached.add(there)
                    todo.append(there)
    if direction == "up":  # what each element is in the model
        for edge in trace.edges:
            if edge.relation == "model" and edge.source in reached:
                reached.add(edge.target)
    return Trace(
        tuple(n for n in trace.nodes if n.id in reached),
        tuple(e for e in trace.edges if e.source in reached and e.target in reached),
    )


def _resolve(trace: Trace, start: str) -> str | None:
    ids = {n.id for n in trace.nodes}
    if start in ids:
        return start
    for kind in _KINDS:
        if f"{kind}:{start}" in ids:
            return f"{kind}:{start}"
    return None


# --- extended traceability walk ---------------------------------------------------------------


_EXTENDED_DOWN: tuple[tuple[str, bool], ...] = (
    *_DOWN,
    ("answers", True),
    ("states-not-specified", True),
    ("crosses-symbol", True),
    ("crosses-file", True),
    ("free-choice", True),
)
_EXTENDED_UP: tuple[tuple[str, bool], ...] = (
    *_UP,
    ("answers", False),
    ("states-not-specified", False),
    ("crosses-symbol", False),
    ("crosses-file", False),
    ("free-choice", False),
)


class _LegacyCrossingIndex:
    """Reconstructs valid `(sender_action, receiver_action)` pairs per joining from `ModelFacts`
    for legacy traces whose `crosses-stated` edges lack `pair` metadata."""

    def __init__(self, trace: Trace, facts: ModelFacts) -> None:
        self._pairs_by_joining = _valid_joining_pairs(facts)
        self._performers = {p.performer for p in facts.performs if p.action is not None}
        self._action_performers: dict[str, set[str]] = defaultdict(set)
        for p in facts.performs:
            if p.action is not None:
                self._action_performers[p.action].add(p.performer)
        self._module_parts: dict[str, set[str]] = defaultdict(set)
        self._node_parts: dict[str, set[str]] = defaultdict(set)
        for edge in trace.edges:
            if edge.relation != "model":
                continue
            target_qname = edge.target.removeprefix("model:")
            if edge.source.startswith("spec:") and "." not in edge.source.removeprefix("spec:"):
                if target_qname in self._performers:
                    self._module_parts[edge.source.removeprefix("spec:")].add(target_qname)
            elif edge.source.startswith("spec:"):
                for action_qname, performers in self._action_performers.items():
                    if target_qname == action_qname or target_qname.startswith(f"{action_qname}::"):
                        self._node_parts[edge.source].update(performers)

    def _parts_of(self, spec_node_id: str) -> tuple[set[str], str]:
        if not spec_node_id.startswith("spec:") or "." not in spec_node_id.removeprefix("spec:"):
            return set(), ""
        module, action_op = spec_node_id.removeprefix("spec:").split(".", 1)
        parts = set(self._module_parts.get(module, ())) | set(
            self._node_parts.get(spec_node_id, ())
        )
        if not parts:
            parts = {
                p for p in self._performers if short_name(p) == module or own_module(p) == module
            }
        return parts, action_op

    def allows(self, sender_node: str, receiver_node: str, *, joining_node: str) -> bool:
        joining_qname = joining_node.removeprefix("model:")
        valid = self._pairs_by_joining.get(joining_qname)
        if not valid:
            return False
        sender_parts, sender_op = self._parts_of(sender_node)
        receiver_parts, receiver_op = self._parts_of(receiver_node)
        return any(
            ((s_part, sender_op), (r_part, receiver_op)) in valid
            for s_part in sender_parts
            for r_part in receiver_parts
        )


def _valid_joining_pairs(
    facts: ModelFacts,
) -> dict[str, set[tuple[tuple[str, str], tuple[str, str]]]]:
    typings = {typing.port: typing for typing in facts.ports}
    pairs: dict[str, set[tuple[tuple[str, str], tuple[str, str]]]] = defaultdict(set)
    for joining in facts.joinings:
        one, other = joining.ports
        if one is None or other is None:
            continue
        ends = (_reached_ports(facts, one), _reached_ports(facts, other))
        for side in (0, 1):
            for sender, sending, sent_on in _port_actions(facts, typings, ends[side], "send"):
                for receiver, receiving, taken_on in _port_actions(
                    facts, typings, ends[1 - side], "accept"
                ):
                    if sender == receiver:
                        continue
                    if None not in (sent_on, taken_on) and sent_on != taken_on:
                        continue
                    pairs[joining.qualified_name].add(((sender, sending), (receiver, receiving)))
    return pairs


def _reached_ports(facts: ModelFacts, port: str) -> set[tuple[str, str]]:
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


def _port_actions(
    facts: ModelFacts,
    typings: Mapping[str, object],
    ports: set[tuple[str, str]],
    kind: str,
) -> set[tuple[str, str, str | None]]:
    from mage_core.sysml import PortTyping

    typed = {k: v for k, v in typings.items() if isinstance(v, PortTyping)}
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
            if port not in names:
                continue
            typing = typed.get(f"{perform.performer}::{port}")
            element: str | None = None
            if typing is not None:
                direction = "in" if step.kind == "accept" else "out"
                feats = [
                    f
                    for f, towards in port_elements(facts, typing.definition, typing.conjugated)
                    if towards == direction
                ]
                if len(feats) > 1:
                    wanted = (
                        step.payload
                        if step.kind == "accept"
                        else (
                            step.sends.removeprefix("new ")
                            if step.sends is not None and step.sends.startswith("new ")
                            else None
                        )
                    )
                    feats = [f for f in feats if f.type == wanted] if wanted else []
                element = feats[0].name if len(feats) == 1 else None
            found.add((perform.performer, f"{short_name(step.action)}_{step.name}", element))
    return found


def _crosses_stated_match(
    sender_edge: TraceEdge,
    receiver_edge: TraceEdge,
    legacy_index: _LegacyCrossingIndex | None,
) -> bool:
    if sender_edge.target != receiver_edge.source:
        return False
    if sender_edge.pair is not None and receiver_edge.pair is not None:
        return sender_edge.pair == receiver_edge.pair and sender_edge.pair == (
            sender_edge.source,
            receiver_edge.target,
        )
    if sender_edge.pair is not None or receiver_edge.pair is not None:
        return False
    if legacy_index is None:
        return True
    return legacy_index.allows(
        sender_edge.source, receiver_edge.target, joining_node=sender_edge.target
    )


def walk_traceability(
    trace: Trace,
    start: str,
    direction: TraceabilityDirection,
    *,
    facts: ModelFacts | None = None,
) -> Trace:
    """Extended traceability walk over all 13 relations (`states-not-specified`, `crosses-symbol`,
    `crosses-file`, `crosses-stated`, `answers`, `free-choice`, and the core 7 relations).

    Handles `crosses-stated` as an explicit 2-hop traversal across `model:<joining>` without
    flooding generic `model` edges out of `model:<joining>`, and preserves `(sender, receiver)`
    pair identity (either from `TraceEdge.pair` or reconstructed from pinned `facts` for legacy
    traces). `direction == "both"` returns the union of `"up"` and `"down"` walks."""
    if direction == "both":
        up = walk_traceability(trace, start, "up", facts=facts)
        down = walk_traceability(trace, start, "down", facts=facts)
        reached = {n.id for n in up.nodes} | {n.id for n in down.nodes}
        traversed_stated = {e for e in (*up.edges, *down.edges) if e.relation == "crosses-stated"}
        return Trace(
            tuple(n for n in trace.nodes if n.id in reached),
            tuple(
                e
                for e in trace.edges
                if e.source in reached
                and e.target in reached
                and (e.relation != "crosses-stated" or e in traversed_stated)
            ),
        )

    origin = _resolve(trace, start)
    if origin is None:
        return Trace((), ())
    rules = _EXTENDED_DOWN if direction == "down" else _EXTENDED_UP
    forward: dict[str, list[TraceEdge]] = defaultdict(list)
    backward: dict[str, list[TraceEdge]] = defaultdict(list)
    has_legacy_stated = False
    for edge in trace.edges:
        forward[edge.source].append(edge)
        backward[edge.target].append(edge)
        if edge.relation == "crosses-stated" and edge.pair is None:
            has_legacy_stated = True
    legacy_index = (
        _LegacyCrossingIndex(trace, facts) if facts is not None and has_legacy_stated else None
    )

    reached = {origin}
    traversed_stated: set[TraceEdge] = set()
    todo = [origin]
    while todo:
        here = todo.pop()
        for relation, onward in rules:
            edges = forward[here] if onward else backward[here]
            for edge in edges:
                if edge.relation != relation:
                    continue
                there = edge.target if onward else edge.source
                if there not in reached:
                    reached.add(there)
                    todo.append(there)
        if direction == "down":
            if here == origin and here.startswith("model:"):
                for e2 in forward[here]:
                    if e2.relation != "crosses-stated":
                        continue
                    incoming = [e for e in backward[here] if e.relation == "crosses-stated"]
                    if not incoming or any(
                        _crosses_stated_match(e1, e2, legacy_index) for e1 in incoming
                    ):
                        traversed_stated.add(e2)
                        if e2.target not in reached:
                            reached.add(e2.target)
                            todo.append(e2.target)
            else:
                for e1 in forward[here]:
                    if e1.relation != "crosses-stated":
                        continue
                    joining = e1.target
                    for e2 in forward[joining]:
                        if e2.relation == "crosses-stated" and _crosses_stated_match(
                            e1, e2, legacy_index
                        ):
                            traversed_stated.add(e1)
                            traversed_stated.add(e2)
                            reached.add(joining)
                            if e2.target not in reached:
                                reached.add(e2.target)
                                todo.append(e2.target)
        else:
            if here == origin and here.startswith("model:"):
                for e1 in backward[here]:
                    if e1.relation != "crosses-stated":
                        continue
                    outgoing = [e for e in forward[here] if e.relation == "crosses-stated"]
                    if not outgoing or any(
                        _crosses_stated_match(e1, e2, legacy_index) for e2 in outgoing
                    ):
                        traversed_stated.add(e1)
                        if e1.source not in reached:
                            reached.add(e1.source)
                            todo.append(e1.source)
            else:
                for e2 in backward[here]:
                    if e2.relation != "crosses-stated":
                        continue
                    joining = e2.source
                    for e1 in backward[joining]:
                        if e1.relation == "crosses-stated" and _crosses_stated_match(
                            e1, e2, legacy_index
                        ):
                            traversed_stated.add(e1)
                            traversed_stated.add(e2)
                            reached.add(joining)
                            if e1.source not in reached:
                                reached.add(e1.source)
                                todo.append(e1.source)
    if direction == "up":
        for edge in trace.edges:
            if edge.relation == "model" and edge.source in reached:
                reached.add(edge.target)
    return Trace(
        tuple(n for n in trace.nodes if n.id in reached),
        tuple(
            e
            for e in trace.edges
            if e.source in reached
            and e.target in reached
            and (e.relation != "crosses-stated" or e in traversed_stated)
        ),
    )


# --- call-only bounded frontier BFS -----------------------------------------------------------


CALL_RELATIONS = frozenset({"calls", "indirect_call"})
_CONFIDENCE_RANK: dict[str, int] = {
    "EXTRACTED": 3,
    "INFERRED": 2,
    "AMBIGUOUS": 1,
}


@dataclass(frozen=True)
class CallWalkNode:
    id: str
    label: str
    kind: GraphNodeKind
    file: str | None
    line: int | None
    depth: int
    parts: tuple[str, ...] = ()


@dataclass(frozen=True)
class CallWalkEdge:
    source_id: str
    target_id: str
    relation: str
    direction: CallDirection
    confidence: str | None
    confidence_score: float | None
    source_location: str | None


@dataclass(frozen=True)
class CallWalkResult:
    nodes: tuple[CallWalkNode, ...]
    edges: tuple[CallWalkEdge, ...]
    ambiguous_edges_hidden: int
    depth_capped: bool
    truncated: bool
    omitted_count: int


def _confidence_rank(confidence: str | None) -> int:
    """Rank confidence values: EXTRACTED (3) > INFERRED (2) > AMBIGUOUS (1).
    `None` or unrecognized confidence is treated at the lowest AMBIGUOUS rank (1)."""
    if confidence is None:
        return 1
    return _CONFIDENCE_RANK.get(confidence.upper(), 1)


def _node_order_key(node: GraphNode) -> tuple[str, int, str, str]:
    return (node.file or "", node.line if node.line is not None else -1, node.label, node.id)


def _edge_order_key(edge: CallWalkEdge) -> tuple[str, str, str, str, str, float]:
    return (
        edge.source_id,
        edge.target_id,
        edge.relation,
        edge.source_location or "",
        edge.confidence or "",
        edge.confidence_score if edge.confidence_score is not None else -1.0,
    )


def walk_calls(
    loaded_graph: LoadedGraph,
    start_ids: Sequence[str],
    direction: CallDirection,
    *,
    max_depth: int,
    min_confidence: ConfidenceLevel,
    max_nodes: int,
    max_edges: int,
    part_owner_fn: Callable[[GraphNode], tuple[str, ...]] | None = None,
) -> CallWalkResult:
    """Bounded frontier BFS over call relations only (`"calls"`, `"indirect_call"`).

    Confidence floor is enforced inside frontier expansion (`EXTRACTED > INFERRED > AMBIGUOUS`;
    `None` confidence is treated at `"AMBIGUOUS"` rank so it is gated when `min_confidence` is
    `"EXTRACTED"` or `"INFERRED"` and included when `min_confidence` is `"AMBIGUOUS"`).
    Preserves multi-site edges from `LoadedGraph.detailed_relations`."""
    if max_depth < 0 or max_nodes < 0 or max_edges < 0:
        raise ValueError("max_depth, max_nodes, and max_edges must be non-negative")
    min_rank = _CONFIDENCE_RANK[min_confidence]
    deduped_starts = list(dict.fromkeys(loaded_graph.nodes_of(start_ids)))
    deduped_starts.sort(key=_node_order_key)
    if not deduped_starts:
        return CallWalkResult((), (), 0, False, False, 0)

    seen: set[str] = set()
    depths: dict[str, int] = {}
    nodes_by_id: dict[str, GraphNode] = {}
    frontier: list[GraphNode] = []
    truncated = False
    omitted_node_ids: set[str] = set()

    for node in deduped_starts:
        if len(seen) < max_nodes:
            seen.add(node.id)
            depths[node.id] = 0
            nodes_by_id[node.id] = node
            frontier.append(node)
        else:
            truncated = True
            omitted_node_ids.add(node.id)

    ambiguous_edges_hidden = 0
    depth_capped = False
    kept_edges: list[CallWalkEdge] = []
    omitted_edges = 0
    depth = 0

    while frontier:
        if depth >= max_depth:
            for current in frontier:
                out_rels, in_rels = loaded_graph.detailed_relations(current.id)
                items = out_rels if direction == "callees" else in_rels
                for rel, neighbor in items:
                    if rel.relation not in CALL_RELATIONS:
                        continue
                    if _confidence_rank(rel.confidence) < min_rank:
                        continue
                    if neighbor.id not in seen:
                        depth_capped = True
                        break
                if depth_capped:
                    break
            break

        frontier.sort(key=_node_order_key)
        candidates: list[tuple[GraphNode, CallWalkEdge]] = []
        new_neighbors: dict[str, GraphNode] = {}
        for current in frontier:
            out_rels, in_rels = loaded_graph.detailed_relations(current.id)
            items = out_rels if direction == "callees" else in_rels
            for rel, neighbor in items:
                if rel.relation not in CALL_RELATIONS:
                    continue
                if _confidence_rank(rel.confidence) < min_rank:
                    ambiguous_edges_hidden += 1
                    continue
                edge = CallWalkEdge(
                    source_id=rel.source,
                    target_id=rel.target,
                    relation=rel.relation,
                    direction=direction,
                    confidence=rel.confidence,
                    confidence_score=rel.confidence_score,
                    source_location=rel.source_location,
                )
                candidates.append((neighbor, edge))
                if neighbor.id not in seen and neighbor.id not in new_neighbors:
                    new_neighbors[neighbor.id] = neighbor

        sorted_new = sorted(new_neighbors.values(), key=_node_order_key)
        next_frontier: list[GraphNode] = []
        for neighbor in sorted_new:
            if len(seen) < max_nodes:
                seen.add(neighbor.id)
                depths[neighbor.id] = depth + 1
                nodes_by_id[neighbor.id] = neighbor
                next_frontier.append(neighbor)
            else:
                truncated = True
                omitted_node_ids.add(neighbor.id)

        level_edges = [
            edge for _, edge in candidates if edge.source_id in seen and edge.target_id in seen
        ]
        level_edges.sort(key=_edge_order_key)
        for edge in level_edges:
            if len(kept_edges) < max_edges:
                kept_edges.append(edge)
            else:
                truncated = True
                omitted_edges += 1

        frontier = next_frontier
        depth += 1

    walk_nodes = tuple(
        CallWalkNode(
            id=node.id,
            label=node.label,
            kind=node.kind,
            file=node.file,
            line=node.line,
            depth=depths[node.id],
            parts=part_owner_fn(node) if part_owner_fn is not None else (),
        )
        for node in sorted(nodes_by_id.values(), key=lambda n: (depths[n.id], *_node_order_key(n)))
    )
    kept_edges.sort(key=_edge_order_key)
    return CallWalkResult(
        nodes=walk_nodes,
        edges=tuple(kept_edges),
        ambiguous_edges_hidden=ambiguous_edges_hidden,
        depth_capped=depth_capped,
        truncated=truncated,
        omitted_count=len(omitted_node_ids) + omitted_edges,
    )


# --- JSON --------------------------------------------------------------------------------------


def trace_json(trace: Trace) -> str:
    """The trace as JSON text, the same text for the same trace."""
    return json.dumps(
        {
            "nodes": [
                {"id": n.id, "kind": n.kind, "label": n.label, "detail": n.detail}
                for n in trace.nodes
            ],
            "edges": [
                {
                    "source": e.source,
                    "relation": e.relation,
                    "target": e.target,
                    **({"pair": list(e.pair)} if e.pair is not None else {}),
                }
                for e in trace.edges
            ],
        },
        indent=1,
        ensure_ascii=False,
    )


def trace_from_json(text: str) -> Trace:
    """Read a trace `trace_json` wrote. Raises `ValueError` for text that is no trace."""
    try:
        data = json.loads(text)
        nodes = tuple(
            TraceNode(
                _text(n["id"]),
                _one_of(n["kind"], _KINDS),
                _text(n["label"]),
                _text(n["detail"]),
            )
            for n in data["nodes"]
        )
        edges = tuple(
            TraceEdge(
                _text(e["source"]),
                _one_of(e["relation"], _RELATIONS),
                _text(e["target"]),
                _pair(e.get("pair")),
            )
            for e in data["edges"]
        )
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError("the text is no trace") from error
    return Trace(nodes, edges)


def _pair(value: object) -> tuple[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise TypeError("a pair of a trace edge is two strings")
    items = cast("list[object]", value)
    if len(items) != 2:
        raise TypeError("a pair of a trace edge is two strings")
    return (_text(items[0]), _text(items[1]))


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("a field of a trace is text")
    return value


def _one_of[T: str](value: object, allowed: tuple[T, ...]) -> T:
    for option in allowed:
        if value == option:
            return option
    raise ValueError(f"{value!r} is none of {allowed}")
