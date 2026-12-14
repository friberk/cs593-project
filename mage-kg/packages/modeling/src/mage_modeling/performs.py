"""Who performs an action: a perform names an action definition, every port an action takes is
bound to a port of its performer typed as the action takes it, every action definition is
performed, and no behavior lies outside the system. A part with pieces may perform an action
itself, where the code receives the request at it (rulings R40). Pure: the facts in, problems
out.

The performs are the real OpenSysML tool's (`ModelFacts.performs`; the fake reads none), and a
perform's action and bindings are read as `Perform` documents them."""

from collections import defaultdict
from collections.abc import Iterable

from mage_core.sysml import DirectedFeature, ModelElement, ModelFacts, Perform, PortTyping

from mage_modeling.kept import as_published
from mage_modeling.links import in_context
from mage_modeling.problems import Problem


def perform_problems(facts: ModelFacts, *, published: ModelFacts | None = None) -> list[Problem]:
    """`perform-untyped`, `perform-misbound`, `action-unperformed` and `behavior-outside`. A
    perform, its action and the ports it binds as `published` has them (`as_published`) get no
    `perform-untyped`, and no `perform-misbound` for a port typed otherwise than the action takes
    it: the turn did not write them (rulings R39)."""
    packages = frozenset(e.qualified_name for e in facts.elements if e.kind == "package")
    contexts = {
        e.qualified_name for e in facts.elements if e.kind == "package" and in_context(e, packages)
    }
    ports = _ports_of(facts.elements)
    parameters: defaultdict[str, list[DirectedFeature]] = defaultdict(list)
    for feature in facts.directed:
        if feature.kind == "port":
            parameters[feature.owner].append(feature)
    typings = {t.port: t for t in facts.ports}

    found: list[Problem] = []
    for perform in facts.performs:
        kept = as_published(published, facts, perform.name)
        if not kept:
            found.extend(_untyped(perform))
        mine = not kept or not all(
            as_published(published, facts, name)
            for name in (perform.action or "", *(f for _, f in perform.bindings if f))
        )
        found.extend(_misbound(perform, ports, parameters, typings if mine else {}))
        if _top(perform.performer) in contexts:
            found.extend(_outside(perform.name, "perform"))
    performed = {p.action for p in facts.performs if p.action is not None}
    for element in facts.elements:
        if element.kind != "action def":
            continue
        if _top(element.qualified_name) in contexts:
            found.extend(_outside(element.qualified_name, "action definition"))
        elif element.qualified_name not in performed:
            found.append(_unperformed(element))
    return found


def _top(name: str) -> str:
    return name.split("::", 1)[0]


def _short(name: str) -> str:
    return name.rsplit("::", 1)[-1]


def _owner(name: str) -> str:
    return name.rsplit("::", 1)[0] if "::" in name else ""


def _ports_of(elements: Iterable[ModelElement]) -> dict[str, set[str]]:
    """The port usages of each definition, by qualified name."""
    ports: defaultdict[str, set[str]] = defaultdict(set)
    for element in elements:
        if element.kind == "port":
            ports[_owner(element.qualified_name)].add(element.qualified_name)
    return ports


def _untyped(perform: Perform) -> list[Problem]:
    if perform.action is not None:
        return []
    name = _short(perform.name)
    return [
        Problem(
            "perform-untyped",
            perform.name,
            f"{perform.name} performs no action definition: name the one it performs, "
            f"`perform action {name} : <ActionDefinition> {{ in port <port> = "
            f"{_short(perform.performer)}::<its port>; ... }}`.",
        )
    ]


def _typed(definition: str, conjugated: bool) -> str:
    return f"`{'~' if conjugated else ''}{definition}`"


def _misbound(
    perform: Perform,
    ports: dict[str, set[str]],
    parameters: dict[str, list[DirectedFeature]],
    typings: dict[str, PortTyping],
) -> list[Problem]:
    if perform.action is None:
        return []
    own = ports.get(perform.performer, set())
    taken = {p.name: p for p in parameters.get(perform.action, ())}
    faults: list[str] = []
    for port, feature in perform.bindings:
        if feature is None:
            faults.append(f"`{port}` is bound to something that names no port")
        elif feature not in own:
            faults.append(f"`{port}` is bound to {feature}, which is no port of the performer")
        elif (parameter := taken.get(port)) is not None and parameter.type is not None:
            typing = typings.get(feature)
            if typing is not None and (typing.definition, typing.conjugated) != (
                parameter.type,
                parameter.conjugated,
            ):
                faults.append(
                    f"`{port}` is bound to {feature}, typed "
                    f"{_typed(typing.definition, typing.conjugated)}, but the action takes it as "
                    f"{_typed(parameter.type, parameter.conjugated)}"
                )
    bound = {port for port, _ in perform.bindings}
    faults.extend(
        f"`{p.name}` is bound to nothing"
        for p in sorted(parameters.get(perform.action, ()), key=lambda p: p.name)
        if p.name not in bound
    )
    if not faults:
        return []
    mine = ", ".join(f"`{_short(name)}`" for name in sorted(own)) or "none"
    return [
        Problem(
            "perform-misbound",
            perform.name,
            f"{perform.name} performs {perform.action}, and "
            + "; ".join(faults)
            + f". Bind each port the action takes to a port of {perform.performer} itself, "
            f"`in port <name> = {_short(perform.performer)}::<its port>;` (its ports: {mine}); "
            "add the port to the part if it has none for it.",
        )
    ]


def _outside(name: str, what: str) -> list[Problem]:
    return [
        Problem(
            "behavior-outside",
            name,
            f"The {what} {name} lies outside the system: a part outside it is a black box behind "
            "a port and has no behavior. Remove it.",
        )
    ]


def _unperformed(action: ModelElement) -> Problem:
    name = action.qualified_name
    return Problem(
        "action-unperformed",
        name,
        f"No part performs {name}: write `perform action <name> : {_short(name)} "
        "{ in port <port> = <Part>::<its port>; ... }` in the part definition, or in the piece, "
        "that the way in arrives at; or delete the action if it is no way in.",
    )
