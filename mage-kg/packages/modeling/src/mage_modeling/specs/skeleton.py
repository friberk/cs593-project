"""The skeleton of a leaf part's TLA+ specification, written by code from the model's behavior (no
agent, no judgment). No IO.

A leaf is a part that performs action definitions and has no pieces. Its specification is three
modules in the folder named after the part's model file (`specs.layout`), each named after the
part's definition (`<N>`); the actions a part with pieces performs itself are written the same
way, at the ports its performs bind, as the module of its own actions (`<N>Own`, rulings R40),
which its composition holds as one more instance:

- `<N>State.tla` (code's): the constants (`Req`, and `<A>Inst` for each performed action
  definition `<A>`: the number of instances is the concurrency) and the generated variables:
  `step_<A>` (the last step each instance took), `cur_<A>` (the request it serves),
  `got_<A>_<step>` (an accepted Boolean a guard or a send reads), `attr_<A>_<name>` (a Boolean
  attribute of the action definition, which the agent sets), `ch_<port>_<element>` (one per
  element of each port of the part, a set of `[req]`, or `[req, val]` for a Boolean; an `inout`
  element has one each way, `ch_<port>_<element>_in` and `_out`) and, for each element coming
  in, `env_<port>_<element>` (how many messages of each request the environment sent into it);
- `<N>Fill.tla` (the agent's, from a stub code writes once): the agent's own variables and
  actions, the guard and effect of each generated action, the bounds and the properties;
- `<N>.tla` (code's, the module every check runs): one action per accept, send and step with no
  body (`action convertAmount;`, which moves the instance on; its guard and effect are the
  agent's).

The abstraction of a message is the request it belongs to, and its value when the element is a
Boolean. The environment's budget is per element coming in, static, and reads no variable of the
part (rulings R30): a request gets as many messages of an element as the most accepts of it along
one run of an action (`Budget_<port>_<element>`; an accept in a loop of the run counts
`MaxRepeats`, a constant the stub bounds at 2), and a request opens at one element of a port
only. A `decide` is folded into the guarded successions out of it, through any decisions right
before it; a guard over an accepted Boolean reads it, and any other guard is a free choice, marked
in a comment. The first accept after `start` (past any steps with no body) takes a request not
being served and makes it the instance's own; a later accept takes only a message of the
instance's request. A first send (an action that calls out before anything calls it) opens a
request of its own the same way. The facts are taken in the order the real tool gives them
(`in_order`), whatever order they come in, so the same model gives the same text, with no line
numbers; which step follows which comes from the successions, never from that order.

A form the skeleton does not follow yet (a `fork`, a `join`, a step of no known form, and the
structures of `_read`) is named by `not_followed` with its reason: the part is not specified, which
the specification pass reports as a finding, never as a problem (rulings R30). A `merge` is folded
like a decision with no guard.
"""

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

import networkx as nx
from mage_core.specs import SpecFile
from mage_core.sysml import (
    DirectedFeature,
    ModelFacts,
    Step,
    Succession,
    SuccessionGuard,
    SysmlDocument,
)

from mage_modeling.specs.layout import spec_folder
from mage_modeling.specs.names import own_module, short_name

BOOLEAN = "ScalarValues::Boolean"
GENERATED_KINDS = ("accept", "send", "action")
"""The kinds of step that are each one generated action, `<A>_<step>` (a `decide` is folded)."""
_MESSAGE_KINDS = ("item", "attribute")
_FLIPPED = {"in": "out", "out": "in"}


def in_order(facts: ModelFacts) -> ModelFacts:
    """The facts a specification is written from, each in the order the real tool gives it (the
    keys of `mage_infra.sysml`'s reader), whatever order a caller passed them in: so that the same
    model is always the same text. Nothing here takes meaning from that order: which step follows
    which comes from the successions."""
    return replace(
        facts,
        elements=tuple(sorted(facts.elements, key=lambda e: e.qualified_name)),
        ports=tuple(sorted(facts.ports, key=lambda p: p.port)),
        directed=tuple(sorted(facts.directed, key=lambda d: (d.owner, d.name, d.direction))),
        performs=tuple(sorted(facts.performs, key=lambda p: (p.performer, p.name))),
        steps=tuple(sorted(facts.steps, key=lambda s: (s.action, s.name))),
        successions=tuple(
            sorted(facts.successions, key=lambda s: (s.action, s.source, s.target, s.guarded))
        ),
        attributes=tuple(sorted(facts.attributes, key=lambda a: (a.action, a.name))),
        joinings=tuple(sorted(facts.joinings, key=lambda j: j.qualified_name)),
        references=tuple(sorted(facts.references)),
        binds=tuple(
            sorted(
                facts.binds, key=lambda b: (b.owner, b.document, b.ports[0] or "", b.ports[1] or "")
            )
        ),
    )


@dataclass(frozen=True)
class LeafFiles:
    """The files code writes for a leaf part."""

    state: SpecFile  # `<dir>/<N>State.tla`
    run: SpecFile  # `<dir>/<N>.tla`, the module every check runs
    stub: SpecFile  # `<dir>/<N>Fill.tla`, written only when the agent's file is absent


@dataclass(frozen=True)
class NotFollowed:
    """A form of a part's behavior the skeleton does not follow yet: the part is not specified,
    and the reason is a finding of the specification pass, never a problem (rulings R30: a form
    the step rules accept may not trap the agent of a later pass)."""

    where: str  # the element, by qualified name
    reason: str


def not_followed(part: str, facts: ModelFacts) -> tuple[NotFollowed, ...]:
    """The forms of `part`'s behavior the skeleton does not follow, each with its reason; empty
    when `leaf_files` can write the part's files."""
    return _read(part, facts)[1]


def leaf_files(part: str, facts: ModelFacts) -> LeafFiles:
    """The generated files of the leaf part whose definition is `part` (`Billing::Billing`).
    A part `not_followed` names is a `ValueError` naming each such element."""
    if not any(p.performer == part for p in facts.performs):
        raise ValueError(f"{part} performs no action: it is no leaf")
    leaf, problems = _read(part, facts)
    if problems:
        raise ValueError(
            f"{part} has forms the skeleton does not follow: "
            + "; ".join(p.where for p in problems)
        )
    return LeafFiles(
        SysmlDocument(leaf.path(f"{leaf.name}State.tla"), _state(leaf)),
        SysmlDocument(leaf.path(f"{leaf.name}.tla"), _run(leaf)),
        SysmlDocument(leaf.path(f"{leaf.name}Fill.tla"), _stub(leaf)),
    )


@dataclass(frozen=True)
class DecisionRead:
    """An attribute of an action a decision reads, and the step before the decision, whose
    Effect sets it."""

    variable: str  # `attr_<A>_<name>`
    attribute: str  # `<action>::<name>`
    decisions: tuple[str, ...]  # the decisions that read it, `<action>::<step>`
    hook: str  # `<A>_<step>_Effect`, the hook that sets it


def decision_reads(part: str, facts: ModelFacts) -> tuple[DecisionRead, ...]:
    """Every attribute a decision of the part's actions reads, by the hook that sets it: the
    agent's to set from the code, in that Effect (`specs.decisions`)."""
    leaf, _ = _read(part, facts)
    return tuple(
        DecisionRead(
            f"attr_{a.short}_{name}",
            f"{a.qualified}::{name}",
            tuple(f"{a.qualified}::{d}" for d in decisions),
            f"{a.short}_{s.name}_Effect",
        )
        for a in leaf.actions
        for s in a.steps
        for name, decisions in s.sets
    )


@dataclass(frozen=True)
class FreeGuard:
    """A guard of the part's behavior the specification leaves free, in part or whole: a run may
    take its way whatever the condition says."""

    source: str  # the step its succession leaves (a decision), `<action>::<step>`
    target: str  # the step it leads to
    text: str  # what is free: the guard, or the conjuncts of it code does not read; empty: no
    # guard was read at all


def free_guards(part: str, facts: ModelFacts) -> tuple[FreeGuard, ...]:
    """Every guard the part's generated actions leave a free choice, in part or whole, sorted."""
    leaf, _ = _read(part, facts)
    return tuple(
        FreeGuard(f"{a.qualified}::{source}", f"{a.qualified}::{target}", text)
        for a in leaf.actions
        for source, target, text in a.free
    )


# --- what the facts say of the leaf ------------------------------------------------------------


@dataclass(frozen=True)
class _Channel:
    var: str  # `ch_<port>_<element>`, with `_in` or `_out` for an `inout` element
    port: str  # the part's port usage, by qualified name
    definition: str  # the port definition that types it
    element: str
    direction: str  # as seen from the part: a conjugated port's are flipped
    type: str | None

    @property
    def boolean(self) -> bool:
        return self.type == BOOLEAN

    @property
    def env(self) -> str:
        """For an element coming in: how many messages of each request the environment sent."""
        return f"env_{short_name(self.port)}_{self.element}"


@dataclass(frozen=True)
class _Pred:
    source: str  # a step's name, or `start`
    guard: str | None  # a TLA+ condition, or None
    reads: frozenset[tuple[str, str]] = frozenset()
    # the attributes of the action the guards on the way read, each with the step (a decision)
    # whose guarded succession reads it


@dataclass(frozen=True)
class _Step:
    name: str
    kind: str  # `accept`, `send`, or `action` (a step with no body: it moves the instance on)
    channel: _Channel | None  # None for an `action`
    preds: tuple[_Pred, ...]
    first: bool  # an accept or a send that opens a new request
    got: bool  # an accepted Boolean a guard or a send reads
    value: str | None  # a Boolean send: the TLA+ value it sends; None: either value
    free: str  # a Boolean send whose value code cannot read: the expression, for the comment
    says: str  # what the step does, in the model's words
    sets: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # the attributes a decision right after it reads, each with those decisions: its Effect sets
    # them


@dataclass(frozen=True)
class _Action:
    qualified: str
    short: str
    realizations: tuple[str, ...]
    steps: tuple[_Step, ...]
    attributes: tuple[str, ...]  # its Boolean attributes
    accepts: tuple[tuple[str, int, int], ...]
    # for each channel it accepts from: (its variable, the most accepts of it along one run, the
    # most inside a loop of the run, each of which counts `MaxRepeats` times)
    free: tuple[tuple[str, str, str], ...] = ()
    # each guarded succession whose guard is, in part or whole, a free choice: (the step it
    # leaves, the step it leads to, what is free)


@dataclass(frozen=True)
class _Leaf:
    qualified: str
    name: str
    folder: str
    realizations: tuple[str, ...]
    ports: tuple[tuple[str, str], ...]  # (short name, qualified name)
    channels: tuple[_Channel, ...]
    actions: tuple[_Action, ...]

    def path(self, file: str) -> str:
        return posixpath.join(self.folder, file)

    def gen_vars(self) -> list[str]:
        found: list[str] = []
        for a in self.actions:
            found += [f"step_{a.short}", f"cur_{a.short}"]
            found += [f"got_{a.short}_{s.name}" for s in a.steps if s.got]
            found += [f"attr_{a.short}_{n}" for n in a.attributes]
        found += [c.var for c in self.channels]
        found += [c.env for c in self.channels if c.direction == "in"]
        return found

    def budget(self, channel: _Channel) -> tuple[int, int]:
        """The most messages of one request the environment sends into `channel`: the most
        accepts of it along one run of any one action (a request is served once at an element),
        as a number and a multiple of `MaxRepeats`; at least one."""
        counts = [(k, m) for a in self.actions for var, k, m in a.accepts if var == channel.var]
        once = max((k for k, _ in counts), default=0)
        looped = max((m for _, m in counts), default=0)
        return (once, looped) if once or looped else (1, 0)

    def opening(self, channel: _Channel) -> list[_Channel]:
        """The other elements of `channel`'s port where a request opens (a first accept takes
        it), when `channel` is one too: a request opens at one of them only, since each is an
        arrival of its own (an order and a refund are never one request)."""
        firsts = {
            s.channel.var
            for a in self.actions
            for s in a.steps
            if s.first and s.kind == "accept" and s.channel
        }
        if channel.var not in firsts:
            return []
        return [
            c
            for c in self.channels
            if c.port == channel.port and c.var in firsts and c.var != channel.var
        ]

    @property
    def repeats(self) -> bool:
        return any(m for a in self.actions for _, _, m in a.accepts)


def _owner(qualified: str) -> str:
    return qualified.rsplit("::", 1)[0] if "::" in qualified else ""


NOT_SPECIFIED = "a form the specification does not follow yet: the part is not specified."
"""The end of every reason a form is not followed."""


def _refuse(where: str, what: str) -> NotFollowed:
    return NotFollowed(where, f"{what}, {NOT_SPECIFIED}")


def _read(part: str, given: ModelFacts) -> tuple[_Leaf, tuple[NotFollowed, ...]]:
    facts = in_order(given)
    elements = {e.qualified_name: e for e in facts.elements}
    definition = elements.get(part)
    if definition is None or definition.kind != "part def":
        raise ValueError(f"{part} is no part definition of the model")
    pieces = any(e.kind == "part" and _owner(e.qualified_name) == part for e in facts.elements)
    # a part with pieces runs its own actions in a module of its own, beside its composition's
    name = own_module(part) if pieces else short_name(part)
    folder = spec_folder(definition.document)
    problems: list[NotFollowed] = []
    performs = [p for p in facts.performs if p.performer == part]

    typings = [t for t in facts.ports if _owner(t.port) == part]
    if pieces:  # the own module takes only the ports the part's own performs bind
        bound = {feature for p in performs for _, feature in p.bindings if feature is not None}
        typings = [t for t in typings if t.port in bound]
    channels: list[_Channel] = []
    for typing in typings:
        for feature, direction in port_elements(facts, typing.definition, typing.conjugated):
            channels.append(
                _Channel(
                    channel_variable(short_name(typing.port), feature, direction),
                    typing.port,
                    typing.definition,
                    feature.name,
                    direction,
                    feature.type,
                )
            )

    actions: list[_Action] = []
    seen: set[str] = set()
    for perform in performs:
        if perform.action is None:
            problems.append(_refuse(perform.name, f"{perform.name} performs no action definition"))
            continue
        short = short_name(perform.action)
        if short in seen:
            problems.append(
                _refuse(perform.name, f"{part} performs two action definitions named {short}")
            )
            continue
        seen.add(short)
        nested = [p for p in facts.performs if p.performer == perform.action]
        problems += [
            _refuse(p.name, f"{perform.action} performs another action, {p.name}") for p in nested
        ]
        action, refused = _action(perform.action, dict(perform.bindings), channels, facts)
        problems += refused
        if not nested:
            actions.append(action)

    ports = tuple((short_name(t.port), t.port) for t in typings)
    leaf = _Leaf(
        part, name, folder, definition.realizations, ports, tuple(channels), tuple(actions)
    )
    return leaf, _sorted(problems)


def _sorted(problems: list[NotFollowed]) -> tuple[NotFollowed, ...]:
    return tuple(sorted(set(problems), key=lambda p: (p.where, p.reason)))


def port_elements(
    facts: ModelFacts, definition: str, conjugated: bool
) -> list[tuple[DirectedFeature, str]]:
    """The elements of a port definition, each with its direction as the port's part sees it
    (flipped for a conjugated port). An `inout` element comes in and goes out, so it is there
    twice: once `in`, once `out`."""
    found: list[tuple[DirectedFeature, str]] = []
    for feature in facts.directed:
        if feature.owner != definition or feature.kind not in _MESSAGE_KINDS:
            continue
        if feature.direction == "inout":
            found += [(feature, "in"), (feature, "out")]
        else:
            found.append(
                (feature, _FLIPPED[feature.direction] if conjugated else feature.direction)
            )
    return found


def channel_variable(port: str, feature: DirectedFeature, direction: str) -> str:
    """The channel of a port element, `ch_<port>_<element>`; an `inout` element has one each way,
    `ch_<port>_<element>_in` and `ch_<port>_<element>_out`."""
    base = f"ch_{port}_{feature.name}"
    return f"{base}_{direction}" if feature.direction == "inout" else base


def _action(
    qualified: str,
    bindings: dict[str, str | None],
    channels: list[_Channel],
    facts: ModelFacts,
) -> tuple[_Action, list[NotFollowed]]:
    problems: list[NotFollowed] = []
    owned = [s for s in facts.steps if s.action == qualified]
    successions = [s for s in facts.successions if s.action == qualified]
    # a decision is folded into the guarded successions out of it, a merge into the plain ones
    decides = {s.name for s in owned if s.kind in ("decide", "merge")}
    booleans = tuple(
        a.name for a in facts.attributes if a.action == qualified and a.type == BOOLEAN
    )

    for step in owned:
        where = f"{qualified}::{step.name}"
        if step.kind in ("fork", "join"):
            what = f"{where} is a {step.kind}: concurrency within one run of an action"
            problems.append(_refuse(where, what))
        elif step.kind not in ("decide", "merge", *GENERATED_KINDS):
            what = f"{where} is a {step.kind}, a step of no form the specification knows"
            problems.append(_refuse(where, what))
    messages = [s for s in owned if s.kind in ("accept", "send")]
    reached: dict[str, _Channel] = {}
    for step in messages:
        channel = _channel_of(step, bindings, channels)
        where = f"{qualified}::{step.name}"
        if channel is None:
            problems.append(
                _refuse(where, f"{where} reaches no single element of a port of the part")
            )
            continue
        reached[step.name] = channel

    boolean_accepts = {
        s.name: s
        for s in messages
        if s.kind == "accept" and s.name in reached and reached[s.name].boolean
    }
    read = _read_accepts(boolean_accepts, booleans, successions, messages)
    short = short_name(qualified)

    left_free: set[tuple[str, str, str]] = set()

    def guard(succession: Succession, source: str) -> tuple[str | None, frozenset[tuple[str, str]]]:
        """The TLA+ condition of a succession's guard, taken from `source` (the step it leaves,
        or the step before the decisions it is folded through), and the attributes it reads, each
        with the step the succession leaves."""
        if not succession.guarded:
            return None, frozenset()
        if succession.guard is None:
            left_free.add((succession.source, succession.target, ""))
            return "TRUE (* free choice *)", frozenset()
        text, attributes, unread = _guard(
            succession.guard, short, boolean_accepts, booleans, source
        )
        if unread:
            left_free.add((succession.source, succession.target, unread))
        return text, frozenset((a, succession.source) for a in attributes)

    def preds(target: str, through: tuple[str, ...] = ()) -> tuple[_Pred, ...]:
        """The steps `target` follows, each with the guards on the way: a decision is folded into
        the successions out of it, through any decisions before it (`through`: the decisions on
        the way, so that a loop of decisions alone, which takes no step, is not followed)."""
        found: list[_Pred] = []
        for succession in successions:
            if succession.target != target:
                continue
            if succession.source in decides:
                if succession.source in through:
                    continue
                for before in preds(succession.source, (*through, succession.source)):
                    condition, reads = guard(succession, before.source)
                    conditions = [g for g in (before.guard, condition) if g is not None]
                    found.append(
                        _Pred(before.source, " /\\ ".join(conditions) or None, before.reads | reads)
                    )
            else:
                condition, reads = guard(succession, succession.source)
                found.append(_Pred(succession.source, condition, reads))
        return tuple(found)

    # What `start` leads to through steps with no body only: a message step after one of them is
    # the action's first, and takes a new request.
    plain = [s.name for s in owned if s.kind == "action"]
    opening = {"start"}
    while grown := {
        name
        for name in plain
        if name not in opening and any(p.source in opening for p in preds(name))
    }:
        opening |= grown

    before_each = {step.name: preds(step.name) for step in owned if step.kind in GENERATED_KINDS}
    sets: dict[str, dict[str, set[str]]] = {}
    for found in before_each.values():
        for pred in found:
            for attribute, decision in pred.reads:
                sets.setdefault(pred.source, {}).setdefault(attribute, set()).add(decision)
    steps: list[_Step] = []
    for step in owned:
        if step.kind not in GENERATED_KINDS:
            continue
        before = before_each[step.name]
        set_here = tuple(
            (attribute, tuple(sorted(decisions)))
            for attribute, decisions in sorted(sets.get(step.name, {}).items())
        )
        if step.kind == "action":
            steps.append(
                _Step(
                    step.name, "action", None, before, False, False, None, "", _says(step), set_here
                )
            )
            continue
        channel = reached.get(step.name)
        if channel is None:
            continue
        first = any(p.source in opening for p in before)
        value, free = _sent(step, channel, short, boolean_accepts, booleans)
        steps.append(
            _Step(
                step.name,
                step.kind,
                channel,
                before,
                first,
                step.name in read,
                value,
                free,
                _says(step),
                set_here,
            )
        )

    realizations = next(
        (e.realizations for e in facts.elements if e.qualified_name == qualified), ()
    )
    return (
        _Action(
            qualified,
            short,
            realizations,
            tuple(steps),
            booleans,
            _accepts(steps),
            tuple(sorted(left_free)),
        ),
        problems,
    )


def _accepts(steps: list[_Step]) -> tuple[tuple[str, int, int], ...]:
    """For each channel the action accepts from, the most accepts of it along one run: from a
    first step (one that opens a request) until the run leads back to one. An accept inside a loop
    of the run counts `MaxRepeats` times, so it is counted apart."""
    graph: nx.DiGraph[str] = nx.DiGraph()
    graph.add_nodes_from(s.name for s in steps)
    for step in steps:
        if step.first:  # a way into a first step starts the next run
            continue
        for pred in step.preds:
            if pred.source in graph:
                graph.add_edge(pred.source, step.name)
    parts = nx.condensation(graph)
    order = list(nx.topological_sort(parts))
    takes = {s.name: s.channel.var for s in steps if s.kind == "accept" and s.channel}
    found: list[tuple[str, int, int]] = []
    for var in sorted(set(takes.values())):
        best: dict[int, tuple[int, int]] = {}
        for node in order:
            members: set[str] = parts.nodes[node]["members"]
            count = sum(1 for n in members if takes.get(n) == var)
            looped = len(members) > 1 or any(graph.has_edge(n, n) for n in members)
            before = [best[p] for p in parts.predecessors(node)]
            k = max((b[0] for b in before), default=0) + (0 if looped else count)
            m = max((b[1] for b in before), default=0) + (count if looped else 0)
            best[node] = (k, m)
        found.append((var, max(b[0] for b in best.values()), max(b[1] for b in best.values())))
    return tuple(found)


def _budget_text(budget: tuple[int, int]) -> str:
    once, looped = budget
    repeats = "MaxRepeats" if looped == 1 else f"MaxRepeats * {looped}"
    if not looped:
        return str(once)
    return repeats if not once else f"{once} + {repeats}"


def _channel_of(
    step: Step, bindings: dict[str, str | None], channels: list[_Channel]
) -> _Channel | None:
    if step.via is None:
        return None
    port = bindings.get(short_name(step.via))
    direction = "in" if step.kind == "accept" else "out"
    found = [c for c in channels if c.port == port and c.direction == direction]
    if len(found) > 1:
        wanted = step.payload if step.kind == "accept" else _new_type(step.sends)
        found = [c for c in found if c.type == wanted] if wanted else []
    return found[0] if len(found) == 1 else None


def _new_type(sends: str | None) -> str | None:
    return sends.removeprefix("new ") if sends is not None and sends.startswith("new ") else None


def _reads_accept(reads: tuple[str, str], boolean_accepts: dict[str, Step]) -> bool:
    step = boolean_accepts.get(reads[0])
    return step is not None and step.payload_name == reads[1]


def _read_accepts(
    boolean_accepts: dict[str, Step],
    booleans: tuple[str, ...],
    successions: list[Succession],
    messages: list[Step],
) -> set[str]:
    read: set[str] = set()
    for succession in successions:
        if succession.guard is not None:
            conjuncts = _conjuncts(succession.guard, boolean_accepts, booleans)
            read |= {c.accept for c in conjuncts if c.accept is not None}
    for step in messages:
        chain = _chain(step.sends) if step.kind == "send" else None
        if chain is not None and _reads_accept(chain, boolean_accepts):
            read.add(chain[0])
    return read


@dataclass(frozen=True)
class _Conjunct:
    """One conjunct of a guard: what it reads, if code can read it."""

    text: str
    negated: bool
    accept: str | None = None  # the accept whose Boolean it reads
    attribute: str | None = None  # the Boolean attribute of the action it reads


_LITERAL = re.compile(r"(not\s+)?([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?")
_NOT_A_CONJUNCTION = re.compile(r"[()]|\b(?:or|xor|implies)\b")
_AND = re.compile(r"\s+and\s+")


def _conjuncts(
    guard: SuccessionGuard, boolean_accepts: dict[str, Step], booleans: tuple[str, ...]
) -> list[_Conjunct]:
    """A guard as the conjuncts code reads: the one the real tool read (`reads`), or, for a guard
    it did not, each conjunct of an `and` of `[not] <attribute>` and `[not] <accept>.<payload>`
    (a guard with parentheses, `or`, `xor` or `implies` is one conjunct). A conjunct that names
    neither a Boolean attribute of the action nor an accepted Boolean is read as nothing."""
    if guard.reads is not None:
        step, feature = guard.reads
        if not step and feature in booleans:
            return [_Conjunct(guard.text, guard.negated, attribute=feature)]
        if step and _reads_accept(guard.reads, boolean_accepts):
            return [_Conjunct(guard.text, guard.negated, accept=step)]
        return [_Conjunct(guard.text, guard.negated)]
    text = " ".join(guard.text.split())
    pieces = [text] if _NOT_A_CONJUNCTION.search(text) else _AND.split(text)
    found: list[_Conjunct] = []
    for piece in pieces:
        match = _LITERAL.fullmatch(piece)
        if match is None:
            found.append(_Conjunct(piece, False))
            continue
        negated, name, feature = bool(match.group(1)), match.group(2), match.group(3)
        if feature is None and name in booleans:
            found.append(_Conjunct(piece, negated, attribute=name))
        elif feature is not None and _reads_accept((name, feature), boolean_accepts):
            found.append(_Conjunct(piece, negated, accept=name))
        else:
            found.append(_Conjunct(piece, negated))
    return found


def _guard(
    guard: SuccessionGuard,
    short: str,
    boolean_accepts: dict[str, Step],
    booleans: tuple[str, ...],
    source: str,
) -> tuple[str, frozenset[str], str]:
    """The TLA+ condition of a guard: what it reads of the generated variables (`got_<A>_<step>`,
    `attr_<A>_<name>`), and the rest a free choice, marked with its text. An attribute is read
    only after a step that can set it (`source` is no `start`). Also the attributes it reads, and
    the text of what stays free (empty: nothing)."""
    read: list[str] = []
    free: list[str] = []
    attributes: set[str] = set()
    for conjunct in _conjuncts(guard, boolean_accepts, booleans):
        if conjunct.accept is not None:
            variable = f"got_{short}_{conjunct.accept}[p]"
        elif conjunct.attribute is not None and source != "start":
            variable = f"attr_{short}_{conjunct.attribute}[p]"
            attributes.add(conjunct.attribute)
        else:
            free.append(conjunct.text)
            continue
        read.append(f"~{variable}" if conjunct.negated else variable)
    unread = (guard.text if not read else " and ".join(free)) if free else ""
    if unread:
        read.append(f"TRUE (* free choice: {_comment(unread)} *)")
    return " /\\ ".join(read), frozenset(attributes), unread


def _chain(sends: str | None) -> tuple[str, str] | None:
    if sends is None or sends.count(".") != 1 or " " in sends:
        return None
    step, feature = sends.split(".")
    return step, feature


def _sent(
    step: Step,
    channel: _Channel,
    short: str,
    boolean_accepts: dict[str, Step],
    booleans: tuple[str, ...],
) -> tuple[str | None, str]:
    if step.kind != "send" or not channel.boolean:
        return None, ""
    chain = _chain(step.sends)
    if chain is not None and _reads_accept(chain, boolean_accepts):
        return f"got_{short}_{chain[0]}[p]", ""
    if step.sends in booleans:
        return f"attr_{short}_{step.sends}[p]", ""
    return None, _comment(step.sends or "")


def _says(step: Step) -> str:
    if step.kind == "action":
        return f"action {step.name}"
    via = short_name(step.via) if step.via is not None else ""
    if step.kind == "accept":
        payload = (
            f"{step.payload_name} : {step.payload}" if step.payload_name else str(step.payload)
        )
        return f"action {step.name} accept {payload} via {via}"
    sends = f" {step.sends}" if step.sends is not None else ""
    return f"action {step.name} send{sends} via {via}"


def _comment(text: str) -> str:
    return text.replace("*)", "* )").replace("\n", " ")


# --- the texts ---------------------------------------------------------------------------------


def _tuple(names: list[str]) -> str:
    return "<<" + ", ".join(names) + ">>"


def _state(leaf: _Leaf) -> str:
    lines = [
        f"---- MODULE {leaf.name}State ----",
        "EXTENDS Naturals, FiniteSets",
        "",
        "\\* Written by code from the model: the constants and the generated variables.",
        f"\\* @model {leaf.name}State {leaf.qualified}",
        *(f"\\* @files {leaf.name}State {pattern}" for pattern in leaf.realizations),
        "CONSTANTS "
        + ", ".join(
            [
                "Req",
                *(f"{a.short}Inst" for a in leaf.actions),
                *(["MaxRepeats"] if leaf.repeats else []),
            ]
        ),
        'NoReq == "none"',
        "",
        "\\* The base cfg's bounds of the constants code generates, code's (mtk-dq6.49): one",
        "\\* request and one instance of each action, the fewest that run every action. More is an",
        "\\* assumption: a scenario of the Fill sets more (`Scenario_<s>_Req`).",
        'Bound_Req == {"r1"}',
        *(f'Bound_{a.short}Inst == {{"{_instance(a.short)}"}}' for a in leaf.actions),
        "",
    ]
    for a in leaf.actions:
        lines += [
            f"\\* @model step_{a.short} {a.qualified}",
            f"\\* @model cur_{a.short} {a.qualified}",
        ]
        for pattern in a.realizations:
            lines += [f"\\* @files step_{a.short} {pattern}", f"\\* @files cur_{a.short} {pattern}"]
        lines += [
            f"\\* @model got_{a.short}_{s.name} {a.qualified}::{s.name}" for s in a.steps if s.got
        ]
        lines += [f"\\* @model attr_{a.short}_{n} {a.qualified}::{n}" for n in a.attributes]
    for c in leaf.channels:
        lines += [f"\\* @model {c.var} {c.port}", f"\\* @model {c.var} {c.definition}::{c.element}"]
    for c in leaf.channels:
        if c.direction == "in":
            lines += [
                f"\\* @model {c.env} {c.port}",
                f"\\* @model {c.env} {c.definition}::{c.element}",
            ]
    gen = leaf.gen_vars()
    lines += [
        "VARIABLES " + ", ".join(gen),
        f"genVars == {_tuple(gen)}",
        "\\* What the agent's own actions may not change: every generated variable but the action",
        "\\* definitions' own attributes (attr_), whose values the model leaves to the inside.",
        f"structVars == {_tuple([v for v in gen if not v.startswith('attr_')])}",
        "====",
    ]
    return "\n".join(lines) + "\n"


def _run(leaf: _Leaf) -> str:
    lines = [
        f"---- MODULE {leaf.name} ----",
        f"EXTENDS {leaf.name}Fill",
        "",
        "\\* Written by code from the model: one action per accept and send of each performed",
        "\\* action definition. The module every check of the specification runs.",
        f"\\* @model {leaf.name} {leaf.qualified}",
        *(f"\\* @files {leaf.name} {pattern}" for pattern in leaf.realizations),
        "",
    ]
    gen = leaf.gen_vars()
    for a in leaf.actions:
        for s in a.steps:
            lines += _action_text(a, s, gen)
    incoming = [c for c in leaf.channels if c.direction == "in"]
    if incoming:
        lines += [
            "\\* The most messages of one request the environment sends into each element coming",
            "\\* in: one for each accept of it along one run of an action, MaxRepeats for one in a",
            "\\* loop of the run.",
            *(
                f"Budget_{short_name(c.port)}_{c.element} == {_budget_text(leaf.budget(c))}"
                for c in incoming
            ),
            "",
        ]
    environment = _environment(leaf, gen)
    lines += [text for _, text in environment]
    lines += [
        "",
        "GenInit ==\n    /\\ " + "\n    /\\ ".join(_inits(leaf)),
        "Init == GenInit /\\ AgentInit",
        "",
        "ModelNext =="
        + _disjunction(
            f"\\E p \\in {a.short}Inst : " + " \\/ ".join(f"{a.short}_{s.name}(p)" for s in a.steps)
            for a in leaf.actions
        ),
        "PartNext == ModelNext \\/ AgentNext",
        "EnvNext ==" + _disjunction(name for name, _ in environment),
        "vars == <<genVars, agentVars>>",
        "Spec == Init /\\ [][PartNext \\/ EnvNext]_vars",
        "",
        "\\* The hold: the agent's own actions change none of structVars.",
        "AgentKeepsGenerated == [][AgentNext => UNCHANGED structVars]_vars",
        "====",
    ]
    return "\n".join(lines) + "\n"


def _disjunction(items: Iterable[str]) -> str:
    found = list(items)
    return "".join(f"\n    \\/ {item}" for item in found) if found else " FALSE"


def _environment(leaf: _Leaf, gen: list[str]) -> list[tuple[str, str]]:
    """The open environment of each port element: for an element coming in, it sends a message of
    any request, up to the element's budget for the request and never one already waiting, and
    only while an action that takes it has instances (a scenario may leave an action at none,
    ADR 0059); for one going out, it takes any message. It reads no variable of the part (rulings
    R30): the guard on instances reads constants."""
    found: list[tuple[str, str]] = []
    for c in leaf.channels:
        if c.direction == "in":
            name = f"Env_{short_name(c.port)}_{c.element}"
            value, either = (", val |-> v", " \\E v \\in BOOLEAN :") if c.boolean else ("", "")
            message = f"[req |-> r{value}]"
            others = [v for v in gen if v not in (c.var, c.env)]
            opened = "".join(f"    /\\ {o.env}[r] = 0\n" for o in leaf.opening(c))
            text = (
                f"{name} == \\E r \\in Req :{either}\n"
                f"{_taken(leaf, c)}"
                f"    /\\ {c.env}[r] < Budget_{short_name(c.port)}_{c.element}\n"
                f"{opened}"
                f"    /\\ {message} \\notin {c.var}\n"
                f"    /\\ {c.var}' = {c.var} \\cup {{{message}}}\n"
                f"    /\\ {c.env}' = [{c.env} EXCEPT ![r] = @ + 1]\n"
                f"    /\\ UNCHANGED {_tuple(others)} /\\ UNCHANGED agentVars"
            )
        else:
            name = f"EnvTake_{short_name(c.port)}_{c.element}"
            others = [v for v in gen if v != c.var]
            text = (
                f"{name} == \\E m \\in {c.var} : {c.var}' = {c.var} \\ {{m}}\n"
                f"    /\\ UNCHANGED {_tuple(others)} /\\ UNCHANGED agentVars"
            )
        found.append((name, text))
    return found


def _taken(leaf: _Leaf, channel: _Channel) -> str:
    """The guard of the environment's sends into `channel`: one of the actions that accept it has
    an instance. Empty when no action accepts it (nothing changes for such an element)."""
    takers = [
        f"{a.short}Inst /= {{}}"
        for a in leaf.actions
        if any(var == channel.var for var, _, _ in a.accepts)
    ]
    if not takers:
        return ""
    either = takers[0] if len(takers) == 1 else "(" + " \\/ ".join(takers) + ")"
    return f"    /\\ {either}\n"


def _inits(leaf: _Leaf) -> list[str]:
    found: list[str] = []
    for a in leaf.actions:
        instances = f"[p \\in {a.short}Inst |->"
        found += [f'step_{a.short} = {instances} "start"]', f"cur_{a.short} = {instances} NoReq]"]
        found += [f"got_{a.short}_{s.name} = {instances} FALSE]" for s in a.steps if s.got]
        found += [f"attr_{a.short}_{n} = {instances} FALSE]" for n in a.attributes]
    found += [f"{c.var} = {{}}" for c in leaf.channels]
    found += [f"{c.env} = [r \\in Req |-> 0]" for c in leaf.channels if c.direction == "in"]
    return found


def _action_text(a: _Action, s: _Step, gen: list[str]) -> list[str]:
    name = f"{a.short}_{s.name}"
    step = f"step_{a.short}"
    pre = " \\/ ".join(
        f'({step}[p] = "{p.source}"' + (f" /\\ {p.guard})" if p.guard else ")") for p in s.preds
    )
    head = [
        f"\\* @model {name} {a.qualified}::{s.name}",
        f"\\* {s.says}",
        f"{name}(p) ==",
        f"    /\\ ({pre})" if pre else "    /\\ FALSE",
    ]
    sets = {f"attr_{a.short}_{n}" for n, _ in s.sets}  # its Effect sets them (a decision reads)
    if s.channel is None:  # a step with no body: the instance moves on, and the agent says how
        return [
            *head,
            f'    /\\ {step}\' = [{step} EXCEPT ![p] = "{s.name}"]',
            f"    /\\ UNCHANGED {_tuple([v for v in gen if v != step and v not in sets])}",
            f"    /\\ {name}_Guard(p)",
            f"    /\\ {name}_Effect(p)",
            "",
        ]
    ch = s.channel.var
    changed = {step, ch, *sets}
    message: list[str] = []
    if s.kind == "accept":
        message.append(f"    /\\ \\E m \\in {ch} :")
        if s.first:
            message.append(f"        /\\ m.req \\notin {{cur_{a.short}[q] : q \\in {a.short}Inst}}")
        else:
            message.append(f"        /\\ m.req = cur_{a.short}[p]")
        message.append(f"        /\\ {ch}' = {ch} \\ {{m}}")
        if s.first:
            message.append(f"        /\\ cur_{a.short}' = [cur_{a.short} EXCEPT ![p] = m.req]")
            changed.add(f"cur_{a.short}")
        if s.got:
            got = f"got_{a.short}_{s.name}"
            message.append(f"        /\\ {got}' = [{got} EXCEPT ![p] = m.val]")
            changed.add(got)
        last = [f"        /\\ {name}_Guard(p, m)", f"        /\\ {name}_Effect(p, m)"]
    else:
        # A first send (an action that calls out before anything calls it) opens a request of
        # its own, one not being served, as a first accept takes one.
        request = "req |-> r" if s.first else f"req |-> cur_{a.short}[p]"
        indent = "        " if s.first else "    "
        if not s.channel.boolean:
            message.append(f"{indent}/\\ {ch}' = {ch} \\cup {{[{request}]}}")
        elif s.value is not None:
            message.append(f"{indent}/\\ {ch}' = {ch} \\cup {{[{request}, val |-> {s.value}]}}")
        else:
            message.append(
                f"{indent}/\\ \\E v \\in BOOLEAN : {ch}' = {ch} \\cup {{[{request}, val |-> v]}} "
                f"(* free: {s.free} *)"
            )
        if s.first:
            cur = f"cur_{a.short}"
            message = [
                "    /\\ \\E r \\in Req :",
                f"        /\\ r \\notin {{{cur}[q] : q \\in {a.short}Inst}}",
                *message,
                f"        /\\ {cur}' = [{cur} EXCEPT ![p] = r]",
            ]
            changed.add(cur)
        last = [f"{indent}/\\ {name}_Guard(p)", f"{indent}/\\ {name}_Effect(p)"]
    moves = [
        f'    /\\ {step}\' = [{step} EXCEPT ![p] = "{s.name}"]',
        f"    /\\ UNCHANGED {_tuple([v for v in gen if v not in changed])}",
    ]
    # The guard and the effect come last, inside the message's `\E m` (or a first send's `\E r`):
    # TLC 1.7.4 refuses `UNCHANGED agentVars` with `agentVars == <<>>` (the stub's effect) while a
    # variable is still unassigned ("agentVars undefined in an UNCHANGED expression").
    opens = s.kind == "accept" or s.first
    body = [*moves, *message, *last] if opens else [*message, *moves, *last]
    return [*head, *body, ""]


def _sets_text(a: _Action, s: _Step) -> str:
    variables = " and ".join(f"attr_{a.short}_{n}" for n, _ in s.sets)
    return (
        f"\\* {a.short}_{s.name}_Effect sets {variables}: a decision after {s.name} reads "
        f"{'them' if len(s.sets) > 1 else 'it'}. Set each from the code's condition, with its "
        "@code tie, or as a choice (\\E v \\in BOOLEAN) where the code reads a value from outside, "
        "before UNCHANGED agentVars."
    )


def _instance(action: str) -> str:
    """The one instance of an action the base cfg runs: `issueInvoice1` for `IssueInvoice`."""
    return f"{action[:1].lower()}{action[1:]}1"


def _stub(leaf: _Leaf) -> str:
    lines = [
        f"---- MODULE {leaf.name}Fill ----",
        f"EXTENDS {leaf.name}State",
        "",
        "\\* The agent's module, the one file of the specification it writes: its own constants,",
        "\\* variables and actions, the guard and effect of each generated action, the bounds and",
        "\\* the properties. Code writes this stub once, when the file is absent.",
        f"\\* @model {leaf.name}Fill {leaf.qualified}",
        "",
        "\\* The agent's constants and variables (none yet), with their @model and @code ties.",
        "agentVars == <<>>",
        "AgentInit == TRUE",
        "",
        *(
            [
                '\\* @bound MaxRepeats "the times a loop inside one run of an action may go round"',
                "Bound_MaxRepeats == 2",
                "",
            ]
            if leaf.repeats
            else []
        ),
    ]
    for a in leaf.actions:
        for s in a.steps:
            name = f"{a.short}_{s.name}"
            arguments = "p, m" if s.kind == "accept" else "p"
            if s.sets:
                lines.append(_sets_text(a, s))
            # a decision's attribute is chosen freely until the agent ties it to the code: the
            # stub's base can run (an attribute left unset is a TLC error, mtk-dq6.49)
            chosen = [
                f"    /\\ \\E v \\in BOOLEAN : attr_{a.short}_{n}' = "
                f"[attr_{a.short}_{n} EXCEPT ![p] = v]"
                for n, _ in s.sets
            ]
            effect = (
                [f"{name}_Effect({arguments}) ==", *chosen, "    /\\ UNCHANGED agentVars"]
                if chosen
                else [f"{name}_Effect({arguments}) == UNCHANGED agentVars"]
            )
            lines += [
                f"\\* @code {name} TODO",
                f"{name}_Guard({arguments}) == TRUE",
                *effect,
                "",
            ]
    lines += [f"\\* @code {c.var} TODO" for c in leaf.channels]
    lines += [
        "",
        "\\* The agent's own actions (steps inside an action the model does not show).",
        "AgentNext == FALSE",
        "",
        "\\* The properties, each with @model and @requirement or @unstated ties.",
        "====",
    ]
    return "\n".join(lines) + "\n"
