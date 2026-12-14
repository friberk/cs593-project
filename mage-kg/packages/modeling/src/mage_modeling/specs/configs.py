"""The configurations a TLA+ specification is checked under, written by code (no agent). No IO.

A part's module `<N>` gets one cfg for each check:

- `<N>.cfg`, the base scenario: `SPECIFICATION Spec`, every constant replaced by its
  `Bound_<C>`, every property the tags name (an `INVARIANT` when it is a state predicate, a
  `PROPERTY` when the checker reads it at a higher level, as a leaf's temporal property stated
  again in a composition, or, with no level read, when it reaches a primed variable), and
  `AgentKeepsGenerated`;
- `<N>_<scenario>.cfg` for each `@assumption`: the same, with `C <- Scenario_<scenario>_C` where
  the Fill defines that operator. A scenario that sets the instances of at least one action
  (`Scenario_<s>_<A>Inst`) runs no instance of the others (`<B>Inst = {}`): it runs only what it
  raises (ADR 0059). Because it is written by this function from the same properties, no
  property is ever enabled in the base and left out of a scenario;
- `<N>_test_<outcome>.cfg` and `<N>_premise_<property>.cfg`: the base constants with the one
  invariant `NotOutcome_<outcome>` or `NotPremise_<property>`, which the check must violate (a
  violated invariant is the proof that the outcome or the premise is reachable). They carry no
  properties: the run is a reachability question and stops at the first violation.

`negations` is the text of the operators those two invariants name; whoever writes `<N>.tla`
appends it. The same inputs give the same text.
"""

from collections.abc import Mapping, Sequence
from typing import Literal, Protocol

from mage_core.specs import SpecConfig, SpecOperator, SpecReading

from mage_modeling.problems import Problem

BASE = "base"  # the label of the base scenario's runs
KEEPS_GENERATED = "AgentKeepsGenerated"


class _Outcome(Protocol):
    @property
    def outcome(self) -> str: ...


class _Tagged(Protocol):
    @property
    def text(self) -> str: ...


class ConfigTags(Protocol):
    """The fields of `SpecTags` (g4.8) the cfgs read."""

    @property
    def requirement(self) -> Mapping[str, object]: ...
    @property
    def unstated(self) -> Mapping[str, object]: ...
    @property
    def assumptions(self) -> Mapping[str, str]: ...
    @property
    def tests(self) -> Sequence[_Outcome]: ...
    @property
    def premise(self) -> Mapping[str, Sequence[_Tagged]]: ...
    @property
    def not_expressible(self) -> Mapping[str, str]: ...


def configs(module: str, reading: SpecReading, tags: ConfigTags) -> tuple[SpecConfig, ...]:
    """Every cfg `module` is checked under, the base first, then its scenarios, test outcomes and
    premises, each in name order."""
    defined = {o.name: o for o in reading.operators}
    held = _held(reading, tags)
    made = [SpecConfig(module, _cfg(_constants(reading, defined, None), held))]
    for scenario in sorted(tags.assumptions):
        constants = _constants(reading, defined, f"Scenario_{scenario}_", only_raised=True)
        made.append(SpecConfig(f"{module}_{scenario}", _cfg(constants, held)))
    base = _constants(reading, defined, None)
    for outcome in _checked_outcomes(tags):
        # an outcome sets its own bound, as a scenario does (mtk-dq6.55)
        own = _constants(reading, defined, f"TestBound_{outcome}_")
        made.append(SpecConfig(f"{module}_test_{outcome}", _reach(own, f"NotOutcome_{outcome}")))
    for prop in sorted(tags.premise):
        made.append(SpecConfig(f"{module}_premise_{prop}", _reach(base, f"NotPremise_{prop}")))
    return tuple(made)


def bound_problems(module: str, reading: SpecReading) -> tuple[Problem, ...]:
    """`spec-bound-missing` for each constant the Fill gives no `Bound_<C>`."""
    defined = {o.name for o in reading.operators}
    return tuple(
        Problem(
            "spec-bound-missing",
            f"{module}:{c}",
            f"{c} is a constant of {module} and the module defines no Bound_{c}, which every "
            "cfg replaces it with",
        )
        for c in reading.constants
        if f"Bound_{c}" not in defined
    )


def negations(tags: ConfigTags) -> str:
    """The definitions of the invariants the test and premise cfgs name, one per line. A premise
    is the text of its tag, so its negation takes it whole, in parentheses. Each reads `vars`, so
    that it is a state predicate however the agent wrote what it negates: TLC refuses an
    invariant that is a constant (`Outcome_o == TRUE` made `~TRUE`, an error), where a state
    predicate gives a verdict (`mtk-dq6.49`)."""
    lines = [f"NotOutcome_{o} == {_STATE} ~Outcome_{o}" for o in _checked_outcomes(tags)]
    for prop in sorted(tags.premise):
        lines.append(f"NotPremise_{prop} == {_STATE} ~({tags.premise[prop][0].text})")
    return "".join(f"{line}\n" for line in lines)


_STATE = "vars = vars /\\"


def _checked_outcomes(tags: ConfigTags) -> list[str]:
    """The test outcomes a cfg checks: every one but those the Fill states the specification
    cannot express (`@not-expressible` with a reason), which are no claim of it."""
    stated = {o for o, reason in tags.not_expressible.items() if reason.strip()}
    return sorted({t.outcome for t in tags.tests} - stated)


def config_kind(
    module: str, name: str
) -> tuple[Literal["base", "test", "premise", "scenario"], str]:
    """What a cfg's name stands for: its kind and its label (`BASE` for `<N>`, the outcome of
    `<N>_test_<o>`, the property of `<N>_premise_<p>`, else the scenario of `<N>_<scenario>`)."""
    suffix = name.removeprefix(module).removeprefix("_")
    if name == module:
        return "base", BASE
    if suffix.startswith("test_"):
        return "test", suffix.removeprefix("test_")
    if suffix.startswith("premise_"):
        return "premise", suffix.removeprefix("premise_")
    return "scenario", suffix


def _constants(
    reading: SpecReading,
    defined: Mapping[str, SpecOperator],
    prefix: str | None,
    *,
    only_raised: bool = False,
) -> list[str]:
    """Each constant's line of a cfg: `Bound_<C>`, or `<prefix><C>` where the module defines it
    (`Scenario_<s>_` for a scenario's cfg, `TestBound_<o>_` for an outcome's). With `only_raised`
    (a scenario's cfg), once the prefix sets the instances of one action (`<A>Inst`, or a leaf's
    `<Leaf>_<A>Inst` in a composition), every other action's instances are none (`{}`): the
    scenario runs only the actions it raises (Q1, ADR 0059)."""
    return [
        f"    {c} = {{}}" if bound is None else f"    {c} <- {bound}"
        for c, bound in _bindings(reading, defined, prefix, only_raised=only_raised)
    ]


def _bindings(
    reading: SpecReading,
    defined: Mapping[str, SpecOperator],
    prefix: str | None,
    *,
    only_raised: bool = False,
) -> list[tuple[str, str | None]]:
    """Each constant a cfg sets, with the operator it is set to (None: the empty set), as
    `_constants` writes them."""
    raised = only_raised and any(
        is_instances(c) and f"{prefix}{c}" in defined for c in reading.constants
    )
    found: list[tuple[str, str | None]] = []
    for c in reading.constants:
        if f"Bound_{c}" not in defined:
            continue  # `bound_problems` says so; the cfg names only what exists
        own = f"{prefix}{c}"
        if prefix is not None and own in defined:
            found.append((c, own))
        elif raised and is_instances(c):
            found.append((c, None))
        else:
            found.append((c, f"Bound_{c}"))
    return found


def ran(module: str, reading: SpecReading, config: str) -> str:
    """What the cfg `config` of `module` runs, in words: each action with its number of
    instances (none for one it sets to no instance), then the number of requests, each counted
    where its operator is a set written out, else named by its operator (ADR 0059)."""
    defined = {o.name: o for o in reading.operators}
    kind, label = config_kind(module, config)
    prefix = {"scenario": f"Scenario_{label}_", "test": f"TestBound_{label}_"}.get(kind)
    bound = _bindings(reading, defined, prefix, only_raised=kind == "scenario")
    actions = [
        f"{c.removesuffix('Inst')} with {_count(op, defined, 'instance')}"
        for c, op in bound
        if is_instances(c)
    ]
    requests = [_count(op, defined, "request") for c, op in bound if c.endswith("Req")]
    said = [*actions, *requests]
    if not said:
        return ""
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + ", and " + said[-1]


def at_none(module: str, reading: SpecReading, config: str) -> frozenset[str]:
    """The constants of instances the cfg `config` of `module` sets to none (`<B>Inst = {}`):
    those of the actions a scenario that raises another action does not raise (ADR 0059)."""
    kind, label = config_kind(module, config)
    if kind != "scenario":
        return frozenset()
    defined = {o.name: o for o in reading.operators}
    bound = _bindings(reading, defined, f"Scenario_{label}_", only_raised=True)
    return frozenset(c for c, op in bound if op is None)


def _count(operator: str | None, defined: Mapping[str, SpecOperator], noun: str) -> str:
    if operator is None:
        return "none"
    elements = defined[operator].elements
    if elements is None:
        return operator
    return f"{elements} {noun}{'' if elements == 1 else 's'}"


def is_instances(constant: str) -> bool:
    """Whether a constant is the set of an action's instances (`<A>Inst`, `<Leaf>_<A>Inst`)."""
    return constant.endswith("Inst")


def _held(reading: SpecReading, tags: ConfigTags) -> tuple[list[str], list[str]]:
    """The invariants and the properties every scenario holds."""
    defined = {o.name: o for o in reading.operators}
    names = sorted(
        n for n in {*tags.requirement, *tags.unstated} if n in defined and n != KEEPS_GENERATED
    )
    invariants = [n for n in names if not _temporal(n, defined)]
    properties = [KEEPS_GENERATED, *(n for n in names if _temporal(n, defined))]
    return sorted(invariants), sorted(properties, key=lambda n: (n != KEEPS_GENERATED, n))


def _temporal(name: str, defined: Mapping[str, SpecOperator]) -> bool:
    """Whether the operator is more than a state predicate: by the level the checker read
    (above 1: an action or a temporal formula), which follows an instance's operator and a
    liveness formula; for a reading with no level, whether it or one it calls primes a variable."""
    level = defined[name].level
    return level > 1 if level is not None else _writes(name, defined)


def _writes(name: str, defined: Mapping[str, SpecOperator]) -> bool:
    """Whether the operator, or one it calls, primes a variable."""
    seen: set[str] = set()
    todo = [name]
    while todo:
        current = todo.pop()
        if current in seen or current not in defined:
            continue
        seen.add(current)
        if defined[current].writes:
            return True
        todo.extend(defined[current].calls)
    return False


def _cfg(constants: list[str], held: tuple[list[str], list[str]]) -> str:
    invariants, properties = held
    return _text(
        constants, [f"INVARIANT {n}" for n in invariants] + [f"PROPERTY {n}" for n in properties]
    )


def _reach(constants: list[str], invariant: str) -> str:
    return _text(constants, [f"INVARIANT {invariant}"])


def _text(constants: list[str], checks: list[str]) -> str:
    lines = ["SPECIFICATION Spec"]
    if constants:
        lines += ["CONSTANTS", *constants]
    lines += [*checks, "CHECK_DEADLOCK FALSE"]
    return "".join(f"{line}\n" for line in lines)
