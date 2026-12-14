"""Every exit of a way in is owed (`mtk-dq6.45`), as a property became owed: each exit of a code
symbol that a Fill's `@code` ties cite for the steps of an action is quoted by a tie of that
action's, or stated as not modelled with a reason (`@exit-not-modelled <path> <symbol>
"<quote>" "<reason>"`), or answered already by the action's behavior (its `@Mage::Exit`, or its
`@Mage::ExitNotModelled` with a reason, `behavior_answered`), or the Fill is
`spec-exit-unaccounted`. A catch is no exit owed, as the behavior owes none (`mtk-dq6.55`). No
IO.

The exits are `exits.exits` over the symbol's extent in the graph (`exits.node_extents`); a tie
or a statement accounts for an exit when its quote (white space collapsed) is found in the file
over the exit's line. Two exits with the same text (two `return form;`) are both accounted for by
one quote of it: they answer alike. An action's ties are those of its elements named
`<A>_...` (its generated steps and hooks, and the actions of the agent's that carry its name)."""

from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

from mage_core.index.graph import CodeGraph
from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts

from mage_modeling.findings import ExitNotModelled
from mage_modeling.owed_ways import OWED_KINDS
from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec
from mage_modeling.specs.exits import Exit
from mage_modeling.specs.holds import occurrences
from mage_modeling.specs.layout import FILL
from mage_modeling.specs.names import short_name, symbol_token
from mage_modeling.specs.tags import CodeTie, SpecTags, read_tags

_ASK = "On which path does the code leave here, and what does it answer?"


def exit_problems(
    spec: PartSpec, facts: ModelFacts, graph: CodeGraph, texts: Mapping[str, str]
) -> list[Problem]:
    """`spec-exit-unaccounted` at the part's Fill: for each action the part performs and each
    code symbol its ties cite, the exits no tie of the action quotes and no statement states as
    not modelled (one problem for each action and symbol); and for each statement whose quote is
    no exit of its symbol. A symbol the graph does not place, or a file with no text, owes
    nothing here: the rules of the ties report it."""
    fill = next(
        (f for f in spec.files if PurePosixPath(f.path).name == f"{spec.module}{FILL}"), None
    )
    if fill is None:
        return []
    tags = read_tags(fill.text, fill.path)
    exits_by_symbol = _graph_exits(graph)
    stated = [(tie, reason) for tie, reason in tags.exit_not_modelled if reason.strip()]
    found: list[Problem] = []
    for tie, _ in tags.exit_not_modelled:
        symbol_exits = _symbol_exits(tie.path, tie.symbol, exits_by_symbol, texts)
        if symbol_exits is not None and not _accounts(tie, symbol_exits, texts):
            found.append(
                Problem(
                    "spec-exit-unaccounted",
                    f"{fill.path}:{tie.line}",
                    f'@exit-not-modelled {tie.path} {tie.symbol} "{tie.quote}": the quote is no '
                    f"exit of {tie.symbol}; quote the line where it leaves: "
                    + ", ".join(f"line {e.line} (`{e.text}`)" for e in symbol_exits)
                    + ".",
                )
            )
    performed = {p.action for p in facts.performs if p.performer == spec.part and p.action}
    answered = behavior_answered(facts, performed)
    actions = sorted({short_name(action) for action in performed})
    for action in actions:
        ties = [
            tie
            for element, element_ties in tags.code.items()
            if element == action or element.startswith(f"{action}_")
            for tie in element_ties
        ]
        for path, symbol in sorted({(tie.path, tie.symbol) for tie in ties}):
            symbol_exits = _symbol_exits(path, symbol, exits_by_symbol, texts)
            if symbol_exits is None:
                continue
            accounting = [t for t in ties if (t.path, t.symbol) == (path, symbol)]
            accounting += [t for t, _ in stated if (t.path, t.symbol) == (path, symbol)]
            # a catch is no exit, and one the behavior answers is accounted for (mtk-dq6.55)
            left = [
                e
                for e in symbol_exits
                if e.kind in OWED_KINDS
                and (path, symbol, e.line) not in answered
                and not any(_accounts(t, (e,), texts) for t in accounting)
            ]
            if left:
                found.append(_unaccounted(fill.path, action, path, symbol, left))
    return found


def behavior_answered(facts: ModelFacts, actions: Iterable[str]) -> frozenset[tuple[str, str, int]]:
    """The exits the behavior of `actions` (action definitions) already answers, as
    `(path, symbol, line)`: each `@Mage::Exit`, and each `@Mage::ExitNotModelled` with a reason,
    of a way in its `@Mage::WayIn` ties name by symbol (the action's one way in when it names
    none). An exit the behavior left open has no statement, and stays owed (`mtk-dq6.55`)."""
    wanted = set(actions)
    ways = {
        action: [(w.path, w.symbol) for w in facts.way_ins if w.owner == action and w.path]
        for action in wanted
    }
    statements = [(t.owner, t.symbol, t.line) for t in facts.exit_ties] + [
        (x.owner, x.symbol, x.line) for x in facts.exits_not_modelled if x.reason.strip()
    ]
    found: set[tuple[str, str, int]] = set()
    for owner, symbol, line in statements:
        if owner not in wanted or line is None:
            continue
        named = [
            way for way in ways[owner] if way[1] == symbol or (not symbol and len(ways[owner]) == 1)
        ]
        if len(named) == 1:
            found.add((*named[0], line))
    return frozenset(found)


def exits_not_modelled(tags: SpecTags) -> tuple[tuple[str, str, str, str], ...]:
    """The exits a Fill states as not modelled, with a reason, as `(path, symbol, quote,
    reason)`, in the order written: what the findings list of what the specification leaves
    out."""
    return tuple(
        (tie.path, tie.symbol, tie.quote, reason)
        for tie, reason in tags.exit_not_modelled
        if reason.strip()
    )


def _unaccounted(fill: str, action: str, path: str, symbol: str, left: list[Exit]) -> Problem:
    lines = ", ".join(f"line {e.line} ({e.kind}: `{e.text}`)" for e in left)
    return Problem(
        "spec-exit-unaccounted",
        fill,
        f"{action}'s steps are tied to {symbol} in {path}, which leaves it where no tie of "
        f"{action}'s quotes it and no @exit-not-modelled states it: {lines}. {_ASK} Tie each "
        f"to the step or outcome that answers it (\\* @code {action}_<step> {path} {symbol} "
        '"<the line>"), or state why the specification leaves it out: '
        '\\* @exit-not-modelled <path> <symbol> "<the line>" "<why>".',
    )


def _graph_exits(graph: CodeGraph) -> dict[tuple[str, str], tuple[Exit, ...]]:
    """Each symbol's AST exits, by `(path, symbol)` as a tie names it."""
    found: dict[tuple[str, str], list[Exit]] = {}
    for node in graph.nodes:
        if node.file is None or node.kind == "file" or node.line is None:
            continue
        found.setdefault((node.file, symbol_token(node.label)), []).extend(node.exits)
    return {key: tuple(sorted(items, key=lambda e: e.line)) for key, items in found.items()}


def _symbol_exits(
    path: str,
    symbol: str,
    exits_by_symbol: Mapping[tuple[str, str], tuple[Exit, ...]],
    texts: Mapping[str, str],
) -> tuple[Exit, ...] | None:
    if path not in texts:
        return None
    return exits_by_symbol.get((path, symbol))


def _accounts(tie: CodeTie, symbol_exits: tuple[Exit, ...], texts: Mapping[str, str]) -> bool:
    """Whether the tie's quote lies over one of the exits' lines."""
    found = occurrences(tie.quote, texts.get(tie.path, ""))
    return any(first <= e.line <= last for e in symbol_exits for first, last in found)


def fill_exits_not_modelled(files: Iterable[SpecFile]) -> tuple[ExitNotModelled, ...]:
    """The exits each Fill among `files` states as not modelled, with a reason, by module: what
    the findings list of what the specifications leave out, per way in. Sorted."""
    found: list[ExitNotModelled] = []
    for file in files:
        name = PurePosixPath(file.path).name
        if not name.endswith(FILL) or name == FILL:
            continue
        module = name.removesuffix(FILL)
        tags = read_tags(file.text, file.path)
        found += [ExitNotModelled(module, *entry) for entry in exits_not_modelled(tags)]
    return tuple(sorted(found, key=lambda e: (e.module, e.path, e.symbol, e.quote)))
