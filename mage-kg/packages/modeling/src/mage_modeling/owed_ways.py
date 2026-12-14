"""Every way in and every exit is owed at the behavior pass (`mtk-dq6.50`). Pure, no IO.

**The ways in** of a part are the code graph's (`exits.way_in_exits`): each function of the part's
code that another part calls, or that nothing in the graph calls (a handler a framework calls).
A way in owes something when it has more than one path out, that is more than one exit the
behavior owes (`OWED_KINDS`): a `return`, a throw, or the end it falls through. A catch is no exit
the behavior owes: its path ends at a return or a throw inside it, which is owed, or goes on after
it. A way in with one path is listed in the evidence and owes nothing here.

A way in owes an action of the part's behavior tied to it, `@Mage::WayIn { path; symbol; }` in the
action definition (`way-in-unmodelled` at the part when none is), or a reason the part states,
`@Mage::NotAWayIn { path; symbol; reason; }` in its definition. An action may be several ways in,
one `WayIn` each. The agent copies no code: the path and the symbol are the evidence's.

**The exits** of each way in an action ties each owe the step that answers it,
`@Mage::Exit { line; symbol; step; }` in the action definition, or a reason,
`@Mage::ExitNotModelled { line; symbol; reason; }` (`exit-unanswered` at the action); `symbol`
names the way in whose exit it is. An exit is its line, never its text: two `return form;` of one
function are two exits. The step must be one a guarded succession out of a decision leads to (a
branch of its own), and no two exits may share a step (one path each).

**What it holds of order:** which exits are distinct branches, never their sequence. An exit
inside a loop and one after it are held as two branches, not as one before the other; nor is the
guard held to the code's condition (H2 reads the guard into the specification, and the
specification's ties hold the lines).

A statement that names nothing owed (an `Exit` or `ExitNotModelled` of no exit the behavior owes,
a `NotAWayIn` of no way in, a `WayIn` of no function of the part's code) is `statement-unneeded`.
A statement with an empty reason clears nothing. A statement code cannot read (a `WayIn` with no
path or symbol, an exit statement with no line, or with a symbol that names none or several of
its action's ways in) is `statement-unread`, never ignored.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mage_core.index.graph import CodeGraph
from mage_core.sysml import ModelFacts

from mage_modeling.cases import parts_of_their_own
from mage_modeling.problems import Problem
from mage_modeling.specs.exits import Exit, way_in_exits
from mage_modeling.specs.names import symbol_token
from mage_modeling.ties import piece_files

OWED_KINDS = frozenset({"return", "throw", "end"})
"""The exits the behavior owes a branch."""

_BEHAVIOR = "behavior"  # the duty the ways are held from (`steps.BEHAVIOR`)


def holds_ways(held: frozenset[str]) -> bool:
    """Whether the checks hold the ways in and their exits: from the behavior duty on."""
    return _BEHAVIOR in held


def owed_files(facts: ModelFacts, part: str, code: frozenset[str]) -> frozenset[str]:
    """The code files whose ways `part` owes: those its patterns match, but the files of a part
    with a file of its own that its patterns also hold (a piece, whose own turn owes them)."""
    own = piece_files(facts, [part], code).get(part, frozenset())
    for other in parts_of_their_own(facts):
        if other == part:
            continue
        theirs = piece_files(facts, [other], code).get(other, frozenset())
        if theirs and theirs < own:
            own -= theirs
    return own


type Way = tuple[str, str]  # (path, symbol)


@dataclass(frozen=True)
class PartWays:
    """What the code says of one part's ways: the exits of each function of its code, by
    `(path, symbol)`, and which of them are the graph's ways in."""

    part: str  # the part's definition
    exits: Mapping[Way, tuple[Exit, ...]]
    ways: tuple[Way, ...]


def part_ways(
    graph: CodeGraph, files: frozenset[str], texts: Mapping[str, str] | None, part: str
) -> PartWays:
    """The ways of `part`, whose code is `files` with their `texts`."""
    found: dict[Way, list[Exit]] = defaultdict(list)
    for node in graph.nodes:
        if node.kind != "function" or node.file not in files or node.line is None:
            continue
        if texts is not None and node.file not in texts:
            continue
        found[(node.file, symbol_token(node.label))].extend(node.exits)
    ways = tuple(sorted({(w.path, w.symbol) for w in way_in_exits(graph, files, texts)}))
    return PartWays(part, {way: tuple(e) for way, e in sorted(found.items())}, ways)


def owed(exits_of: Sequence[Exit]) -> tuple[Exit, ...]:
    """The exits the behavior owes a branch, in line order."""
    return tuple(sorted((e for e in exits_of if e.kind in OWED_KINDS), key=lambda e: e.line))


def owed_way_problems(
    facts: ModelFacts, parts: Sequence[PartWays], part: str | None = None
) -> list[Problem]:
    """`way-in-unmodelled`, `exit-unanswered`, `statement-unneeded` and `statement-unread` for each
    part of `parts` (only `part`, when given: a turn's own), sorted."""
    documents = {e.qualified_name: e.document for e in facts.elements}
    found: list[Problem] = []
    for ways in parts:
        if (part is not None and ways.part != part) or ways.part not in documents:
            continue
        actions = _actions(facts, ways.part)
        found.extend(_ways_in(facts, ways, actions))
        for action in sorted(actions):
            found.extend(_exits(facts, ways, action))
    return sorted(found, key=lambda p: (p.code, p.where, p.message))


def untied_ways(facts: ModelFacts, parts: Sequence[PartWays]) -> tuple[str, ...]:
    """The ways in with one path out (no more than one exit the behavior owes) that no action of
    their part's behavior is tied to: a finding of the run, never a problem, as
    `<part>: `<symbol>` in <path>`, sorted."""
    documents = {e.qualified_name: e.document for e in facts.elements}
    found: list[str] = []
    for ways in parts:
        if ways.part not in documents:
            continue
        tied = {(w.path, w.symbol) for w in facts.way_ins if w.owner in _actions(facts, ways.part)}
        found += [
            f"{ways.part}: `{symbol}` in {path}"
            for path, symbol in ways.ways
            if len(owed(ways.exits.get((path, symbol), ()))) <= 1 and (path, symbol) not in tied
        ]
    return tuple(sorted(found))


def _actions(facts: ModelFacts, part: str) -> set[str]:
    """The action definitions in the file of `part`'s definition: its behavior."""
    document = next(e.document for e in facts.elements if e.qualified_name == part)
    return {
        e.qualified_name
        for e in facts.elements
        if e.kind == "action def" and e.document == document
    }


def _ways_in(facts: ModelFacts, ways: PartWays, actions: set[str]) -> list[Problem]:
    tied = {(w.path, w.symbol) for w in facts.way_ins if w.owner in actions}
    stated = [n for n in facts.not_ways_in if n.owner == ways.part]
    reasoned = {(n.path, n.symbol) for n in stated if n.reason.strip()}
    owing = [way for way in ways.ways if len(owed(ways.exits.get(way, ()))) > 1]
    found = [
        _unmodelled(ways.part, way, owed(ways.exits[way]))
        for way in owing
        if way not in tied and way not in reasoned
    ]
    found += [
        Problem(
            "statement-unneeded",
            ways.part,
            f'@Mage::NotAWayIn {{ path = "{n.path}"; symbol = "{n.symbol}"; }} in {ways.part}: '
            f"`{n.symbol}` in {n.path} is no way in with more than one path that the code graph "
            "shows: remove the statement.",
        )
        for n in stated
        if (n.path, n.symbol) not in owing
    ]
    return found


def _exits(facts: ModelFacts, ways: PartWays, action: str) -> list[Problem]:
    """The problems of one action's ways in and their exits: each `WayIn` of it owes its own
    exits; each `Exit` and `ExitNotModelled` names the way in whose exit it is by `symbol`, and
    a statement code cannot read is said, never ignored."""
    ties = [w for w in facts.way_ins if w.owner == action]
    answers = [t for t in facts.exit_ties if t.owner == action]
    left = [x for x in facts.exits_not_modelled if x.owner == action]
    problems: list[Problem] = []
    readable: list[Way] = []
    for tie in ties:
        missing = [
            name for name, value in (("path", tie.path), ("symbol", tie.symbol)) if not value
        ]
        if missing:
            problems.append(
                _unread(
                    action,
                    f'@Mage::WayIn {{ path = "{tie.path}"; symbol = "{tie.symbol}"; }} in {action} '
                    f"gives no {' and no '.join(missing)}",
                )
            )
        elif (tie.path, tie.symbol) not in ways.exits:
            problems.append(
                _unneeded(
                    action,
                    f'@Mage::WayIn {{ path = "{tie.path}"; symbol = "{tie.symbol}"; }} in '
                    f"{action}: the code graph places no function `{tie.symbol}` in {tie.path} "
                    f"of {ways.part}'s code",
                )
            )
        else:
            readable.append((tie.path, tie.symbol))
    if not ties and (answers or left):
        return [_unneeded(action, f"{action} is tied to no way in (no @Mage::WayIn)")]
    owing = {way: owed(ways.exits[way]) for way in readable}
    owing = {way: found for way, found in owing.items() if len(found) > 1}
    by_step: dict[str, list[tuple[Way, int]]] = defaultdict(list)
    reasoned: set[tuple[Way, int]] = set()
    statements: list[tuple[str, str, int | None, str, bool]] = [
        ("@Mage::Exit", t.symbol, t.line, t.step, False) for t in answers
    ] + [("@Mage::ExitNotModelled", x.symbol, x.line, x.reason, True) for x in left]
    for form, symbol, line, value, is_reason in statements:
        if line is None:
            problems.append(_unread(action, f"{form} in {action} gives no line"))
            continue
        named = [way for way in readable if way[1] == symbol]
        if len(named) != 1:
            fault = (
                "names no symbol: the way in whose exit it is"
                if not symbol
                else f'names symbol "{symbol}", which is no way in its `@Mage::WayIn` ties'
                if not named
                else f'names symbol "{symbol}", which {len(named)} of its ways in share'
            )
            problems.append(_unread(action, f"{form} {{ line = {line}; }} in {action} {fault}"))
            continue
        way = named[0]
        if way not in owing or line not in {e.line for e in owing[way]}:
            problems.append(
                _unneeded(
                    action,
                    f"{form} {{ line = {line}; }} in {action}: line {line} is no exit of "
                    f"{way[1]} the behavior owes",
                )
            )
        elif is_reason:
            if value.strip():
                reasoned.add((way, line))
        else:
            by_step[value].append((way, line))
    branches = {s.target for s in facts.successions if s.action == action and s.guarded}
    answered = {key for found in by_step.values() for key in found}
    said: list[str] = []
    forms: list[str] = []
    for way, found in owing.items():
        unanswered = [e for e in found if (way, e.line) not in answered | reasoned]
        if unanswered:
            said.append(
                f"{action} is the way in `{way[1]}` in {way[0]}, and no step of it answers "
                f"{_listed(unanswered)}."
            )
            forms += [_forms(action, way, e.line) for e in unanswered]
    for step, found in sorted(by_step.items()):
        if step not in branches:
            way, line = found[0]
            said.append(
                f"line {line} is answered by {step}, which no guarded succession out of a "
                "decision leads to."
            )
            forms.append(_forms(action, way, line))
        if len(found) > 1:
            numbers = " and ".join(str(line) for _, line in sorted(found, key=lambda f: f[1]))
            said.append(f"lines {numbers} are answered by one step, {step}: one path each.")
            forms.append(_forms(action, found[1][0], found[1][1]))
    if said:
        problems.append(
            Problem(
                "exit-unanswered",
                action,
                " ".join(said)
                + " Each exit is a path the code can take: answer it by the step a guarded "
                "succession out of a decision leads to, one step for each exit, or say why the "
                "behavior does not model it. " + " ".join(forms),
            )
        )
    return problems


def _forms(action: str, way: Way, line: int) -> str:
    """The two statements that clear the exit at `line` of `way`, in `action` (its name, or "the
    action")."""
    symbol = way[1]
    return (
        f'For line {line}: `@Mage::Exit {{ line = {line}; symbol = "{symbol}"; step = '
        f'"<step>"; }}` or `@Mage::ExitNotModelled {{ line = {line}; symbol = "{symbol}"; '
        f'reason = "<why>"; }}` in {action}.'
    )


def _unread(where: str, said: str) -> Problem:
    return Problem("statement-unread", where, f"{said}: MAGE cannot read it; write it whole.")


def _unmodelled(part: str, way: Way, owing: tuple[Exit, ...]) -> Problem:
    path, symbol = way
    return Problem(
        "way-in-unmodelled",
        part,
        f"The code graph shows a way into {part}'s code that no action of its behavior is tied "
        f"to: `{symbol}` in {path}, which leaves at {_listed(owing)}. Write the action that is "
        f'this way in, tied to it in its definition: `@Mage::WayIn {{ path = "{path}"; '
        f'symbol = "{symbol}"; }}`, or say in {part} why its behavior does not model it: '
        f'`@Mage::NotAWayIn {{ path = "{path}"; symbol = "{symbol}"; reason = "<why>"; }}`. '
        "Each exit of the way in is then owed a step a guarded succession out of a decision "
        "leads to, or a reason. " + " ".join(_forms("the action", way, e.line) for e in owing),
    )


def _unneeded(where: str, said: str) -> Problem:
    return Problem("statement-unneeded", where, f"{said}: remove the statement.")


def _listed(found: Sequence[Exit]) -> str:
    items = [f"line {e.line} ({e.kind}: `{e.text}`)" for e in found]
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
