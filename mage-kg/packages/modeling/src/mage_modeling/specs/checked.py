"""What the exact checks make of the parts' TLA+ specifications: which parts have one and which
files are each part's, its tags and the checker's reading of its whole chain of modules as one
value each, and every rule of group 4 over them together (`spec_problems`). No IO: the runner
reads, generates and checks, and hands the results over as `SpecInputs`.

A part has a specification where its agent's file, `<dir>/<N>Fill.tla`, lies (`<dir>` the folder
of the part's `.sysml`, `<N>` its package's name, unique in a model). Every other file of it is
code's, so a problem the rules place in one of them is the agent's to fix in its `Fill`: it is
routed there, with the place it was found at kept in its message."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Literal

from mage_core.specs import SpecFile, SpecOperator, SpecReading
from mage_core.sysml import ModelFacts

from mage_modeling.cases import parts_of_their_own, system_of
from mage_modeling.problems import Problem, places
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.compose import leaves_under
from mage_modeling.specs.compose import left_out as compose_left_out
from mage_modeling.specs.configs import bound_problems, config_kind
from mage_modeling.specs.decisions import unset_problems
from mage_modeling.specs.generate import not_specified as generator_not_specified
from mage_modeling.specs.generate import own_unwritten, own_written, specified_here, unwritten
from mage_modeling.specs.holds import element_problems, graph_problems
from mage_modeling.specs.layout import fill_path
from mage_modeling.specs.names import OWN, own_module
from mage_modeling.specs.obligations import (
    outcome_problems,
    requirement_problems,
    shared_problems,
)
from mage_modeling.specs.opened import stated_open
from mage_modeling.specs.owed_exits import exit_problems
from mage_modeling.specs.tags import CodeTie, SpecTags, Tagged, TestOutcome, read_tags
from mage_modeling.specs.verdicts import COMPOSITION_DEADLINE_S, Verdict, run_problems, verdicts

_SPECIFICATION = "specification"  # the duty of the specification pass

SPEC_DEADLINE_S = 120.0
"""How long one check of a leaf part may run: past it the base run is `spec-check-incomplete`,
which its agent answers by lowering its bounds."""

FILL = "Fill.tla"
_SYSTEM = "System.tla"


def spec_parts(
    files: Iterable[SpecFile], facts: ModelFacts | None = None
) -> tuple[tuple[str, str, str], ...]:
    """Each part with a specification, as `(part definition, module, its Fill's path)`, by path:
    a part has one where `<N>Fill.tla` lies. The definition is the model's part definition whose
    short name is `N` (a piece modelled in place is `Payments::Checkout`, a module's name being
    unique), or, for `<N>Own`, the part with pieces whose own actions it holds (rulings R40), else
    `<N>::<N>`."""
    named = {
        e.qualified_name.rsplit("::", 1)[-1]: e.qualified_name
        for e in sorted(
            facts.elements if facts else (), key=lambda e: e.qualified_name, reverse=True
        )
        if e.kind == "part def"
    }
    found: list[tuple[str, str, str]] = []
    for path in sorted(f.path for f in files):
        name = PurePosixPath(path).name
        if name.endswith(FILL) and name != FILL:
            module = name.removesuffix(FILL)
            part = named.get(module)
            if part is None and module.endswith(OWN) and module != OWN:
                part = named.get(module.removesuffix(OWN))  # a part's own module (rulings R40)
            found.append((part or f"{module}::{module}", module, path))
    return tuple(found)


def is_composition(spec: PartSpec) -> bool:
    """Whether the part's specification composes its pieces': it has `<N>System.tla`."""
    composed = f"{spec.module}{_SYSTEM}"
    return any(PurePosixPath(f.path).name == composed for f in spec.files)


type CheckProfile = Literal["full", "fast"]


@dataclass(frozen=True)
class CheckDeadlines:
    """A profile of the checks' deadlines, in seconds: a leaf's cfg, a composition's, and a test
    outcome's or a premise's (None: its part's). What a deadline missed means does not change with
    the profile: a leaf's check not finished is `spec-check-incomplete`, a composition's is
    `unchecked` in its verdict, which states the deadline it had (`Verdict.deadline`)."""

    name: CheckProfile
    leaf: float
    composition: float
    outcome: float | None


FULL = CheckDeadlines("full", SPEC_DEADLINE_S, COMPOSITION_DEADLINE_S, None)
"""The deadlines the checks were measured to need (g4.26): every cfg its part's."""

FAST = CheckDeadlines("fast", 20.0, 60.0, 10.0)
"""Short deadlines, for a run that trades checks finished for time (rulings R41): a cfg past one
is reported as `full`'s are, with the deadline it had."""

PROFILES: Mapping[CheckProfile, CheckDeadlines] = {"full": FULL, "fast": FAST}


def deadline_s(
    spec: PartSpec, config: str | None = None, deadlines: CheckDeadlines = FULL
) -> float:
    """What the check of the part under `config` (by default its base) is given in the profile
    `deadlines`: a test outcome's or a premise's cfg its profile's `outcome` where it has one,
    else a composition's deadline or a leaf's."""
    if config is not None and deadlines.outcome is not None:
        kind, _ = config_kind(spec.module, config)
        if kind in ("test", "premise"):
            return deadlines.outcome
    return deadlines.composition if is_composition(spec) else deadlines.leaf


def merged_reading(module: str, readings: Mapping[str, SpecReading]) -> SpecReading:
    """The reading of `module` with those of every module it extends, and on, that `readings`
    holds (a standard module, `Naturals`, is not there): its constants, variables and operators
    are the chain's, `module`'s own first, each once. Its `extends` is `module`'s own."""
    order: list[SpecReading] = []
    seen: set[str] = set()
    todo = [module]
    while todo:
        current = todo.pop(0)
        if current in seen or current not in readings:
            continue
        seen.add(current)
        order.append(readings[current])
        todo.extend(readings[current].extends)
    top = readings[module]
    operators: dict[str, SpecOperator] = {}
    for reading in order:
        for op in reading.operators:
            operators.setdefault(op.name, op)
    return SpecReading(
        module,
        top.extends,
        tuple(dict.fromkeys(c for r in order for c in r.constants)),
        tuple(dict.fromkeys(v for r in order for v in r.variables)),
        tuple(operators.values()),
    )


def part_tags(spec: PartSpec) -> SpecTags:
    """The tags of all of the part's `.tla` files as one: code writes the ties of its own elements
    into the generated modules, and the agent the rest into its Fill. Each tag keeps the line of
    its own file."""
    return _merged(read_tags(f.text, f.path) for f in spec.files if f.path.endswith(".tla"))


def tags_by_part(specs: Iterable[PartSpec]) -> dict[str, SpecTags]:
    """The tags of each part's specification, by part: `part_tags` of its modules together, since
    a part with pieces that performs has two (rulings R40), its own module's Fill with its
    actions' ties and its composition's with the properties and test outcomes across its pieces."""
    grouped: dict[str, list[SpecTags]] = {}
    for spec in specs:
        grouped.setdefault(spec.part, []).append(part_tags(spec))
    return {part: _merged(tags) for part, tags in grouped.items()}


def spec_problems(
    specs: SpecInputs,
    facts: ModelFacts,
    tests: frozenset[str],
    held: frozenset[str] = frozenset(),
) -> list[Problem]:
    """Every problem of the parts' specifications: the ties of every element
    (`holds.element_problems`), the graph's own rules (`holds.graph_problems`, with the reach
    counted against the parts that have a specification), what the runs say
    (`verdicts.run_problems`), the bounds (`configs.bound_problems`) and, of a leaf's module or a
    part's own, the attributes its decisions read (`decisions.unset_problems`) and, from the
    specification pass on, the exits of the code its actions' ties cite
    (`owed_exits.exit_problems`). A problem placed
    in one of a part's generated files, or at no file, is routed to the part's Fill.

    A part whose Fill says `@nothing` with a reason has nothing to specify, and none of this is
    held of it (`says_nothing`); one with an empty reason is `spec-nothing-unreasoned`, and is
    held to every rule.

    From the duty `specification` on (`held`; none held is the caller not saying, rulings R34),
    what a specification states is owed (`obligations`, rulings R43)."""
    checked = tuple(spec for spec in specs.parts if not says_nothing(spec))
    specs = replace(specs, parts=checked)
    tags = tags_by_part(checked)
    found = graph_problems(specs, tags, facts, tests, specs.test_reach)
    if _SPECIFICATION in held:
        found.extend(requirement_problems(checked, tags, facts))
        found.extend(shared_problems(checked, tags))
        found.extend(outcome_problems(checked, tags, facts))
    found.extend(problem for spec in checked for problem in _unreasoned(spec))
    for spec in checked:
        own = part_tags(spec)
        tied = element_problems(spec, own, facts, specs.graph, specs.texts, specs.generated)
        judged = run_problems(
            spec, _models(own), deadline_s=deadline_s(spec), composition=is_composition(spec)
        )
        bounds = bound_problems(spec.module, spec.reading) if spec.reading is not None else ()
        found.extend(tied)
        if not is_composition(spec):
            found.extend(unset_problems(spec, facts))
            if _SPECIFICATION in held:  # every exit of a way in is owed (`mtk-dq6.45`)
                found.extend(exit_problems(spec, facts, specs.graph, specs.texts))
        found.extend(_at_fill(spec, (*judged, *bounds, *_not_yet_checked(spec))))
    # what a Fill states open is a finding, not a problem (`opened`, mtk-dq6.49)
    found = stated_open(found, (f for spec in checked for f in spec.files))
    return sorted(found, key=lambda p: (p.code, p.where, p.message))


def fills_owed(
    facts: ModelFacts,
    specs: SpecInputs | None,
    model_files: frozenset[str],
    held: frozenset[str],
    part: str | None = None,
) -> list[Problem]:
    """`spec-fill-missing` at the agent's file of each definition a specification turn holds
    (`generate.specified_here` of the system's and of each part with a file of its own) whose
    files code writes (`generate.not_specified` names it not; a composition, once a leaf under it
    performs an action), while no Fill lies there: the
    agent writes it, or says in it why the part has none (`@nothing`). It is what holds the agent
    of the specification pass to every part it specifies, so it runs once the duty
    `specification` holds, and not when no duty is held, nor when no specifications are given
    (`None`: the caller did not say, rulings R34); given and empty, no part has a Fill. The
    runner gives them from the specification pass on. With `part` (the turn of a part below the
    root, whose specifications are its own part's only), only the Fills that part's turn writes
    are owed: every other part's are owed at its own turn and in the final checks. The verdicts
    pass then states, for every part, its specification or why it has none (`spec-missing` holds
    that, rulings R31)."""
    if _SPECIFICATION not in held or specs is None:
        return []
    system = system_of(model_files)
    present = {f.path for spec in specs.parts for f in spec.files}
    documents = {e.qualified_name: e.document for e in facts.elements if e.kind == "part def"}
    root = f"{system}::{system}"
    turns = (
        (part,)
        if part is not None
        else (*parts_of_their_own(facts), *((root,) if root in documents else ()))
    )
    performers = {perform.performer for perform in facts.performs}
    found: list[Problem] = []
    for turn in turns:
        unwritten = {
            reason.where for reason in generator_not_specified(turn, facts, fills=_fills(specs))
        }
        for here in specified_here(turn, facts):
            if here in unwritten:
                continue
            owns = own_written(here, facts)
            paths = [fill_path(documents[here], here.rsplit("::", 1)[-1])]
            if not performers & set(leaves_under(here, facts)) and not owns:
                paths = []  # a composition of no leaf to specify: code never composes it
            if here in owns:  # its own actions' module, beside its composition (rulings R40)
                paths.append(fill_path(documents[here], own_module(here)))
            found.extend(
                Problem(
                    "spec-fill-missing",
                    path,
                    f"{here} has no specification: write it in {path}, from the stub MAGE "
                    f'writes there, or say there why it has none: \\* @nothing "<reason>".',
                )
                for path in paths
                if path not in present
            )
    return found


def fills_not_generated(
    facts: ModelFacts, specs: SpecInputs | None, held: frozenset[str]
) -> list[Problem]:
    """`spec-fill-not-generated` at each Fill for which code generates no module: the Fill of a
    definition code does not write (`generate.unwritten`: the generator does not follow it, it
    has nothing to specify, or it is no part definition), or one away from where code writes its
    definition's module. Such a Fill is checked for nothing else (`checked_parts`): the part is
    not specified, which the findings state, and the file is to be deleted by the agent of the
    turn whose folder holds it (its pattern covers every Fill there). From the specification
    pass on, as `fills_owed`."""
    if _SPECIFICATION not in held or specs is None:
        return []
    documents = {e.qualified_name: e.document for e in facts.elements if e.kind == "part def"}
    fills = _fills(specs)
    found: list[Problem] = []
    for spec in specs.parts:
        fill = _fill_of(spec)
        if fill is None:
            continue
        own = spec.module == own_module(spec.part) != spec.part.rsplit("::", 1)[-1]
        found_unwritten = (
            own_unwritten(spec.part, facts) if own else unwritten(spec.part, facts, fills=fills)
        )
        reasons = [r.reason for r in found_unwritten]
        if not reasons:
            home = fill_path(documents[spec.part], spec.module)
            if home == fill.path:
                continue
            reasons = [f"its module is written beside {home}, not here"]
        found.append(
            Problem(
                "spec-fill-not-generated",
                fill.path,
                f"MAGE generates no module for {spec.part}, so it is not specified: "
                f"{' '.join(_sentence(r) for r in reasons)} Delete this file: a Fill is written "
                f"only for a module MAGE generates, and MAGE records {spec.part} as not "
                "specified, with this reason, as a finding.",
            )
        )
    return found


def checked_parts(specs: SpecInputs, unwanted: Iterable[Problem]) -> SpecInputs:
    """`specs` without the parts whose Fill `unwanted` names (`fills_not_generated`): nothing
    more is held of them."""
    places = {problem.where for problem in unwanted}
    return replace(
        specs,
        parts=tuple(s for s in specs.parts if (f := _fill_of(s)) is None or f.path not in places),
    )


def _sentence(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


def says_nothing(spec: PartSpec) -> bool:
    """Whether the part's Fill says, with a reason, that the part has nothing worth a
    specification: `\\* @nothing "<reason>"`, as the specification stage tells its agent."""
    fill = _fill_of(spec)
    if fill is None:
        return False
    reason = read_tags(fill.text, fill.path).nothing
    return reason is not None and bool(reason.strip())


def _fill_of(spec: PartSpec) -> SpecFile | None:
    wanted = f"{spec.module}{FILL}"
    return next((f for f in spec.files if PurePosixPath(f.path).name == wanted), None)


def _unreasoned(spec: PartSpec) -> list[Problem]:
    fill = _fill_of(spec)
    if fill is None or read_tags(fill.text, fill.path).nothing is None:
        return []
    line = next(
        (n for n, text in enumerate(fill.text.splitlines(), start=1) if "@nothing" in text), None
    )
    return [
        Problem(
            "spec-nothing-unreasoned",
            fill.path if line is None else f"{fill.path}:{line}",
            "@nothing gives no reason: say why the part has nothing worth a specification "
            '(\\* @nothing "<reason>"), or write its specification.',
        )
    ]


def unspecified(facts: ModelFacts, specs: SpecInputs | None = None) -> tuple[tuple[str, str], ...]:
    """The parts of the model that are not specified, as `(element, reason)`: what the generator
    gives for each part definition (`generate.not_specified`, with the agents' Fills among
    `specs`, when given), sorted, each once. A pure function of the model and the Fills, so the
    findings and the computed `verdicts` pass call it where they need it and nothing stores it.
    The one place that reads the generator's result for this."""
    fills = _fills(specs)
    found = {
        (reason.where, reason.reason)
        for element in facts.elements
        if element.kind == "part def"
        for reason in generator_not_specified(element.qualified_name, facts, fills=fills)
    }
    return tuple(sorted(found | set(left_out_parts(facts))))


def left_out_parts(facts: ModelFacts) -> tuple[tuple[str, str], ...]:
    """Each composition of the model with an action it leaves out, as `(composition, reason)`
    (`compose.left_out`, rulings R40): the composition is specified from its leaves, and the
    action is not. Sorted; a part of `unspecified` too."""
    return tuple(
        sorted(
            (found.where, found.reason)
            for element in facts.elements
            if element.kind == "part def"
            for found in compose_left_out(element.qualified_name, facts)
        )
    )


def _fills(specs: SpecInputs | None) -> dict[str, str] | None:
    """The agents' Fill files among the specifications, by path; None when none are given."""
    if specs is None:
        return None
    return {
        f.path: f.text
        for spec in specs.parts
        for f in spec.files
        if PurePosixPath(f.path).name.endswith(FILL)
    }


def spec_verdicts(spec: PartSpec) -> tuple[Verdict, ...]:
    """What the part's runs say of each property its tags state (a `@requirement` or an
    `@unstated` of an operator the module defines), with each scenario's assumption. None for a
    part the checker could not read."""
    if spec.reading is None:
        return ()
    tags = part_tags(spec)
    defined = {op.name for op in spec.reading.operators}
    properties = sorted(n for n in {*tags.requirement, *tags.unstated} if n in defined)
    return verdicts(spec, properties, tags.assumptions)


def _models(tags: SpecTags) -> dict[str, str]:
    """Each element's first `@model`: what a run's problem names it by."""
    return {element: ties[0].text for element, ties in tags.model.items() if ties}


def _not_yet_checked(spec: PartSpec) -> tuple[Problem, ...]:
    """`spec-not-yet-checked` for the cfgs a turn's own checks left for a later round: they are
    checked once the base cfg holds, and always by the gate."""
    if not spec.unchecked:
        return ()
    names = ", ".join(spec.unchecked)
    module = f"{spec.module}.tla"
    where = next((f.path for f in spec.files if PurePosixPath(f.path).name == module), module)
    return (
        Problem(
            "spec-not-yet-checked",
            where,
            f"the base check of {spec.module} does not hold, so {names} were not checked in "
            "this round: fix the base first; they are checked once it holds, and MAGE's gate "
            "checks them all when your work ends.",
        ),
    )


def _at_fill(spec: PartSpec, problems: Sequence[Problem]) -> list[Problem]:
    fill = next((f.path for f in spec.files if f.path.endswith(FILL)), f"{spec.module}{FILL}")
    generated = {f.path for f in spec.files} - {fill}
    routed: list[Problem] = []
    for problem in problems:
        found = places(problem, {})
        if found and not found <= generated:
            routed.append(problem)  # in the Fill, or in another part's file
        else:
            routed.append(Problem(problem.code, fill, f"{problem.where}: {problem.message}"))
    return routed


def _merged(all_tags: Iterable[SpecTags]) -> SpecTags:
    model: dict[str, list[Tagged]] = {}
    code: dict[str, list[CodeTie]] = {}
    files: dict[str, list[Tagged]] = {}
    requirement: dict[str, list[Tagged]] = {}
    unstated: dict[str, list[Tagged]] = {}
    says: dict[str, list[Tagged]] = {}
    bound: dict[str, list[Tagged]] = {}
    premise: dict[str, list[Tagged]] = {}
    assumptions: dict[str, str] = {}
    tests: list[TestOutcome] = []
    not_a_test: dict[str, str] = {}
    not_specified: list[tuple[str, str, str]] = []
    nothing: str | None = None
    no_property: dict[str, str] = {}
    shared: dict[str, list[Tagged]] = {}
    no_invariant: dict[str, str] = {}
    one_at_a_time: dict[str, tuple[CodeTie, str]] = {}
    not_expressible: dict[str, str] = {}
    exit_not_modelled: list[tuple[CodeTie, str]] = []
    unreadable: list[tuple[int, str]] = []
    for tags in all_tags:
        for into, more in (
            (model, tags.model),
            (files, tags.files),
            (requirement, tags.requirement),
            (unstated, tags.unstated),
            (says, tags.says),
            (bound, tags.bound),
            (premise, tags.premise),
            (shared, tags.shared),
        ):
            for element, ties in more.items():
                into.setdefault(element, []).extend(ties)
        for element, code_ties in tags.code.items():
            code.setdefault(element, []).extend(code_ties)
        for scenario, reason in tags.assumptions.items():
            assumptions.setdefault(scenario, reason)
        for path, reason in tags.not_a_test_outcome.items():
            not_a_test.setdefault(path, reason)
        for requirement_, reason in tags.no_property.items():
            no_property.setdefault(requirement_, reason)
        for variable, reason in tags.no_invariant.items():
            no_invariant.setdefault(variable, reason)
        for variable, kept in tags.one_at_a_time.items():
            one_at_a_time.setdefault(variable, kept)
        for outcome, reason in tags.not_expressible.items():
            not_expressible.setdefault(outcome, reason)
        tests.extend(tags.tests)
        exit_not_modelled.extend(tags.exit_not_modelled)
        not_specified.extend(tags.not_specified)
        unreadable.extend(tags.unreadable)
        nothing = tags.nothing if nothing is None else nothing
    return SpecTags(
        model=_frozen(model),
        code={element: tuple(ties) for element, ties in code.items()},
        files=_frozen(files),
        requirement=_frozen(requirement),
        unstated=_frozen(unstated),
        says=_frozen(says),
        bound=_frozen(bound),
        premise=_frozen(premise),
        assumptions=assumptions,
        tests=tuple(tests),
        not_a_test_outcome=not_a_test,
        not_specified=tuple(not_specified),
        nothing=nothing,
        no_property=no_property,
        shared=_frozen(shared),
        no_invariant=no_invariant,
        one_at_a_time=one_at_a_time,
        not_expressible=not_expressible,
        exit_not_modelled=tuple(exit_not_modelled),
        unreadable=tuple(unreadable),
    )


def _frozen(tags: Mapping[str, list[Tagged]]) -> dict[str, tuple[Tagged, ...]]:
    return {key: tuple(values) for key, values in tags.items()}
