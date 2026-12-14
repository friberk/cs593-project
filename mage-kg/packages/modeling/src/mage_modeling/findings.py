"""What a derived model leaves open (requirements and views design, section 4.4): computed from
the model's facts and the reach of the test files, and never a problem. A stated requirement that
nothing satisfies is a finding, not an error: a gap is reported and never filled in. No IO."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from mage_core.index.graph import CodeGraph
from mage_core.sysml import ModelFacts, Planned

from mage_modeling.cases import (
    parts_of_their_own,
    unobserved_claims,
    unseen_tests,
)
from mage_modeling.owed_ways import owed_files, part_ways, untied_ways
from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs.verdicts import Verdict

INITIAL = "Initial predicate"  # TLC's label of a trace's first state, which no action took
UNSTATED = "unstated"  # what a violated property states when no requirement of the model does
PLANNED_UNIMPLEMENTED = "planned-unimplemented"


@dataclass(frozen=True)
class Violation:
    """A property a specification violates: reported, never a problem of the turn."""

    part: str
    property: str
    scenario: str  # `base` for the base run
    assumptions: tuple[str, ...]  # the reasons of the scenario's `@assumption`
    requirement: str  # the requirement it states, or `unstated`
    actions: tuple[str, ...]  # the actions of the counterexample, in order


@dataclass(frozen=True)
class NotSpecifiedLeaf:
    """A leaf the generator does not follow (a form it has no text for): said, never a problem."""

    leaf: str
    reason: str


@dataclass(frozen=True)
class Unchecked:
    """A property whose run did not finish, or stopped at another property's violation."""

    part: str
    property: str
    scenario: str


@dataclass(frozen=True)
class ExitNotModelled:
    """An exit of a way in a specification states it does not model, with why."""

    module: str
    path: str
    symbol: str
    quote: str
    reason: str


@dataclass(frozen=True)
class Findings:
    unsatisfied: tuple[str, ...]  # stated requirement definitions nothing satisfies
    unverified: tuple[str, ...]  # requirement definitions no verification case verifies
    verifying_nothing: tuple[str, ...]  # verification cases that verify no requirement
    unreached: tuple[str, ...]  # parts with a file of their own that no test file reaches
    violated: tuple[Violation, ...] = ()
    unchecked: tuple[Unchecked, ...] = ()
    not_specified: tuple[NotSpecifiedLeaf, ...] = ()
    unstated_requirements: tuple[str, ...] = ()  # marked requirements no document states
    unseen: tuple[str, ...] = ()
    # the system's cases backed by a reading where the graph gives no reach: `<case>: <test file>
    # (<the reason of its @Mage::NotInGraph>)`, one for each such test file
    not_expressible: tuple[str, ...] = ()
    # the tests whose assertion a Fill says the specification cannot express
    # (`obligations.inexpressible_tests`): asserted by the test, never covered by a specification
    exits_not_modelled: tuple[ExitNotModelled, ...] = ()
    # the exits of ways in the specifications state they leave out (`mtk-dq6.45`)
    ways_in_untied: tuple[str, ...] = ()
    # the ways in with one path out that no action of the behavior is tied to
    # (`owed_ways.untied_ways`, `mtk-dq6.50`)
    unobserved: tuple[str, ...] = ()
    # the cases and test-quoted requirements that rest on no observation MAGE could read
    # (`cases.unobserved_claims`, `mtk-dq6.51`): what the rules owe nothing for
    open_obligations: tuple[str, ...] = ()
    # what a specification turn still owed when it ended, stated open by code
    # (`opened.open_obligations`, `mtk-dq6.49`)
    not_kept: tuple[tuple[str, str], ...] = ()
    # each part whose agent's specification MAGE did not keep (its stub or earlier Fill stands),
    # with why (`opened.not_kept_specifications`, `mtk-dq6.55`): listed first
    planned_unimplemented: tuple[str, ...] = ()
    # elements still carrying `@Mage::Planned` after reconcile (`allow_remaining_planned=True`)


def findings(
    facts: ModelFacts,
    tests: frozenset[str],
    test_reach: Mapping[str, Mapping[str, int]],
    verdicts: Sequence[Verdict] = (),
    stated: Mapping[tuple[str, str], str] | None = None,
    not_specified: Iterable[tuple[str, str]] = (),
    not_expressible: Iterable[str] = (),
    *,
    exits_not_modelled: Iterable[ExitNotModelled] = (),
    ways_in_untied: Iterable[str] = (),
    graph: CodeGraph | None = None,
    open_obligations: Iterable[str] = (),
    not_kept: Iterable[tuple[str, str]] = (),
) -> Findings:
    """`test_reach` as `CheckInput.test_reach` has it; only the reach of a file of `tests`
    counts. `verdicts` are what the specifications' runs said, and `stated` the requirement usage
    each property states, by (module, property); `not_specified` is each leaf the generator does not
    follow with its reason; `not_expressible` each test whose assertion a Fill says the
    specification cannot express; `graph` the frozen code graph carrying AST test observations
    (None: what rests on no observation is not looked for). Each tuple is sorted."""
    stated = stated or {}
    stated_requirements = set(stated.values())
    requirements = {e.qualified_name for e in facts.elements if e.kind == "requirement def"}
    verification = [case for case in facts.cases if case.kind == "verification"]
    verified = {requirement for case in verification for requirement in case.verifies}
    satisfied = {satisfaction.requirement for satisfaction in facts.satisfactions}
    reached = {
        part for test in tests for part, count in test_reach.get(test, {}).items() if count > 0
    }
    return Findings(
        # a property read out of the code is listed under the unstated ones only: `satisfy`
        # allocates a stated requirement to a part (rulings R36)
        unsatisfied=tuple(sorted(requirements - satisfied - _marked(facts))),
        unverified=tuple(sorted(requirements - verified)),
        verifying_nothing=tuple(sorted(c.qualified_name for c in verification if not c.verifies)),
        unreached=tuple(part for part in parts_of_their_own(facts) if part not in reached),
        violated=tuple(
            sorted(
                {
                    Violation(
                        v.part,
                        v.property,
                        v.scenario,
                        v.assumptions,
                        stated.get((v.module, v.property), UNSTATED),
                        tuple(step.action for step in v.trace if step.action != INITIAL),
                    )
                    for v in verdicts
                    if v.result == "violated"
                },
                key=lambda f: (f.part, f.property, f.scenario),
            )
        ),
        unchecked=tuple(
            sorted(
                {
                    Unchecked(v.part, v.property, v.scenario)
                    for v in verdicts
                    if v.result == "unchecked"
                },
                key=lambda f: (f.part, f.property, f.scenario),
            )
        ),
        not_specified=tuple(NotSpecifiedLeaf(*pair) for pair in sorted(set(not_specified))),
        unstated_requirements=tuple(sorted(_unstated(facts) - stated_requirements)),
        unseen=tuple(
            sorted(
                f"{case.qualified_name}: {test} ({case.not_in_graph.strip()})"
                for case in verification
                if case.not_in_graph is not None and case.not_in_graph.strip()
                for test in unseen_tests(facts, case, tests, test_reach)
            )
        ),
        not_expressible=tuple(sorted(set(not_expressible))),
        exits_not_modelled=tuple(
            sorted(set(exits_not_modelled), key=lambda e: (e.module, e.path, e.symbol, e.quote))
        ),
        ways_in_untied=tuple(sorted(set(ways_in_untied))),
        unobserved=() if graph is None else unobserved_claims(facts, tests, graph),
        open_obligations=tuple(sorted(set(open_obligations))),
        not_kept=tuple(sorted(set(not_kept))),
        planned_unimplemented=tuple(
            sorted(
                {
                    _planned_entry(element.qualified_name, item)
                    for element in facts.elements
                    for item in element.planned
                }
            )
        ),
    )


def _planned_entry(qualified_name: str, item: Planned) -> str:
    target = item.target.strip()
    reason = item.reason.strip()
    if target and reason:
        return f"{qualified_name} -> {target} ({reason})"
    if target:
        return f"{qualified_name} -> {target}"
    if reason:
        return f"{qualified_name} ({reason})"
    return qualified_name


def _unstated(facts: ModelFacts) -> set[str]:
    """The requirements no document states, by their usage, the one name a property's
    `@requirement` and a `verify` give a requirement: the usage of each definition a
    `@Mage::Property` with a reason marks (the definition itself while it has none). A mark with
    no reason is a stated property's, about the usage it states, and lists nothing."""
    kinds = {e.qualified_name: e.kind for e in facts.elements}
    usages: dict[str, list[str]] = {}
    for usage, definition in facts.references:
        if kinds.get(usage) == "requirement":
            usages.setdefault(definition, []).append(usage)
    return {usage for owner in _marked(facts) for usage in usages.get(owner, [owner])}


def _marked(facts: ModelFacts) -> set[str]:
    """The requirement definitions a `@Mage::Property` with a reason marks: the properties no
    document states."""
    return {m.owner for m in facts.property_marks if m.unstated.strip()}


def render_findings(found: Findings) -> str:
    """One list for each finding, `none` for an empty one; the same findings give the same
    text. A specification MAGE did not keep comes first, and every verdict of its part says that
    it is a verdict of the specification MAGE kept (`mtk-dq6.55`)."""
    kept = {part for part, _ in found.not_kept}
    lists: list[tuple[str, Sequence[str]]] = (
        [
            (
                "Specifications MAGE did not keep",
                [
                    f"{part}: its specification is MAGE's stub or its earlier Fill; the "
                    f"agent's was not kept, for {reason}"
                    for part, reason in found.not_kept
                ],
            )
        ]
        if found.not_kept
        else []
    )
    lists += [
        (title, names)
        for title, names in (
            ("Requirements nothing satisfies", found.unsatisfied),
            ("Requirements no verification case verifies", found.unverified),
            ("Verification cases that verify no requirement", found.verifying_nothing),
            ("Parts no test file reaches", found.unreached),
        )
    ]
    # the lists of the specifications appear only when there is something to say: a run with no
    # specification pass has none, and says nothing of them; so does the list of the cases backed
    # by a reading, which most models do not have
    lists += [
        (title, names)
        for title, names in (
            (
                "Properties the specifications violate",
                [_whose(_violation(v), v.part, kept) for v in found.violated],
            ),
            (
                "Properties not checked to the end",
                [_whose(_unchecked(u), u.part, kept) for u in found.unchecked],
            ),
            (
                "Leaves not specified",
                [f"{n.leaf}: {n.reason}" for n in found.not_specified],
            ),
            ("Requirements no document states", found.unstated_requirements),
            ("Verified by a reading; the graph gives no reach", found.unseen),
            ("Claims that rest on no observation MAGE could read", found.unobserved),
            ("Tests whose assertion the specifications cannot express", found.not_expressible),
            (
                "Exits of ways in the specifications do not model",
                [
                    f"{e.module}: {e.path} {e.symbol} `{e.quote}`: {e.reason}"
                    for e in found.exits_not_modelled
                ],
            ),
            (
                "Ways in with one path out that no action of the behavior is tied to",
                found.ways_in_untied,
            ),
            (
                "Obligations left open, as stated when each piece of work ended",
                found.open_obligations,
            ),
            (
                f"Planned elements not yet implemented ({PLANNED_UNIMPLEMENTED})",
                found.planned_unimplemented,
            ),
        )
        if names
    ]
    return "\n".join(_listed(title, names) for title, names in lists)


def _whose(line: str, part: str, not_kept: set[str]) -> str:
    if part not in not_kept:
        return line
    return f"{line} (a verdict of the specification MAGE kept, not the agent's)"


def _where(part: str, prop: str, scenario: str, assumptions: Sequence[str] = ()) -> str:
    if scenario == "base":
        return f"{part}, {prop}, base run"
    return f"{part}, {prop}, scenario {scenario} ({' '.join(assumptions)})"


def _violation(v: Violation) -> str:
    states = "no requirement (unstated)" if v.requirement == UNSTATED else v.requirement
    actions = ", ".join(v.actions) or "none"
    where = _where(v.part, v.property, v.scenario, v.assumptions)
    return f"{where}: states {states}; actions: {actions}"


def _unchecked(u: Unchecked) -> str:
    return _where(u.part, u.property, u.scenario)


def _listed(title: str, names: Sequence[str]) -> str:
    if not names:
        return f"{title}: none."
    return "\n".join([f"{title} ({len(names)}):", *(f"- {name}" for name in names)])


type FindingStatus = Literal["computed", "unavailable", "source_changed", "source_unavailable"]
type SourceVerification = Literal["verified", "source_changed", "source_unavailable"]

_ALL_FINDING_CATEGORIES: tuple[str, ...] = (
    "unsatisfied",
    "unverified",
    "verifying_nothing",
    "unreached",
    "violated",
    "unchecked",
    "not_specified",
    "unstated_requirements",
    "unseen",
    "not_expressible",
    "exits_not_modelled",
    "ways_in_untied",
    "unobserved",
    "open_obligations",
    "not_kept",
    "planned_unimplemented",
)


@dataclass(frozen=True)
class ModelFindingsReport:
    """Completed findings paired with explicit per-category availability statuses."""

    findings: Findings
    statuses: Mapping[str, FindingStatus]

    def status(self, category: str) -> FindingStatus:
        return self.statuses.get(category, "unavailable")


def complete_findings_summary(
    facts: ModelFacts,
    tests: frozenset[str] | None = None,
    test_reach: Mapping[str, Mapping[str, int]] | None = None,
    verdicts: Sequence[Verdict] = (),
    stated: Mapping[tuple[str, str], str] | None = None,
    not_specified: Iterable[tuple[str, str]] = (),
    not_expressible: Iterable[str] = (),
    *,
    exits_not_modelled: Iterable[ExitNotModelled] = (),
    ways_in_untied: Iterable[str] | None = None,
    ways_in_status: FindingStatus | None = None,
    unobserved_status: FindingStatus | None = None,
    test_statuses: Mapping[str, SourceVerification] | None = None,
    open_obligations: Iterable[str] = (),
    not_kept: Iterable[tuple[str, str]] = (),
    frozen_graph: CodeGraph | None = None,
    frozen_code: frozenset[str] | None = None,
    code_texts: Mapping[str, str] | None = None,
    code_statuses: Mapping[str, SourceVerification] | None = None,
) -> ModelFindingsReport:
    """Compute all `Findings` fields with explicit per-category availability status.

    Never substitutes `()` as `"computed"` when the frozen graph or verified source bytes are
    unavailable or changed.
    """
    statuses: dict[str, FindingStatus] = dict.fromkeys(_ALL_FINDING_CATEGORIES, "computed")

    reach_available = tests is not None and test_reach is not None
    effective_tests: frozenset[str] = tests if tests is not None else frozenset[str]()
    effective_reach: Mapping[str, Mapping[str, int]] = test_reach if test_reach is not None else {}
    if not reach_available:
        statuses["unreached"] = "unavailable"
        statuses["unseen"] = "unavailable"

    resolved_ways_in, ways_status = _resolve_ways_in_untied(
        facts,
        effective_tests,
        ways_in_untied=ways_in_untied,
        ways_in_status=ways_in_status,
        frozen_graph=frozen_graph,
        frozen_code=frozen_code,
        tests_present=tests is not None,
        code_texts=code_texts,
        code_statuses=code_statuses,
    )
    statuses["ways_in_untied"] = ways_status

    resolved_graph, resolved_unobserved_status = _resolve_unobserved_inputs(
        facts,
        tests=tests,
        frozen_graph=frozen_graph,
        unobserved_status=unobserved_status,
        test_statuses=test_statuses,
    )
    statuses["unobserved"] = resolved_unobserved_status

    computed = findings(
        facts,
        effective_tests,
        effective_reach,
        verdicts,
        stated,
        not_specified,
        not_expressible,
        exits_not_modelled=exits_not_modelled,
        ways_in_untied=resolved_ways_in,
        graph=resolved_graph,
        open_obligations=open_obligations,
        not_kept=not_kept,
    )
    if not reach_available:
        computed = replace(computed, unreached=(), unseen=())
    return ModelFindingsReport(findings=computed, statuses=statuses)


def _resolve_ways_in_untied(
    facts: ModelFacts,
    tests: frozenset[str],
    *,
    ways_in_untied: Iterable[str] | None,
    ways_in_status: FindingStatus | None,
    frozen_graph: CodeGraph | None,
    frozen_code: frozenset[str] | None,
    tests_present: bool,
    code_texts: Mapping[str, str] | None,
    code_statuses: Mapping[str, SourceVerification] | None,
) -> tuple[tuple[str, ...], FindingStatus]:
    if ways_in_status is not None:
        if ways_in_status != "computed":
            return (), ways_in_status
        return tuple(sorted(set(ways_in_untied or ()))), "computed"
    if ways_in_untied is not None:
        return tuple(sorted(set(ways_in_untied))), "computed"
    if frozen_graph is None or frozen_code is None or not tests_present:
        return (), "unavailable"

    untested = frozen_code - tests
    parts = parts_of_their_own(facts)
    owning = {part: owed_files(facts, part, untested) for part in parts}
    needed_files = sorted(frozenset[str]().union(*owning.values()))
    if not needed_files:
        return (), "computed"
    if code_texts is None or code_statuses is None:
        return (), "source_unavailable"
    file_states = [code_statuses.get(path, "source_unavailable") for path in needed_files]
    if "source_changed" in file_states:
        return (), "source_changed"
    if any(
        state != "verified" or path not in code_texts
        for state, path in zip(file_states, needed_files, strict=True)
    ):
        return (), "source_unavailable"
    part_ways_list = tuple(
        part_ways(frozen_graph, files_of, code_texts, part)
        for part, files_of in owning.items()
        if files_of
    )
    return untied_ways(facts, part_ways_list), "computed"


def _resolve_unobserved_inputs(
    facts: ModelFacts,
    *,
    tests: frozenset[str] | None,
    frozen_graph: CodeGraph | None,
    unobserved_status: FindingStatus | None,
    test_statuses: Mapping[str, SourceVerification] | None,
) -> tuple[CodeGraph | None, FindingStatus]:
    if unobserved_status is not None:
        if unobserved_status != "computed":
            return None, unobserved_status
        return frozen_graph, "computed"
    if tests is None or frozen_graph is None:
        return None, "unavailable"
    if test_statuses is None:
        return frozen_graph, "computed"

    relevant = _relevant_test_files(facts, tests)
    if not relevant:
        return frozen_graph, "computed"
    states = [test_statuses.get(path, "source_unavailable") for path in relevant]
    if "source_changed" in states:
        return None, "source_changed"
    if any(state != "verified" for state in states):
        return None, "source_unavailable"
    return frozen_graph, "computed"


def _relevant_test_files(facts: ModelFacts, tests: frozenset[str]) -> tuple[str, ...]:
    relevant: set[str] = set()
    case_names = {case.qualified_name for case in facts.cases if case.kind == "verification"}
    for element in facts.elements:
        if element.kind == "verification def" and element.qualified_name in case_names:
            for pattern in element.realizations:
                try:
                    relevant |= matched(pattern, tests)
                except PatternError:
                    continue
        elif element.kind == "requirement def" and len(element.sources) == 1:
            path = element.sources[0].path.strip()
            if path in tests:
                relevant.add(path)
    return tuple(sorted(relevant))
