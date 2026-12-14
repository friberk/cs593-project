"""The composition of a part with pieces, written by code from the model and from the pieces' own
TLA+ modules (no agent, no judgment). No IO.

A part with pieces has no behavior of its own: its leaves (the parts below it that have no pieces,
flattened) do. Its specification is three modules in the folder named after the part's model file
(`specs.layout`), each named after the part's definition (`<N>`):

- `<N>System.tla` (code's): the leaves as instances. Each leaf is one `INSTANCE` of its module, its
  constants and variables renamed with its name (`<Leaf>_<name>`, except `Req`, which every leaf
  shares); the two ends of a connection share one channel per element of the port,
  `conn_<connection>_<element>`, found by following the connection through the binds down to the
  two leaf ports;
- `<N>Fill.tla` (the agent's, from a stub code writes once): its scenarios (code bounds `Req`
  in `<N>System.tla`), and the properties across the pieces and what the part's own tests reach;
- `<N>.tla` (code's, the module every check runs): one named wrapper for each action of each leaf
  (so that TLC labels a step of the trace and its coverage by the leaf's action, never by
  `PartNext`), the leaves' own steps, the environment kept only on the leaf ports no connection
  joins, `Init`, `Next` and `Spec`, a `Bound_<Leaf>_<constant>` for each constant of a leaf, the
  leaves' properties again, so that they are checked under their real neighbours, and
  `AgentKeepsGenerated`, which is the leaves' holds together.

A part with pieces that performs an action itself (rulings R40) runs those actions as one more
instance of the module the skeleton writes for them (`<N>Own`), at the ports its performs bind: a
connection to such a port joins that instance, and one no connection joins is open to the
environment, once. A part's own actions that are not followed (`own_not_followed`: a form the
skeleton does not follow, or a port they take that a `bind` also joins to a piece) are left out of
every composition that holds them, with the reason (`left_out`), and the composition is written
from its leaves.

A leaf that has no module read (a part that performs nothing, or one the agent stated has no
specification) is left out: a connection to it joins nothing, so the port of the piece on its other
end stays open, with its environment. Every tuple of the facts is taken in its own order or sorted,
so the same facts give the same text.
"""

import posixpath
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mage_core.specs import SpecFile, SpecReading
from mage_core.sysml import DirectedFeature, ModelFacts, SysmlDocument

from mage_modeling.specs import skeleton
from mage_modeling.specs.layout import spec_folder
from mage_modeling.specs.names import own_module, short_name
from mage_modeling.specs.skeleton import (
    GENERATED_KINDS,
    NOT_SPECIFIED,
    NotFollowed,
    channel_variable,
    in_order,
    port_elements,
)


@dataclass(frozen=True)
class ComposedFiles:
    """The files code writes for a part with pieces."""

    system: SpecFile  # `<dir>/<N>System.tla`
    run: SpecFile  # `<dir>/<N>.tla`, the module every check runs
    stub: SpecFile  # `<dir>/<N>Fill.tla`, written only when the agent's file is absent


@dataclass(frozen=True)
class LeafPort:
    """A port usage of a leaf part."""

    leaf: str  # the leaf's part definition, `Billing::Billing`
    port: str  # the port usage, by qualified name, `Billing::Billing::invoices`


@dataclass(frozen=True)
class JoinedPort:
    """A connection under a part, followed down to the two leaf ports it joins."""

    connection: str  # its qualified name
    ends: tuple[LeafPort, LeafPort]


@dataclass(frozen=True)
class LeafProperty:
    """A property a leaf's specification states, with the ties its `Fill` gives it, as the tags
    reader gave them: the composition states it again under the leaf's name with the same ties."""

    name: str
    models: tuple[str, ...]  # what it is tied to in the model (`@model`), in order
    requirement: str | None = None  # the requirement usage it states (`@requirement`)
    unstated: str | None = None  # why no document states it (`@unstated`), as a reason
    says: str | None = None  # the words of an unstated requirement (`@says`)


def leaves_under(part: str, facts: ModelFacts) -> tuple[str, ...]:
    """The leaf part definitions under `part`, flattened (a piece that has pieces is followed down),
    each once, sorted by name. A part with no pieces is its own leaf."""
    return tuple(sorted(set(_Model(facts).leaves(part)), key=short_name))


def parts_under(part: str, facts: ModelFacts) -> tuple[str, ...]:
    """`part`, every part with pieces below it and every leaf under it, each once, sorted."""
    model = _Model(facts)
    return tuple(sorted({*model.compositions(part), *model.leaves(part)}))


def joined_ports(part: str, facts: ModelFacts) -> tuple[JoinedPort, ...]:
    """Every connection under `part` whose two ends reach a leaf port, sorted by name. An end that
    is a port of a part with pieces is followed through the `bind` that joins it to a port of one
    of its pieces, and so on down. A connection with an end that reaches no leaf port joins
    nothing and is left out."""
    return tuple(_Model(facts).joins(part))


def own_parts(part: str, facts: ModelFacts) -> tuple[str, ...]:
    """The parts with pieces that perform an action themselves, `part` and those below it, sorted:
    each runs its own actions as one more instance in `part`'s composition, of its own module
    (`names.own_module`, rulings R40). Empty for a leaf."""
    model = _Model(facts)
    if model.kinds.get(part) != "part def" or not model.pieces(part):
        return ()
    return tuple(sorted(c for c in model.compositions(part) if model.own(c)))


def own_not_followed(part: str, facts: ModelFacts) -> tuple[NotFollowed, ...]:
    """Why the own actions of `part`, a part with pieces that performs, are not followed, each
    with its reason; empty when code writes them as a module of their own (rulings R30 and R40):
    a form the skeleton does not follow (`skeleton.not_followed`), or a port they take and send at
    that a `bind` joins to a piece's port too, whose messages could be either's."""
    model = _Model(facts)
    found = list(skeleton.not_followed(part, facts))
    for port in sorted(model.own_ports(part)):
        bound = sorted(model.bound_to(part, port))
        if bound:
            found.append(
                NotFollowed(
                    port,
                    f"{port} is where {part}'s own actions take and send their messages, and it "
                    f"is bound to {', '.join(bound)} too: whose messages it carries cannot be "
                    f"told, {NOT_SPECIFIED}",
                )
            )
    return tuple(found)


def left_out(part: str, facts: ModelFacts) -> tuple[NotFollowed, ...]:
    """What `part`'s composition leaves out, each as `(part, reason)`: the own actions of a part
    with pieces, `part` or one below it, that are not followed (`own_not_followed`). The
    composition is written without that instance, from its leaves, and every composition above it
    says so too. Empty when every part with pieces under `part` that performs has its own actions
    followed."""
    found: list[NotFollowed] = []
    for composition in own_parts(part, facts):
        reasons = own_not_followed(composition, facts)
        if not reasons:
            continue
        actions = sorted(
            {p.action for p in facts.performs if p.performer == composition and p.action}
        )
        found.append(
            NotFollowed(
                part,
                f"{composition}'s own actions ({', '.join(actions)}) are not specified: "
                + "; ".join(r.reason for r in reasons),
            )
        )
    return tuple(sorted(found, key=lambda r: r.reason))


def not_followed(part: str, facts: ModelFacts) -> tuple[NotFollowed, ...]:
    """The forms of `part`'s pieces the composition does not follow, each with its reason; empty
    when `composed_files` can write the part's files. Each is the model's structure, which the
    specification turn cannot change: the part is not specified, as a finding (rulings R30)."""
    model = _Model(facts)
    model.require_composition(part)
    found: set[NotFollowed] = set()

    def reason(where: str, what: str) -> None:
        found.add(NotFollowed(where, f"{what} {NOT_SPECIFIED}"))

    leaves = model.leaves(part)
    for leaf in sorted({x for x in leaves if leaves.count(x) > 1}):
        reason(
            leaf,
            f"{leaf} types two pieces of {part}: the composition holds one instance of each "
            "piece's module, so a definition used twice cannot be composed;",
        )
    ends = [end.port for join in model.joins(part) for end in join.ends]
    for port in sorted({x for x in ends if ends.count(x) > 1}):
        reason(
            port,
            f"{port} is joined by more than one connection: a port's channel is shared with one "
            "other port;",
        )
    named = [c for c in model.connections(part)]
    for connection in sorted(
        {c for c in named if sum(short_name(d) == short_name(c) for d in named) > 1}
    ):
        reason(
            connection,
            f"{connection} has the name {short_name(connection)}, as another connection under "
            f"{part} has: the channels of a connection are named for it;",
        )
    return tuple(sorted(found, key=lambda r: (r.where, r.reason)))


def composed_files(
    part: str,
    facts: ModelFacts,
    readings: Mapping[str, SpecReading],
    properties: Mapping[str, Sequence[LeafProperty]] | None = None,
) -> ComposedFiles:
    """The generated files of the part with pieces whose definition is `part`.

    `readings` is what the checker read of each module, by module name: for each leaf `<L>` the
    modules `<L>`, `<L>Fill` and `<L>State`, since a module's constants and variables are those of
    the modules it extends. `properties` are the properties each leaf's `Fill` states, by leaf
    module name. A part `not_followed` names, one that is no part definition, a leaf, and one with
    no piece that has a module are a `ValueError`."""
    model = _Model(facts)
    model.require_composition(part)
    problems = not_followed(part, facts)
    if problems:
        raise ValueError(
            f"{part} has forms the composition does not follow: "
            + "; ".join(p.where for p in problems)
        )
    leaves = [
        _leaf(model, leaf, readings)
        for leaf in leaves_under(part, facts)
        if short_name(leaf) in readings
    ]
    leaves += [
        _leaf(model, own, readings, own_module(own))
        for own in own_parts(part, facts)
        # read only once code wrote it, when the skeleton follows its forms; at a port bound to a
        # piece too it is left out (`own_not_followed`)
        if own_module(own) in readings and not model.shares_a_port(own)
    ]
    if not leaves:
        raise ValueError(f"no piece of {part} has a specification module to compose")
    return _Composition(model, part, leaves, properties or {}).files()


# --- what the facts say ------------------------------------------------------------------------


def _owner(qualified: str) -> str:
    return qualified.rsplit("::", 1)[0] if "::" in qualified else ""


class _Model:
    """The part definitions, their pieces, ports and binds, read once from the facts."""

    def __init__(self, given: ModelFacts) -> None:
        facts = in_order(given)
        self.facts = facts
        self.kinds = {e.qualified_name: e.kind for e in facts.elements}
        self.elements = {e.qualified_name: e for e in facts.elements}
        self.types = {referring: referred for referring, referred in reversed(facts.references)}
        self.performers = {p.performer for p in facts.performs if p.action is not None}

    def require_composition(self, part: str) -> None:
        if self.kinds.get(part) != "part def":
            raise ValueError(f"{part} is no part definition of the model")
        if not self.pieces(part):
            raise ValueError(f"{part} has no pieces: it is a leaf, and leaf_files writes its files")

    def folder(self, part: str) -> str:
        return spec_folder(self.elements[part].document)

    def pieces(self, definition: str) -> list[str]:
        """The part definitions that type the part usages `definition` owns, in model order."""
        found: list[str] = []
        for e in self.facts.elements:
            if e.kind == "part" and _owner(e.qualified_name) == definition:
                piece = self.types.get(e.qualified_name)
                if piece is not None and self.kinds.get(piece) == "part def":
                    found.append(piece)
        return found

    def leaves(self, definition: str, path: tuple[str, ...] = ()) -> list[str]:
        pieces = [p for p in self.pieces(definition) if p not in path]
        if not pieces:
            return [definition]
        return [leaf for p in pieces for leaf in self.leaves(p, (*path, definition))]

    def compositions(self, part: str, path: tuple[str, ...] = ()) -> list[str]:
        """`part` and every part with pieces below it."""
        found = [part]
        for piece in self.pieces(part):
            if piece not in path and self.pieces(piece):
                found += self.compositions(piece, (*path, part))
        return found

    def own(self, definition: str) -> bool:
        """Whether `definition` has pieces and performs an action itself (rulings R40)."""
        return definition in self.performers and bool(self.pieces(definition))

    def own_ports(self, definition: str) -> set[str]:
        """The ports of `definition` its own performs bind an action's port to."""
        return {
            feature
            for perform in self.facts.performs
            if perform.performer == definition
            for _, feature in perform.bindings
            if feature is not None
        }

    def bound_to(self, definition: str, port: str) -> set[str]:
        """The ports of `definition`'s pieces a `bind` of `definition` joins to `port`."""
        return {
            other
            for bind in self.facts.binds
            if bind.owner == definition and port in bind.ports
            for other in bind.ports
            if other is not None and other != port and _owner(other) != definition
        }

    def shares_a_port(self, definition: str) -> bool:
        """Whether a port `definition`'s own actions take is bound to a piece's port too."""
        return any(self.bound_to(definition, port) for port in self.own_ports(definition))

    def connections(self, part: str) -> list[str]:
        under = set(self.compositions(part))
        return sorted(
            j.qualified_name
            for j in self.facts.joinings
            if j.kind == "connection" and j.owner in under
        )

    def reach(self, port: str | None, seen: tuple[str, ...] = ()) -> LeafPort | None:
        """The leaf port that `port` stands for: the port itself when its owner is a leaf, else the
        port of a piece it is bound to, followed down."""
        if port is None or port in seen:
            return None
        owner = _owner(port)
        if self.kinds.get(owner) != "part def":
            return None
        if not self.pieces(owner):
            return LeafPort(owner, port)
        if self.own(owner) and not self.shares_a_port(owner) and port in self.own_ports(owner):
            # the part's own actions take and send their messages there (rulings R40); where one of
            # their ports is bound to a piece as well they are left out (`own_not_followed`), and
            # a port is followed through its bind, to the piece
            return LeafPort(owner, port)
        inward = {
            other
            for bind in self.facts.binds
            if bind.owner == owner and port in bind.ports
            for other in bind.ports
            if other is not None and other != port and _owner(other) != owner
        }
        if len(inward) != 1:
            return None
        return self.reach(next(iter(inward)), (*seen, port))

    def joins(self, part: str) -> list[JoinedPort]:
        under = set(self.compositions(part))
        found: list[JoinedPort] = []
        for joining in sorted(self.facts.joinings, key=lambda j: j.qualified_name):
            if joining.kind != "connection" or joining.owner not in under:
                continue
            one, other = (self.reach(p) for p in joining.ports)
            if one is not None and other is not None:
                found.append(JoinedPort(joining.qualified_name, (one, other)))
        return found

    def features(self, port: str) -> list[tuple[DirectedFeature, str]]:
        """The elements of a port usage's definition, each with its direction as the port's part
        sees it, as the leaf's skeleton reads them (`skeleton.port_elements`: an `inout` element
        is there once each way)."""
        found: list[tuple[DirectedFeature, str]] = []
        for typing in self.facts.ports:
            if typing.port == port:
                found += port_elements(self.facts, typing.definition, typing.conjugated)
        return found


# --- one leaf ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Leaf:
    qualified: str
    name: str
    constants: tuple[str, ...]  # without `Req`, sorted
    variables: tuple[str, ...]  # sorted
    actions: tuple[tuple[str, str, str], ...]  # (action name, step name, the step's qualified name)
    ports: tuple[tuple[str, str], ...]  # (short name, port usage) of the leaf's ports, sorted
    fill_names: tuple[str, ...]  # what `<Leaf>Fill` and the modules it extends declare, sorted


def _chain(
    module: str, readings: Mapping[str, SpecReading], seen: tuple[str, ...] = ()
) -> list[SpecReading]:
    """The module's reading and those of the modules it extends that were read, down."""
    reading = readings.get(module)
    if reading is None or module in seen:
        return []
    found = [reading]
    for extended in reading.extends:
        found += _chain(extended, readings, (*seen, module))
    return found


def _leaf(
    model: _Model, qualified: str, readings: Mapping[str, SpecReading], name: str | None = None
) -> _Leaf:
    """A leaf of the composition: a part with no pieces, or, with `name` (its own module), the own
    actions of a part with pieces, at the ports they are bound to."""
    name = name if name is not None else short_name(qualified)
    if f"{name}Fill" not in readings:
        raise ValueError(f"no reading of {name}Fill, the module that holds {name}'s bounds")
    chain = _chain(name, readings)
    fill = _chain(f"{name}Fill", readings)
    fill_names = sorted({n for r in fill for n in (*r.constants, *r.variables)})
    constants = sorted({c for r in chain for c in r.constants if c != "Req"})
    variables = sorted({v for r in chain for v in r.variables})
    actions: list[tuple[str, str, str]] = []
    performed = sorted(
        {p.action for p in model.facts.performs if p.performer == qualified and p.action},
        key=lambda a: short_name(a),
    )
    for action in performed:
        actions += [
            (short_name(action), s.name, f"{action}::{s.name}")
            for s in model.facts.steps
            if s.action == action and s.kind in GENERATED_KINDS
        ]
    own = model.own_ports(qualified) if model.pieces(qualified) else None
    ports = sorted(
        {
            (short_name(t.port), t.port)
            for t in model.facts.ports
            if _owner(t.port) == qualified and (own is None or t.port in own)
        }
    )
    return _Leaf(
        qualified,
        name,
        tuple(constants),
        tuple(variables),
        tuple(actions),
        tuple(ports),
        tuple(fill_names),
    )


# --- the texts ---------------------------------------------------------------------------------


def _tuple(names: Sequence[str]) -> str:
    return "<<" + ", ".join(names) + ">>"


def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class _Composition:
    def __init__(
        self,
        model: _Model,
        part: str,
        leaves: list[_Leaf],
        properties: Mapping[str, Sequence[LeafProperty]],
    ) -> None:
        self.model = model
        self.part = part
        self.name = short_name(part)
        self.leaves = leaves
        self.properties = properties
        self.included = {leaf.qualified for leaf in leaves}
        self.joins = [
            j for j in model.joins(part) if all(end.leaf in self.included for end in j.ends)
        ]
        self.joined = {(end.leaf, end.port) for j in self.joins for end in j.ends}
        self.shared: dict[tuple[str, str], str] = {}
        for join in self.joins:
            for side, end in enumerate(join.ends):
                leaf = next(x for x in leaves if x.qualified == end.leaf)
                other = short_name(join.ends[1 - side].leaf)
                for feature, direction in model.features(end.port):
                    var = channel_variable(short_name(end.port), feature, direction)
                    shared = f"conn_{short_name(join.connection)}_{feature.name}"
                    if feature.direction == "inout":  # one channel each way, named for its end
                        shared += f"_to_{leaf.name if direction == 'in' else other}"
                    if var in leaf.variables:
                        self.shared[(leaf.name, var)] = shared
        self.own = {
            leaf.name: sorted(
                {self.shared.get((leaf.name, v), f"{leaf.name}_{v}") for v in leaf.variables}
            )
            for leaf in leaves
        }
        self.all_vars = sorted({v for names in self.own.values() for v in names})

    def files(self) -> ComposedFiles:
        folder = self.model.folder(self.part)
        return ComposedFiles(
            SysmlDocument(posixpath.join(folder, f"{self.name}System.tla"), self.system()),
            SysmlDocument(posixpath.join(folder, f"{self.name}.tla"), self.run()),
            SysmlDocument(posixpath.join(folder, f"{self.name}Fill.tla"), self.stub()),
        )

    def header(self, module: str) -> list[str]:
        lines = [f"\\* @model {module} {self.part}"]
        lines += [
            f"\\* @files {module} {pattern}"
            for pattern in self.model.elements[self.part].realizations
        ]
        return lines

    def others(self, leaf: _Leaf) -> str:
        unchanged = [v for v in self.all_vars if v not in self.own[leaf.name]]
        return f"UNCHANGED {_tuple(unchanged)}" if unchanged else ""

    # `<N>System.tla`

    def system(self) -> str:
        names = ", ".join(leaf.name for leaf in self.leaves)
        joined = ", ".join(
            f"{short_name(j.connection)} "
            f"({short_name(j.ends[0].leaf)}.{short_name(j.ends[0].port)} to "
            f"{short_name(j.ends[1].leaf)}.{short_name(j.ends[1].port)})"
            for j in self.joins
        )
        constants = ["Req"] + [f"{leaf.name}_{c}" for leaf in self.leaves for c in leaf.constants]
        lines = [
            f"---- MODULE {self.name}System ----",
            "EXTENDS Naturals, FiniteSets",
            "",
            f"\\* Written by code from the model: the composition of {names}"
            + (f", joined by {joined}." if joined else "."),
            "\\* Each piece is an instance of its own module, its constants and variables renamed",
            "\\* with its name; the two ends of a connection share one channel.",
            *self.header(f"{self.name}System"),
        ]
        for join in self.joins:
            elements = sorted(
                {
                    var
                    for (leaf, var), conn in self.shared.items()
                    if conn.startswith(f"conn_{short_name(join.connection)}_")
                    for var in (conn,)
                    if leaf
                }
            )
            lines += [f"\\* @model {conn} {join.connection}" for conn in elements]
        lines += [
            "CONSTANTS " + ", ".join(constants),
            "VARIABLES " + ", ".join(self.all_vars),
            f"vars == {_tuple(self.all_vars)}",
            "",
            "\\* The base cfg's bound of the requests, code's (mtk-dq6.49): one; a scenario of the",
            "\\* Fill sets more (`Scenario_<s>_Req`).",
            'Bound_Req == {"r1"}',
            "",
        ]
        for leaf in self.leaves:
            lines.append(f"{leaf.name} == INSTANCE {leaf.name} WITH")
            substitutions = [
                f"{v} <- {self.shared.get((leaf.name, v), f'{leaf.name}_{v}')}"
                for v in leaf.variables
            ]
            substitutions.append("Req <- Req")
            substitutions += [f"{c} <- {leaf.name}_{c}" for c in leaf.constants]
            lines += [f"    {s}," for s in substitutions[:-1]] + [f"    {substitutions[-1]}"]
        lines += [
            "",
            "\\* A bound is read through an instance of the piece's `Fill` that names no constant",
            "\\* of the composition: read through the piece's own instance, it would be defined",
            "\\* by the constant a cfg gives it, and TLC cannot evaluate that.",
        ]
        for leaf in self.leaves:
            names = [f"{n} <- {{}}" for n in leaf.fill_names]
            if not names:
                lines.append(f"Bounds_{leaf.name} == INSTANCE {leaf.name}Fill")
                continue
            lines.append(f"Bounds_{leaf.name} == INSTANCE {leaf.name}Fill WITH")
            lines += [f"    {n}," for n in names[:-1]] + [f"    {names[-1]}"]
        lines.append("====")
        return "\n".join(lines) + "\n"

    # `<N>.tla`

    def run(self) -> str:
        lines = [
            f"---- MODULE {self.name} ----",
            f"EXTENDS {self.name}Fill",
            "",
            "\\* Written by code from the model: one named wrapper for each action of each piece,",
            "\\* so that a step of a trace and its coverage are labelled by the piece's action;",
            "\\* the pieces' own steps and environment; `Init`, `Next` and `Spec`; and the pieces'",
            "\\* bounds and properties again. The module every check of the specification runs.",
            *self.header(self.name),
            "",
        ]
        model_actions: list[str] = []
        agent_actions: list[str] = []
        env_actions: list[str] = []
        for leaf in self.leaves:
            for action, step, qualified in leaf.actions:
                wrapper = f"{leaf.name}_{action}_{step}"
                model_actions.append(wrapper)
                lines += [
                    f"\\* @model {wrapper} {qualified}",
                    f"{wrapper} ==",
                    f"    \\E p \\in {leaf.name}_{action}Inst :",
                    f"        /\\ {leaf.name}!{action}_{step}(p)",
                ]
                if self.others(leaf):
                    lines.append(f"        /\\ {self.others(leaf)}")
                lines.append("")
            wrapper = f"{leaf.name}_AgentNext"
            agent_actions.append(wrapper)
            lines += [
                f"\\* @model {wrapper} {leaf.qualified}",
                f"{wrapper} ==",
                f"    /\\ {leaf.name}!AgentNext",
            ]
            if self.others(leaf):
                lines.append(f"    /\\ {self.others(leaf)}")
            lines.append("")
        for leaf in self.leaves:
            for short, port in leaf.ports:
                if (leaf.qualified, port) in self.joined:
                    continue
                for feature, direction in self.model.features(port):
                    kind = "Env" if direction == "in" else "EnvTake"
                    wrapper = f"{leaf.name}_{kind}_{short}_{feature.name}"
                    env_actions.append(wrapper)
                    lines += [
                        f"\\* @model {wrapper} {port}",
                        f"{wrapper} ==",
                        f"    /\\ {leaf.name}!{kind}_{short}_{feature.name}",
                    ]
                    if self.others(leaf):
                        lines.append(f"    /\\ {self.others(leaf)}")
                    lines.append("")
        lines.append("Init == " + " /\\ ".join(f"{leaf.name}!Init" for leaf in self.leaves))
        for name, actions in (("ModelNext", model_actions), ("AgentNext", agent_actions)):
            lines += [f"{name} =="] + [f"    \\/ {a}" for a in actions]
        lines.append("PartNext == ModelNext \\/ AgentNext")
        lines += (
            ["EnvNext =="] + [f"    \\/ {a}" for a in env_actions]
            if env_actions
            else ["EnvNext == FALSE"]
        )
        lines.append("Spec == Init /\\ [][PartNext \\/ EnvNext]_vars")
        lines.append(
            "AgentKeepsGenerated == "
            + " /\\ ".join(f"{leaf.name}!AgentKeepsGenerated" for leaf in self.leaves)
        )
        lines.append("")
        lines.append(
            "\\* The pieces' bounds, so that a cfg of the composition is written as a piece's is."
        )
        for leaf in self.leaves:
            lines += [
                f"Bound_{leaf.name}_{c} == Bounds_{leaf.name}!Bound_{c}" for c in leaf.constants
            ]
        for leaf in self.leaves:
            for prop in self.properties.get(leaf.name, ()):
                lines += self.alias(leaf, prop)
        lines.append("====")
        return "\n".join(lines) + "\n"

    def alias(self, leaf: _Leaf, prop: LeafProperty) -> list[str]:
        name = f"{leaf.name}_{prop.name}"
        lines = ["", *(f"\\* @model {name} {model}" for model in prop.models)]
        if prop.requirement is not None:
            lines.append(f"\\* @requirement {name} {prop.requirement}")
        if prop.unstated is not None:
            lines.append(f"\\* @unstated {name} {_quoted(prop.unstated)}")
        if prop.says is not None:
            lines.append(f"\\* @says {name} {_quoted(prop.says)}")
        lines.append(f"{name} == {leaf.name}!{prop.name}")
        return lines

    # `<N>Fill.tla`

    def stub(self) -> str:
        lines = [
            f"---- MODULE {self.name}Fill ----",
            f"EXTENDS {self.name}System",
            "",
            "\\* Yours. Code writes this file once and never again while it exists. The pieces'",
            "\\* own modules hold what each piece does: here are the number of requests the checks",
            "\\* follow, and the properties that hold across the pieces, over the pieces'",
            "\\* variables (`<Piece>_<variable>`) and their instances (`<Piece>!<operator>`).",
            "====",
        ]
        return "\n".join(lines) + "\n"
