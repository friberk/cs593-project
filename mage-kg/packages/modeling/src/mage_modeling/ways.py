"""The outside parts a use case's ways go through are its actors (`actor-missing`). Pure: the
facts in, problems out.

A use case's step is typed by a way in, an action definition. The way goes through the ports its
performs bind (`Perform.bindings`, the part's port usages), and on from each port through the
binds and connections that join it (`ModelFacts.binds`, `Joining.ports`), either way. Where it
arrives at a port that another part's action is performed at, that action carries it on through
the other ports its perform binds (a piece in between: Checkout calls the gateway piece, which
calls the card provider). Every port it reaches that belongs to a part definition of the system's
outside (`cases.actor_definitions`) names an outside part the use case needs as an actor.

The ports the way's own performs bind are where it starts, not where it arrives: another action
performed at the same port of the same part is another way, and is not followed. An outside part
is where a way leaves the system, so nothing is followed beyond its ports. Performs are read by
the real OpenSysML tool only."""

from collections import defaultdict, deque
from collections.abc import Iterable

from mage_core.sysml import ModelFacts

from mage_modeling.cases import REQUIREMENTS, actor_definitions, system_of
from mage_modeling.problems import Problem


def way_problems(
    facts: ModelFacts, model_files: frozenset[str], held: frozenset[str]
) -> list[Problem]:
    """`actor-missing` at a use case, for each outside part one of its ways goes through that
    none of its actors is typed by, once the requirements duty holds and the system has a name.
    An actor more than its ways reach is never refused: who starts a use case is the agent's."""
    system = system_of(model_files)
    if REQUIREMENTS not in held or system is None:
        return []
    outside = {e.qualified_name for e in actor_definitions(facts, system)}
    if not outside:
        return []
    joined: defaultdict[str, set[str]] = defaultdict(set)
    for one, other in [b.ports for b in facts.binds] + [j.ports for j in facts.joinings]:
        if one is not None and other is not None:
            joined[one].add(other)
            joined[other].add(one)
    started: defaultdict[str, set[str]] = defaultdict(set)  # action definition -> its ports
    carried: defaultdict[str, set[str]] = defaultdict(set)  # port -> the ports its actions bind
    for perform in facts.performs:
        ports = {port for _, port in perform.bindings if port is not None}
        if perform.action is not None:
            started[perform.action] |= ports
        for port in ports:
            carried[port] |= ports

    found: list[Problem] = []
    for case in sorted(facts.cases, key=lambda c: c.qualified_name):
        if case.kind != "use case":
            continue
        through: dict[str, str] = {}  # outside part -> the first way that goes through it
        for step in sorted(case.steps):
            for part in _reached(started[step], joined, carried, outside):
                through.setdefault(part, step)
        for part in sorted(through.keys() - set(case.actors)):
            name = part.rsplit("::", 1)[-1]
            actor = name[:1].lower() + name[1:]
            found.append(
                Problem(
                    "actor-missing",
                    case.qualified_name,
                    f"The use case {case.qualified_name} has no actor typed by {part}, and its "
                    f"way in {through[part]} goes through {part}: add `actor {actor} : {part};`.",
                )
            )
    return found


def _reached(
    start: Iterable[str],
    joined: defaultdict[str, set[str]],
    carried: defaultdict[str, set[str]],
    outside: set[str],
) -> set[str]:
    """The outside parts whose ports the way reaches from the ports it starts at."""
    seen = set(start)
    queue = deque(sorted(seen))
    parts: set[str] = set()
    while queue:
        port = queue.popleft()
        owner = port.rsplit("::", 1)[0]
        if owner in outside:
            parts.add(owner)
            continue
        for other in sorted(joined[port]):
            if other in seen:
                continue
            seen.add(other)
            queue.append(other)
            if other.rsplit("::", 1)[0] in outside:
                continue
            # arriving at a port an action is performed at: that action carries the way on
            for next_port in sorted(carried[other] - seen):
                seen.add(next_port)
                queue.append(next_port)
    return parts
