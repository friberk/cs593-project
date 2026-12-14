"""Performs written by code after a behavior turn (taming the turns, 3.8).

An action definition of the part's own file that no `perform` names gets one, on the one part
definition of that file that has a port for every port the action takes: for each port parameter
(a name, a port definition, a conjugation) exactly one port of the definition is typed the same,
and no two parameters need the same port. The perform binds each parameter to that port, written
`<Definition>::<port>` as the toy writes it, the parameters in the order of their names.

Wherever more than one definition qualifies, or none, nothing is written and the agent decides.
A part definition that has pieces is a candidate like any other (rulings R40): the perform lies
where the code receives the request, which the ports alone cannot tell when the part and one of
its pieces are typed alike, so then the explicit perform is the agent's. The action is named as
it resolves from where the perform is written: its plain name from its own package, else
qualified (a part definition shadows a package of its name). Pure; the edits are written by the
SysML tool."""

from collections import defaultdict

from mage_core.sysml import AddPerform, DirectedFeature, ModelEdit, ModelFacts, PortTyping

from mage_modeling.links import in_context
from mage_modeling.recipe import ScaffoldInput
from mage_modeling.scaffolds import free_name, lower_first


def performs_scaffold(given: ScaffoldInput) -> tuple[ModelEdit, ...]:
    """The performs the part's file lacks that the model decides alone; `()` at the nameless
    root."""
    facts = given.facts
    file = given.part.file
    if not file:
        return ()
    packages = frozenset(e.qualified_name for e in facts.elements if e.kind == "package")
    performed = {p.action for p in facts.performs}
    owners = [
        e.qualified_name for e in facts.elements if e.kind == "part def" and e.document == file
    ]
    ports = _ports(facts, owners)
    parameters: defaultdict[str, list[DirectedFeature]] = defaultdict(list)
    for feature in facts.directed:
        if feature.kind == "port":
            parameters[feature.owner].append(feature)

    edits: list[AddPerform] = []
    taken: set[tuple[str, str]] = set()
    for action in facts.elements:
        name = action.qualified_name
        if (
            action.kind != "action def"
            or action.document != file
            or name in performed
            or _owner(name) not in packages
            or in_context(action, packages)
        ):
            continue
        matches = [
            (owner, bound)
            for owner in owners
            if (bound := _bindings(parameters[name], ports[owner])) is not None
        ]
        if len(matches) != 1:
            continue
        owner, bound = matches[0]
        perform = _fresh(facts, owner, lower_first(_short(name)), taken)
        taken.add((owner, perform))
        edits.append(
            AddPerform(
                file,
                owner,
                perform,
                _reference(name, owner),
                tuple((parameter, f"{_short(owner)}::{_short(port)}") for parameter, port in bound),
            )
        )
    return tuple(edits)


def _short(name: str) -> str:
    return name.rsplit("::", 1)[-1]


def _owner(name: str) -> str:
    return name.rsplit("::", 1)[0] if "::" in name else ""


def _ports(facts: ModelFacts, owners: list[str]) -> dict[str, list[PortTyping]]:
    """The ports each part definition declares itself, with the definition and conjugation that
    type them."""
    return {owner: [t for t in facts.ports if _owner(t.port) == owner] for owner in owners}


def _bindings(
    parameters: list[DirectedFeature], ports: list[PortTyping]
) -> tuple[tuple[str, str], ...] | None:
    """For each parameter, the one port of the definition typed as it is, or None where a
    parameter has none or several, or two would be bound to one port."""
    bound: list[tuple[str, str]] = []
    for parameter in sorted(parameters, key=lambda p: p.name):
        same = [
            t.port
            for t in ports
            if (t.definition, t.conjugated) == (parameter.type, parameter.conjugated)
        ]
        if len(same) != 1:
            return None
        bound.append((parameter.name, same[0]))
    if len({port for _, port in bound}) != len(bound):
        return None
    return tuple(bound)


def _reference(action: str, owner: str) -> str:
    """The action as it resolves from `owner`: its plain name within its own package."""
    return _short(action) if _owner(action) == _owner(owner) else action


def _fresh(facts: ModelFacts, owner: str, base: str, taken: set[tuple[str, str]]) -> str:
    """`base`, else `base2`, …: the first no member of `owner` has and no perform of this call
    takes."""
    taken_here = {name for place, name in taken if place == owner}
    return free_name(facts, owner, base, taken_here)
