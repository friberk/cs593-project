"""What a specification states is owed, not chosen (rulings R43, point 1): code holds, on a Fill's
tags and on the checker's reading of its modules, the properties every part's specification must
state or say why it states none. No IO, and no model call.

- **A requirement the part satisfies** (`context.satisfied_requirements`: the part's own and its
  system's) is stated by a property of the part's specification, or of one under it, tied to it by
  `@requirement` (to the requirement or one of its usages; the property must be an operator of
  its module), or by a reason in the part's own Fill that this part has none:
  `\\* @no-property <requirement> "<reason>"` (an empty reason states nothing). Else
  `spec-requirement-unstated`, at the part's Fill (its composition's, for a part with pieces that
  performs).
- **A shared variable** (`shared_variables`) owes a property that compares two of it, or of what
  is built from it, or a reason (`spec-shared-invariant-missing`), and a check that runs two of
  its writers at once, or a reason with the code that keeps them apart
  (`spec-shared-writers-missing`); see `shared_problems`.

What a property says of the generated model order or repeating another property is not
refused here: code cannot tell an order the agent means to assert from one it restates by
mistake (a part with no state of its own has nothing else to say), and a repeat is harmless to
what the checks find; refusing either would cost a correction round for no finding.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from mage_core.specs import SpecFile, SpecOperator, SpecReading
from mage_core.sysml import ModelFacts

from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec
from mage_modeling.specs.compose import parts_under
from mage_modeling.specs.context import RequirementContext, satisfied_requirements
from mage_modeling.specs.holds import instance_renaming, is_own
from mage_modeling.specs.names import short_name
from mage_modeling.specs.skeleton import BOOLEAN, channel_variable, port_elements
from mage_modeling.specs.tags import SpecTags, Tagged, TestOutcome, read_tags

_FILL = "Fill.tla"
_SYSTEM = "System.tla"
_AGENT_VARS = "agentVars"
_INST = "Inst"
_KEEPS_GENERATED = "AgentKeepsGenerated"
_TEMPORAL = 3  # SANY's level of a temporal formula
_OUTCOME = "Outcome_"


def requirement_problems(
    specs: Sequence[PartSpec], tags: Mapping[str, SpecTags], facts: ModelFacts
) -> list[Problem]:
    """`spec-requirement-unstated` for each requirement a part with a specification satisfies
    and no property of it, or of a specification under it, states, and no reason in its own Fill
    says why it has none. `tags` are each part's tags, by part definition (its modules' together,
    `checked.tags_by_part`). Sorted."""
    by_part: dict[str, list[PartSpec]] = {}
    for spec in specs:
        by_part.setdefault(spec.part, []).append(spec)
    problems: list[Problem] = []
    for part, own_specs in sorted(by_part.items()):
        stated = _stated(part, by_part, tags, facts)
        reasons = {r for r, why in tags.get(part, SpecTags()).no_property.items() if why.strip()}
        fill = _fill_of(own_specs)
        for requirement in satisfied_requirements(facts, part):
            names = {requirement.name, *requirement.usages}
            if names & (stated | reasons):
                continue
            problems.append(Problem("spec-requirement-unstated", fill, _message(part, requirement)))
    return sorted(problems, key=lambda p: (p.code, p.where, p.message))


def _stated(
    part: str,
    by_part: Mapping[str, Sequence[PartSpec]],
    tags: Mapping[str, SpecTags],
    facts: ModelFacts,
) -> set[str]:
    """The requirements the properties of `part`'s specification, and of those under it, tie to
    by `@requirement`, where the property is an operator of its module."""
    found: set[str] = set()
    for under in parts_under(part, facts):
        specs = by_part.get(under, ())
        operators = {
            op.name for spec in specs if spec.reading is not None for op in spec.reading.operators
        }
        unread = any(spec.reading is None for spec in specs)
        for prop, ties in tags.get(under, SpecTags()).requirement.items():
            if prop in operators or (unread and specs):
                found.update(tie.text for tie in ties)
    return found


def _fill_of(specs: Sequence[PartSpec]) -> str:
    """The Fill a part's problems lie in: its composition's, for a part with two modules."""
    spec = next((s for s in specs if not is_own(s)), specs[0])
    for file in spec.files:
        if file.path.endswith(_FILL):
            return file.path
    return f"{spec.module}{_FILL}"


def _message(part: str, requirement: RequirementContext) -> str:
    usage = requirement.usages[0] if requirement.usages else requirement.name
    return (
        f"{part} satisfies {requirement.name} (or its system does), and no property of its "
        f"specification states it: write the property that holds it, tied by "
        f"`\\* @requirement <Property> {usage}`, or say why this part has none: "
        f'`\\* @no-property {usage} "<reason>"`.'
    )


# shared state


@dataclass(frozen=True)
class SharedVariable:
    """A variable of a Fill more than one instance writes, as code tells it from the reading."""

    name: str
    writers: tuple[str, ...]  # the operators that prime it, sorted
    actions: tuple[str, ...]  # the actions whose instances write it (`<A>` of `<A>Inst`), sorted
    derived: tuple[str, ...]  # the variables whose new values read it, at any remove, sorted


def shared_variables(reading: SpecReading) -> tuple[SharedVariable, ...]:
    """The shared variables of a leaf's (or a part's own) module, from its merged reading: a
    variable of `agentVars` that an operator primes (an action: a temporal property that primes
    it, `[][x' >= x]_x`, writes nothing), that some operator sets equal to a value
    (`x = e`: its initial predicate), and that no operator sets equal to a function over an
    action's instances (`[p \\in <A>Inst |-> …]`). A variable no operator sets equal to a value
    (`x \\in S`, or no reading of it) cannot be told, and is not shared: nothing is owed of it
    (rulings R34). The actions are those whose name begins the name of an operator that writes it
    (`IssueInvoice_Store`), or, when none does, every action of the module. Empty with no
    `agentVars`."""
    operators = {op.name: op for op in reading.operators}
    agent = operators.get(_AGENT_VARS)
    if agent is None:
        return ()
    instances = {c for c in reading.constants if c.endswith(_INST) and c != _INST}
    actions = sorted(c.removesuffix(_INST) for c in instances)
    valued = {v for op in reading.operators for v, _ in op.equals}
    per_instance = {v for op in reading.operators for v, s in op.equals if s in instances}
    found: list[SharedVariable] = []
    for name in sorted(agent.reads):
        writers = sorted(
            op.name
            for op in reading.operators
            if name in op.writes and op.level != _TEMPORAL  # `[][x' >= x]_x` writes nothing
        )
        if not writers or name not in valued or name in per_instance:
            continue
        named = sorted(a for a in actions if any(w.startswith(f"{a}_") for w in writers))
        found.append(
            SharedVariable(name, tuple(writers), tuple(named or actions), _derived(name, reading))
        )
    return tuple(found)


def _derived(name: str, reading: SpecReading) -> tuple[str, ...]:
    flows = {(written, read) for op in reading.operators for written, read in op.flows}
    found: set[str] = set()
    todo = [name]
    while todo:
        current = todo.pop()
        for written, read in flows:
            if read == current and written not in found and written != name:
                found.add(written)
                todo.append(written)
    return tuple(sorted(found))


def shared_problems(specs: Sequence[PartSpec], tags: Mapping[str, SpecTags]) -> list[Problem]:
    """`spec-shared-invariant-missing` and `spec-shared-writers-missing` for each shared variable
    (`shared_variables`) of each leaf's module, and each part's own module, the checker read: a
    composition's state is its leaves'. `tags` are each part's tags, by part definition. Sorted.

    - **An invariant:** a property (an operator `@requirement` or `@unstated` names) that reads
      the variable or a variable built from it (`SharedVariable.derived`, also through the
      operators it calls) and either binds two names at once (`SpecOperator.binds`: it compares
      two of them) or is tied to the variable by `\\* @shared <variable> <property>`; or a reason
      there is none, `\\* @no-invariant <variable> "<reason>"`.
    - **Two writers:** a cfg that runs two instances of an action that writes it: the base bound
      `Bound_<A>Inst`, or a scenario with its `@assumption` (`Scenario_<s>_<A>Inst`), that lists
      two or more, or whose size cannot be told (not a set written out: nothing is owed); or a
      reason the code runs them one at a time, with the code that does it,
      `\\* @one-at-a-time <variable> <path> <symbol> "<quote>" "<reason>"` (the tie is held as a
      `@code` tie is)."""
    problems: list[Problem] = []
    for spec in specs:
        if spec.reading is None or is_composition(spec):
            continue
        own = tags.get(spec.part, SpecTags())
        fill = _fill_of((spec,))
        operators = {op.name: op for op in spec.reading.operators}
        properties = properties_of(spec.reading, own)
        for variable in shared_variables(spec.reading):
            where = _at(fill, own.model.get(variable.name, ()))
            if not _has_invariant(variable, properties, operators, own):
                problems.append(
                    Problem("spec-shared-invariant-missing", where, _invariant_message(variable))
                )
            if not _has_two_writers(variable, operators, own):
                problems.append(
                    Problem("spec-shared-writers-missing", where, _writers_message(variable))
                )
    return sorted(problems, key=lambda p: (p.code, p.where, p.message))


def is_composition(spec: PartSpec) -> bool:
    """Whether the specification composes pieces (it has `<N>System.tla`): its state is its
    leaves'."""
    return any(f.path.endswith(f"{spec.module}{_SYSTEM}") for f in spec.files)


def properties_of(reading: SpecReading, tags: SpecTags) -> set[str]:
    """The properties of a module: the operators `@requirement` or `@unstated` names, as its cfgs
    check them."""
    names = {op.name for op in reading.operators}
    return {
        name
        for name in {*tags.requirement, *tags.unstated}
        if name in names and name != _KEEPS_GENERATED
    }


def _at(fill: str, tagged: Sequence[Tagged]) -> str:
    return f"{fill}:{tagged[0].line}" if tagged else fill


def reads_of(name: str, operators: Mapping[str, SpecOperator]) -> set[str]:
    """What an operator reads, with what every operator it calls reads, at any remove."""
    found: set[str] = set()
    seen: set[str] = set()
    todo = [name]
    while todo:
        current = todo.pop()
        if current in seen or current not in operators:
            continue
        seen.add(current)
        found |= operators[current].reads
        todo.extend(operators[current].calls)
    return found


def _has_invariant(
    variable: SharedVariable,
    properties: set[str],
    operators: Mapping[str, SpecOperator],
    tags: SpecTags,
) -> bool:
    if tags.no_invariant.get(variable.name, "").strip():
        return True
    tied = {t.text for t in tags.shared.get(variable.name, ())}
    reached = {variable.name, *variable.derived}
    return any(
        reads_of(name, operators) & reached and (operators[name].binds >= 2 or name in tied)
        for name in properties
    )


def _has_two_writers(
    variable: SharedVariable, operators: Mapping[str, SpecOperator], tags: SpecTags
) -> bool:
    kept = tags.one_at_a_time.get(variable.name)
    if kept is not None and kept[1].strip():
        return True
    if any(f"Bound_{action}{_INST}" not in operators for action in variable.actions):
        return True  # no bound to tell by: `spec-bound-missing` says so
    return bool(two_writer_checks(variable, operators, tags))


def two_writer_checks(
    variable: SharedVariable, operators: Mapping[str, SpecOperator], tags: SpecTags
) -> tuple[str, ...]:
    """The checks that run two instances of an action that writes `variable` at once: `base`
    when its bound does, and each scenario with its `@assumption` that does; a bound whose size
    cannot be told (not a set written out) counts."""
    found: list[str] = []
    for check in ("base", *sorted(tags.assumptions)):
        for action in variable.actions:
            name = (
                f"Bound_{action}{_INST}" if check == "base" else f"Scenario_{check}_{action}{_INST}"
            )
            op = operators.get(name)
            if op is not None and (op.elements is None or op.elements >= 2):
                found.append(check)
                break
    return tuple(found)


def _invariant_message(variable: SharedVariable) -> str:
    built = (
        f" (or what is built from it: {', '.join(variable.derived)})" if variable.derived else ""
    )
    return (
        f"{variable.name} is written by {', '.join(variable.writers)} and is one value for every "
        f"instance of {', '.join(variable.actions)}: what must stay distinct or consistent when "
        f"two of these run at once? State it as a property that reads {variable.name}{built} "
        "across instances, tied by `@requirement` or `@unstated` as every property is, and "
        f"by `\\* @shared {variable.name} <Property>` unless it compares two at once itself "
        f"(`\\A a, b \\in …`); or say why there is none: "
        f'`\\* @no-invariant {variable.name} "<reason>"`.'
    )


def _writers_message(variable: SharedVariable) -> str:
    action = variable.actions[0] if variable.actions else "<A>"
    return (
        f"{variable.name} is written by {', '.join(variable.writers)}, and no check runs two "
        f"instances of {', '.join(variable.actions)} at once: add a scenario that does, "
        f'`\\* @assumption <name> "<why the code can run two at once>"` with '
        f'`Scenario_<name>_{action}Inst == {{"{_first(action)}1", "{_first(action)}2"}}`; or say '
        "why the code cannot run two at once, tied to the lock or the single caller that keeps "
        f"them apart: `\\* @one-at-a-time {variable.name} <path> <symbol> "
        '"<quote>" "<reason>"`.'
    )


def _first(action: str) -> str:
    return action[:1].lower() + action[1:]


def step_flags(reading: SpecReading, agent: frozenset[str]) -> set[str]:
    """The agent's variables that record no more than that a generated step was taken: each has
    a value for each instance of an action (`[p \\in <A>Inst |-> …]`), is written only in a
    generated step's effect (`<A>_<step>_Effect`), and its new value reads no variable but itself
    (`asked' = [asked EXCEPT ![p] = TRUE]`). A shared counter a step adds one to is no flag."""
    instances = {c for c in reading.constants if c.endswith("Inst")}
    per_instance = {v for op in reading.operators for v, s in op.equals if s in instances}
    found: set[str] = set()
    for name in agent & per_instance:
        writers = [op for op in reading.operators if name in op.writes]
        if writers and all(
            op.name.endswith("_Effect")
            and all(read == name for written, read in op.flows if written == name)
            for op in writers
        ):
            found.add(name)
    return found


# a test's outcome


_NO_VALUE = ("step_", "cur_", "env_")  # what instance serves which request, and at which step


def outcome_problems(
    specs: Sequence[PartSpec], tags: Mapping[str, SpecTags], facts: ModelFacts
) -> list[Problem]:
    """`spec-test-outcome-unasserted` for each `@test` outcome whose formula (`Outcome_<o>`, with
    the operators it calls) reads no value of the part's state (`value_variables`): it says only
    that a generated step was reached, and claims nothing of what the test asserts; unless the
    Fill says why the specification cannot express it, `\\* @not-expressible <o> "<reason>"` (an
    empty reason says nothing). Sorted. `tags` are each part's tags, by part definition."""
    problems: list[Problem] = []
    for spec in specs:
        if spec.reading is None:
            continue
        own = tags.get(spec.part, SpecTags())
        operators = {op.name: op for op in spec.reading.operators}
        values = value_variables(spec, spec.reading, facts)
        fill = _fill_of((spec,))
        for outcome in own.tests:
            name = f"{_OUTCOME}{outcome.outcome}"
            if name not in operators or own.not_expressible.get(outcome.outcome, "").strip():
                continue
            read = reads_of(name, operators)
            if read & values:
                continue
            problems.append(
                Problem(
                    "spec-test-outcome-unasserted",
                    f"{fill}:{outcome.line}",
                    _outcome_message(name, outcome, read),
                )
            )
    return sorted(problems, key=lambda p: (p.code, p.where, p.message))


def value_variables(spec: PartSpec, reading: SpecReading, facts: ModelFacts) -> set[str]:
    """The variables of a module that carry a value a test can assert: the agent's own
    (`agentVars`), but a flag that records no more than that a generated step was taken
    (`step_flags`); an action's Boolean attribute (`attr_`, which the agent sets); an accepted
    Boolean (`got_`); and a channel of a Boolean element of the part's ports, whose messages carry
    their value. What instance serves which request at which step (`step_`, `cur_`), what the
    environment sent (`env_`) and a channel of an item (its message is only its request) carry
    none. In a composition, whose variables are its leaves' renamed, the type of a channel cannot
    be read, so a channel counts; a program counter, a request or an environment count does not."""
    variables = set(reading.variables)
    if is_composition(spec):
        renamed, _ = instance_renaming(spec)
        found: set[str] = set()
        for variable in variables:
            leaf = [name for _, name in renamed.get(variable, [])] or [variable]
            if not any(name.startswith(_NO_VALUE) for name in leaf):
                found.add(variable)
        return found
    operators = {op.name: op for op in reading.operators}
    agent: frozenset[str] = (
        operators[_AGENT_VARS].reads if _AGENT_VARS in operators else frozenset[str]()
    )
    generated = {v for v in variables if v.startswith(("attr_", "got_"))}
    return (
        (set(agent) - step_flags(reading, agent))
        | generated
        | (boolean_channels(spec.part, facts) & variables)
    )


def boolean_channels(part: str, facts: ModelFacts) -> set[str]:
    """The channels of the Boolean elements of `part`'s ports (`ch_<port>_<element>`)."""
    found: set[str] = set()
    for typing in facts.ports:
        if typing.port.rsplit("::", 1)[0] != part:
            continue
        for feature, direction in port_elements(facts, typing.definition, typing.conjugated):
            if feature.type == BOOLEAN:
                found.add(channel_variable(short_name(typing.port), feature, direction))
    return found


def _outcome_message(name: str, outcome: TestOutcome, read: set[str]) -> str:
    what = ", ".join(sorted(read)) or "no variable"
    return (
        f"{name} is the outcome of {outcome.path} {outcome.symbol}, whose assertion is "
        f"`{outcome.quote}`, but it reads only {what}, which says that a generated step was "
        "reached and claims nothing of what the test asserts: which value of your state does "
        "this assertion check, and where does your specification set it? Read that value in "
        f"{name}; or, where what the test asserts is not the part's to decide (a database's, a "
        "framework's), say why the specification cannot express it: "
        f'`\\* @not-expressible {outcome.outcome} "<reason>"`.'
    )


def inexpressible_tests(files: Iterable[SpecFile]) -> tuple[str, ...]:
    """The tests a Fill says the specification cannot express (`@not-expressible` with a reason),
    as `<test path> <test symbol>: <reason> (<Fill path>)`, sorted: a finding, never a test the
    specification covers."""
    found: set[str] = set()
    for file in files:
        if not file.path.endswith(_FILL):
            continue
        tags = read_tags(file.text, file.path)
        for outcome in tags.tests:
            reason = tags.not_expressible.get(outcome.outcome, "").strip()
            if reason:
                found.add(f"{outcome.path} {outcome.symbol}: {reason} ({file.path})")
    return tuple(sorted(found))
