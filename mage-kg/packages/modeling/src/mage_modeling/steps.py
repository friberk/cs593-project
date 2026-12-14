"""The form of an action's steps: what passes between parts is an accept or a send through one of
the action's port parameters, an accept takes one item its port has, a send of a new item sends
one its port sends, a called action accepts
before it sends on a port and a caller sends first, an action that accepts leads back to its
first step, and each way out of a decision is guarded. Pure: the facts in, problems out.

The facts are the real OpenSysML tool's: an action definition's own steps (`ModelFacts.steps`),
its successions by step name (`ModelFacts.successions`) and its port parameters, the directed
features of kind `port` it owns (`ModelFacts.directed`). A succession's end that names no step of
the action (a feature chain, an inherited step) is followed by its name like any other."""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence, Set
from typing import NamedTuple

from mage_core.sysml import DirectedFeature, ModelFacts, Step, Succession

from mage_modeling.kept import as_published
from mage_modeling.problems import Problem

START = "start"
BEHAVIOR = "behavior"


def step_problems(
    facts: ModelFacts,
    *,
    published: ModelFacts | None = None,
    held: frozenset[str] = frozenset({BEHAVIOR}),
) -> list[Problem]:
    """`step-unnamed`, `step-not-through-port`, `accept-not-an-item`, `send-not-an-item`,
    `send-constant-field`, `step-order`, `action-no-return` and `decision-unguarded`, for each
    action definition with steps; `send-not-an-item` and `send-constant-field` not for an action as
    `published` has it (`as_published`), and `send-constant-field` only once the `behavior` duty
    holds (ruling R34)."""
    steps: defaultdict[str, list[Step]] = defaultdict(list)
    for step in facts.steps:
        steps[step.action].append(step)
    successions: defaultdict[str, list[Succession]] = defaultdict(list)
    for succession in facts.successions:
        successions[succession.action].append(succession)
    parameters: defaultdict[str, dict[str, DirectedFeature]] = defaultdict(dict)
    features: defaultdict[str, list[DirectedFeature]] = defaultdict(list)
    for feature in facts.directed:
        features[feature.owner].append(feature)
        if feature.kind == "port":
            parameters[feature.owner][f"{feature.owner}::{feature.name}"] = feature
    port_definitions = {e.qualified_name for e in facts.elements if e.kind == "port def"}
    documents = {e.qualified_name: e.document for e in facts.elements}
    items = _Items(features, port_definitions, documents)

    found: list[Problem] = []
    for action in sorted(steps):
        own, ways, ports = steps[action], successions[action], parameters[action]
        found.extend(_unnamed(action, own))
        found.extend(_through_ports(action, own, ports))
        found.extend(_items(action, own, ports, items))
        if not as_published(published, facts, action):
            found.extend(_sent_items(action, own, ports, items))
            if BEHAVIOR in held:
                found.extend(_constant_fields(action, own, ways))
        found.extend(_order(action, own, ways, ports))
        found.extend(_return(action, own, ways))
        found.extend(_decisions(action, own, ways))
    return found


def _short(name: str) -> str:
    return name.rsplit("::", 1)[-1]


def _unnamed(action: str, steps: Iterable[Step]) -> list[Problem]:
    return [
        Problem(
            "step-unnamed",
            action,
            f"{action} has a step with no name (OpenSysML calls it {step.name}): name every step, "
            "`action <name> ...;`, so that its successions can say where it goes.",
        )
        for step in steps
        if step.name.startswith("@")
    ]


def _through_ports(
    action: str, steps: Iterable[Step], ports: Mapping[str, DirectedFeature]
) -> list[Problem]:
    names = ", ".join(f"`{_short(port)}`" for port in sorted(ports)) or "none yet"
    found: list[Problem] = []
    for step in steps:
        if step.kind not in ("accept", "send") or step.via in ports:
            continue
        what = "no `via`" if step.via is None else f"`via {step.via}`, which is no port of it"
        found.append(
            Problem(
                "step-not-through-port",
                f"{action}::{step.name}",
                f"{action}::{step.name} {step.kind}s with {what}: what passes between parts is an "
                f"accept or a send through one of the action's `in port` parameters ({names}), "
                "written `via <port>`; take the port as `in port <name> : <PortDef>;` if it is "
                "missing.",
            )
        )
    return found


def _received(port: DirectedFeature) -> tuple[str, ...]:
    """The directions of its definition's features that a port receives: `in` and `inout`, or
    `out` and `inout` when the port is conjugated (`~P`)."""
    return ("out", "inout") if port.conjugated else ("in", "inout")


def _sent(port: DirectedFeature) -> tuple[str, ...]:
    """The directions of its definition's features that a port sends: `out` and `inout`, or `in`
    and `inout` when the port is conjugated (`~P`)."""
    return ("in", "inout") if port.conjugated else ("out", "inout")


class _Items(NamedTuple):
    """What the item rules read besides the action's own ports: the directed features by owner,
    the port definitions of the model, and the document that declares each element."""

    features: Mapping[str, Sequence[DirectedFeature]]
    port_definitions: Set[str]
    documents: Mapping[str, str]


def _typed(port: DirectedFeature, items: _Items, *, sends: bool) -> set[str] | None:
    """The types of what the port sends (its definition's items and attributes in `_sent`) or
    receives (its definition's features in `_received`); None when the port is untyped or typed
    by a library's port definition, whose items are not judged."""
    if port.type is None or port.type not in items.port_definitions:
        return None
    directions = _sent(port) if sends else _received(port)
    return {
        f.type
        for f in items.features.get(port.type, ())
        if f.direction in directions
        and f.type is not None
        and (not sends or f.kind in ("item", "attribute"))
    }


def _remedy(
    action: str,
    port: DirectedFeature,
    item: str | None,
    ports: Mapping[str, DirectedFeature],
    items: _Items,
    *,
    sends: bool,
) -> str:
    """What `action` can do about an item of the type `item` that its `port`'s definition lacks,
    by where the definition is declared (`mtk-r1u.66`): in the action's own file, give it the
    item; in another part's file, which the action may not change, use an item it has, or take
    the step out for now and ask for the item in `requests`, the request's five fields in the
    words of the behavior's task. Another port parameter of the action that has the item is
    named; no port is named when none has it. The words name no action, so the problems of one
    step written in several actions are one message."""
    definition = port.type
    assert definition is not None, "a judged port has a definition"
    verb, which = ("send", "sends") if sends else ("accept", "receives")
    example = (
        "as a new one (`send new Invoice(total = takeRequest.amount) via invoices`)"
        if sends
        else "by its type (`accept order : OrderToPay`)"
    )
    has = f"{verb} one item it has, whole, {example}"
    others = sorted(
        _short(name)
        for name, other in ports.items()
        if other != port and item in (_typed(other, items, sends=sends) or ())
    )
    if others:
        has += f", or {verb} it through `{others[0]}`, which {which} it"
    # the direction the definition has the item in, as a request names it
    direction = "in" if port.conjugated == sends else "out"
    typed = item or "<Type>"
    if items.documents.get(definition) == items.documents.get(action):
        return (
            f"`{definition}` is declared in your own file: give it the item, "
            f"`{direction} item <name> : {typed};` with an `item def` for it, one item for each "
            f"arrival and each answer, or {has}."
        )
    return (
        f"`{definition}` is declared in another part's file, which you may not change: {has}; "
        "when it has none that fits, take the step out for now and ask for the item in "
        f"`requests`: `element` `{definition}`, `direction` `{direction}`, an `item` name, "
        f"`item_type` `{typed}`, and `asked_by` the action this step is in. MAGE runs your part "
        "again with the answer."
    )


def _items(
    action: str, steps: Iterable[Step], ports: Mapping[str, DirectedFeature], items: _Items
) -> list[Problem]:
    found: list[Problem] = []
    for step in steps:
        port = ports.get(step.via or "")
        if step.kind != "accept" or port is None:
            continue
        typed = _typed(port, items, sends=False)
        if typed is None:
            continue  # untyped, or a library's port definition: not judged
        offered = sorted(typed)
        if step.payload in offered:
            continue
        definition = port.type
        taken = "an untyped payload" if step.payload is None else step.payload
        how = (
            f"`{port.name}` is conjugated (`~{definition}`), so it receives the definition's `out` "
            "and `inout` features"
            if port.conjugated
            else f"`{port.name}` receives the `in` and `inout` features of {definition}"
        )
        choices = ", ".join(offered) or "none"
        remedy = _remedy(action, port, step.payload, ports, items, sends=False)
        found.append(
            Problem(
                "accept-not-an-item",
                f"{action}::{step.name}",
                f"{action}::{step.name} accepts {taken} via `{port.name}`, which is no item the "
                f"port receives: {how} ({choices}). {remedy}",
            )
        )
    return found


def _sent_items(
    action: str, steps: Iterable[Step], ports: Mapping[str, DirectedFeature], items: _Items
) -> list[Problem]:
    """A send through a port that sends nothing, or of a `new` item of a type the port does not
    send. A send of another value (a feature chain, `takeOutcome.ok`) is judged by its port only:
    the facts give no type for it."""
    found: list[Problem] = []
    for step in steps:
        port = ports.get(step.via or "")
        if step.kind != "send" or port is None:
            continue
        typed = _typed(port, items, sends=True)
        if typed is None:
            continue  # untyped, or a library's port definition: not judged
        offered = sorted(typed)
        sends = step.sends or ""
        made = sends.removeprefix("new ") if sends.startswith("new ") else None
        if offered and (made is None or made in offered):
            continue
        definition = port.type
        how = (
            f"`{port.name}` is conjugated (`~{definition}`), so it sends the definition's `in` and "
            "`inout` features"
            if port.conjugated
            else f"`{port.name}` sends the `out` and `inout` features of {definition}"
        )
        what = f"a new {made}" if made is not None else "a value"
        remedy = _remedy(action, port, made, ports, items, sends=True)
        found.append(
            Problem(
                "send-not-an-item",
                f"{action}::{step.name}",
                f"{action}::{step.name} sends {what} via `{port.name}`, which is no item the port "
                f"sends: {how} ({', '.join(offered) or 'none'}). {remedy}",
            )
        )
    return found


def _branch_reach(start: str, stop: Set[str], after: Mapping[str, Sequence[str]]) -> frozenset[str]:
    """Every step reachable from `start` without passing through any step of `stop`."""
    if start in stop:
        return frozenset()
    seen = {start}
    queue = deque([start])
    while queue:
        here = queue.popleft()
        for there in after.get(here, ()):
            if there not in seen and there not in stop:
                seen.add(there)
                queue.append(there)
    return frozenset(seen)


def _decision_branches(
    steps: Sequence[Step], successions: Sequence[Succession]
) -> list[list[frozenset[str]]]:
    """For each `decide` step of an action, the set of steps reachable along each of its outgoing
    branches before returning to the action's first step or re-entering the decision."""
    after: defaultdict[str, list[str]] = defaultdict(list)
    for succession in successions:
        after[succession.source].append(succession.target)
    firsts = {s.target for s in successions if s.source == START}
    decisions: list[list[frozenset[str]]] = []
    for step in steps:
        if step.kind != "decide":
            continue
        targets = sorted({s.target for s in successions if s.source == step.name})
        if len(targets) < 2:
            continue
        stop = firsts | {step.name}
        decisions.append([_branch_reach(target, stop, after) for target in targets])
    return decisions


def _on_other_branch(one: str, other: str, decisions: Sequence[Sequence[frozenset[str]]]) -> bool:
    """Whether some `decide` puts `one` exclusively on one outgoing branch and `other` exclusively
    on another."""
    for branches in decisions:
        for i, left in enumerate(branches):
            if one not in left:
                continue
            for j, right in enumerate(branches):
                if i != j and one not in right and other in right and other not in left:
                    return True
    return False


def _constant_fields(
    action: str, steps: Sequence[Step], successions: Sequence[Succession]
) -> list[Problem]:
    """`send-constant-field` for each Boolean or enumeration literal field of a `send new T(...)`
    when no other send of `action` through the same port gives that field another value on another
    path of a `decide`."""
    sends = [
        s
        for s in steps
        if s.kind == "send" and s.via is not None and (s.sends or "").startswith("new ")
    ]
    if not any(f.literal is not None for s in sends for f in s.sent_fields):
        return []
    decisions = _decision_branches(steps, successions)
    found: list[Problem] = []
    for step in sends:
        if step.via is None or step.sends is None:
            continue
        made = step.sends.removeprefix("new ")
        port_name = _short(step.via)
        peers = [
            other
            for other in sends
            if other.name != step.name
            and other.via == step.via
            and other.sends == step.sends
            and _on_other_branch(step.name, other.name, decisions)
        ]
        for field in step.sent_fields:
            if field.literal is None:
                continue
            if any(
                other_field.name == field.name and other_field.literal != field.literal
                for other in peers
                for other_field in other.sent_fields
            ):
                continue
            found.append(
                Problem(
                    "send-constant-field",
                    f"{action}::{step.name}",
                    f"{action}::{step.name} sends {made} via `{port_name}` with `{field.name}` "
                    f"set to the constant `{field.literal}`, and no other send of {action} "
                    f"through `{port_name}` gives `{field.name}` another value on another path "
                    "of a decision. Add a `decide` on what the code decides on, with a send for "
                    f"each outcome (or pass the accepted value), or leave `{field.name}` out of "
                    "the `new` where the action cannot know it.",
                )
            )
    return found


def _distances(successions: Iterable[Succession]) -> dict[str, int]:
    """The fewest successions from `start` to each step it reaches."""
    after: defaultdict[str, list[str]] = defaultdict(list)
    for succession in successions:
        after[succession.source].append(succession.target)
    distance = {START: 0}
    queue = deque([START])
    while queue:
        here = queue.popleft()
        for there in after[here]:
            if there not in distance:
                distance[there] = distance[here] + 1
                queue.append(there)
    return distance


def _order(
    action: str,
    steps: Sequence[Step],
    successions: Sequence[Succession],
    ports: Mapping[str, DirectedFeature],
) -> list[Problem]:
    distance = _distances(successions)
    found: list[Problem] = []
    for name, port in sorted(ports.items()):
        on_port = [s for s in steps if s.via == name and s.kind in ("accept", "send")]
        if {s.kind for s in on_port} != {"accept", "send"}:
            continue
        reached = [s for s in on_port if s.name in distance]
        if not reached:
            continue  # no step of the port is reached from `start`
        first = min(reached, key=lambda s: (distance[s.name], s.name))
        expected = "send" if port.conjugated else "accept"
        if first.kind == expected:
            continue
        role = (
            "conjugated: the action calls through it, so its first step there is a send, and "
            "then an accept of the answer"
            if port.conjugated
            else "not conjugated: the action is called through it, so its first step there is "
            "an accept, and then a send of the answer"
        )
        found.append(
            Problem(
                "step-order",
                f"{action}::{first.name}",
                f"`{port.name}` is {role}; but the first of its steps reached from `start` is "
                f"{first.name}, {'an accept' if first.kind == 'accept' else 'a send'}. Order the "
                "successions so that the port's first step comes first.",
            )
        )
    return found


def _return(action: str, steps: Iterable[Step], successions: Sequence[Succession]) -> list[Problem]:
    if not any(step.kind == "accept" for step in steps):
        return []
    firsts = sorted({s.target for s in successions if s.source == START})
    if not firsts:
        return [
            Problem(
                "action-no-return",
                action,
                f"{action} accepts but has no `first start then <step>;`: begin with its first "
                "accept, and lead its last step back to it.",
            )
        ]
    if any(s.source != START and s.target in firsts for s in successions):
        return []
    named = " or ".join(firsts)
    return [
        Problem(
            "action-no-return",
            action,
            f"{action} handles one arrival and then waits for the next, but no succession leads "
            f"back to {named}, its first step: add `first <its answer> then {firsts[0]};`.",
        )
    ]


def _decisions(
    action: str, steps: Iterable[Step], successions: Sequence[Succession]
) -> list[Problem]:
    found: list[Problem] = []
    for step in steps:
        if step.kind != "decide":
            continue
        ways = sorted((s for s in successions if s.source == step.name), key=lambda s: s.target)
        where = f"{action}::{step.name}"
        if len(ways) < 2:
            count = "no way" if not ways else "one way"
            found.append(
                Problem(
                    "decision-unguarded",
                    where,
                    f"{where} decides with {count} out: a `decide` has one guarded succession for "
                    f"each way, at least two (`first {step.name} if <condition> then <step>;`); "
                    "a step that does not choose between ways is no decision.",
                )
            )
            continue
        open_ways = [s.target for s in ways if not s.guarded]
        if open_ways:
            found.append(
                Problem(
                    "decision-unguarded",
                    where,
                    f"{where} has a way out with no condition, to {', '.join(open_ways)}: write "
                    f"each way of a `decide` with its guard "
                    f"(`first {step.name} if <condition> then {open_ways[0]};`).",
                )
            )
    return found
