"""Pure IO-free single-pass live conformance engine (`mage_modeling.conformance`).

Runs MAGE's `exact_checks` once against the published model and the live working-tree view,
normalizing line-shifted `@Mage::Exit` / `@Mage::ExitNotModelled` statements, passing
`CheckInput.stated_open`, running pure-Python `spec-code-*` TLA+ code-tie checks (zero Java),
enriching findings via `touches._touched`, and preserving epistemic honesty across
`(realizations, ways_in, exits, crossings, ties, observations)`. No IO.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from mage_core.index.graph import CodeGraph
from mage_core.modelstore import (
    VIEWS_PROJECTION_PREFIX,
    ModelVersionId,
    PublishedModel,
    is_views_projection,
)
from mage_core.runfiles import FrozenIndex, RunFiles
from mage_core.sysml import (
    Case,
    ExitLeftOut,
    ExitTie,
    Joining,
    ModelElement,
    ModelFacts,
    SysmlProblem,
)

from mage_modeling.cases import (
    part_files,
    parts_of_their_own,
    reach_groups,
    reach_needed,
    whose_test,
)
from mage_modeling.checks import CheckInput, exact_checks
from mage_modeling.derivation.part_graph import part_crossings, part_pairs, reach_of_tests
from mage_modeling.derivation.plan import Plan
from mage_modeling.owed import stated_places
from mage_modeling.owed_ways import Way, holds_ways, owed, owed_files, part_ways
from mage_modeling.problems import Problem
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import spec_parts
from mage_modeling.specs.exits import Exit
from mage_modeling.specs.layout import own_files
from mage_modeling.specs.names import symbol_token
from mage_modeling.stages import RECIPE, STAGES
from mage_modeling.touches import (
    _touched,  # pyright: ignore[reportPrivateUsage] - Spec 2 §2.1 reuses touches._touched
)

type CheckFamily = Literal[
    "realizations",
    "ways_in",
    "exits",
    "crossings",
    "ties",
    "observations",
]
type CheckFamilyStatus = Literal["verified", "violated", "skipped"]
type SummaryStatus = Literal["clean", "violated", "incomplete"]

CHECK_FAMILIES: Final[tuple[CheckFamily, ...]] = (
    "realizations",
    "ways_in",
    "exits",
    "crossings",
    "ties",
    "observations",
)

SPEC_CODE_TIE_CODES: Final[frozenset[str]] = frozenset(
    {
        "spec-code-path",
        "spec-code-symbol",
        "spec-code-quote",
        "spec-code-outside",
    }
)

_REALIZATION_CODES: Final[frozenset[str]] = frozenset(
    {
        "pattern-matches-nothing",
        "pattern-invalid",
        "not-covered",
        "test-realized",
        "realization-outside",
        "realization-on-usage",
    }
)
_WAYS_IN_CODES: Final[frozenset[str]] = frozenset({"way-in-unmodelled"})
_EXITS_CODES: Final[frozenset[str]] = frozenset({"exit-unanswered"})
_CROSSINGS_CODES: Final[frozenset[str]] = frozenset({"crossing-unanswered"})
_TIES_CODES: Final[frozenset[str]] = frozenset(
    {"relation-untied", "connection-unbacked", *SPEC_CODE_TIE_CODES}
)
_OBSERVATION_CODES: Final[frozenset[str]] = frozenset(
    {
        "quote-not-found",
        "quote-unobserved",
        "observation-uncited",
        "case-unobserved",
        "source-missing",
        "test-untied",
        "test-answered-twice",
        "verification-unbacked",
        "subject-not-reached-most",
    }
)

_REASON_LIVE_LAG: Final = "live index catching up to working tree"
_REASON_FROZEN_MISSING: Final = "frozen baseline index unavailable"
_REASON_TEXTS_MISSING: Final = "source texts unavailable"


class _Unset:
    pass


_UNSET: Final = _Unset()


@dataclass(frozen=True)
class CheckLedgerEntry:
    """Explicit verification status of one conformance check family."""

    check: CheckFamily
    status: CheckFamilyStatus
    reason: str | None = None


@dataclass(frozen=True)
class ConformanceFinding:
    """One boundary or tie drift finding enriched with impacted model elements."""

    code: str
    part: str | None
    path: str
    message: str
    affected_requirements: tuple[str, ...] = ()
    affected_cases: tuple[str, ...] = ()
    affected_specs: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConformanceReport:
    """Pure change-conformance report matching Spec 2 §2.3."""

    model_version_id: ModelVersionId
    code_version: str
    stale: bool
    summary_status: SummaryStatus
    changed_files: tuple[str, ...]
    ledger: tuple[CheckLedgerEntry, ...]
    findings: tuple[ConformanceFinding, ...]
    drifted_parts: tuple[str, ...]
    untrusted_repo_text: bool = True


def resolve_held(pass_name: str, plan: Plan | None = None) -> frozenset[str]:
    """Resolve `CheckInput.held` from `published.version.pass_name`.

    Uses `<stage>` for `views@<stage>`, the matching recipe pass for normal passes, and falls back
    to the full semantic recipe's last semantic pass (`verdicts`) for non-recipe pass names (such
    as Spec 3 `"reconcile"` or `"views"` on a semantic-only plan) so `plan.pass_named` never raises.
    """
    active_plan = plan if plan is not None else Plan(STAGES, RECIPE)
    target = (
        pass_name.removeprefix(VIEWS_PROJECTION_PREFIX)
        if pass_name.startswith(VIEWS_PROJECTION_PREFIX)
        else pass_name
    )
    by_name = {one.name: one for one in active_plan.recipe.passes}
    if target in by_name:
        return active_plan.held(by_name[target])
    if "verdicts" in by_name:
        return active_plan.held(by_name["verdicts"])
    full_plan = Plan(STAGES, RECIPE)
    semantic = [one for one in full_plan.recipe.passes if not is_views_projection(one.name)]
    fallback = next((one for one in semantic if one.name == "verdicts"), semantic[-1])
    return full_plan.held(fallback)


def normalize_exit_lines(
    facts: ModelFacts,
    frozen_graph: CodeGraph,
    live_graph: CodeGraph,
) -> ModelFacts:
    """Remap line numbers in `facts.exit_ties` and `facts.exits_not_modelled` when a way-in's
    ordered owed exit kinds (`OWED_KINDS`) match between `frozen_graph` and `live_graph`.
    """
    if not facts.exit_ties and not facts.exits_not_modelled:
        return facts
    frozen_exits = _owed_exits_by_way(frozen_graph)
    live_exits = _owed_exits_by_way(live_graph)
    line_maps: dict[Way, dict[int, int]] = {}
    for way in frozen_exits.keys() & live_exits.keys():
        frozen_owed = frozen_exits[way]
        live_owed = live_exits[way]
        if len(frozen_owed) != len(live_owed):
            continue
        if tuple(e.kind for e in frozen_owed) != tuple(e.kind for e in live_owed):
            continue
        if len({e.line for e in frozen_owed}) != len({e.line for e in live_owed}):
            continue
        line_maps[way] = {
            f_exit.line: l_exit.line for f_exit, l_exit in zip(frozen_owed, live_owed, strict=True)
        }
    if not line_maps:
        return facts

    ways_by_owner: dict[str, list[Way]] = defaultdict(list)
    for tie in facts.way_ins:
        if tie.path and tie.symbol:
            ways_by_owner[tie.owner].append((tie.path, tie.symbol))

    remapped_ties = tuple(_remap_exit_tie(tie, ways_by_owner, line_maps) for tie in facts.exit_ties)
    remapped_left = tuple(
        _remap_exit_left_out(left, ways_by_owner, line_maps) for left in facts.exits_not_modelled
    )
    if remapped_ties == facts.exit_ties and remapped_left == facts.exits_not_modelled:
        return facts
    return replace(facts, exit_ties=remapped_ties, exits_not_modelled=remapped_left)


def _owed_exits_by_way(graph: CodeGraph) -> dict[Way, tuple[Exit, ...]]:
    collected: dict[Way, list[Exit]] = defaultdict(list)
    for node in graph.nodes:
        if node.kind != "function" or node.file is None or node.line is None:
            continue
        collected[(node.file, symbol_token(node.label))].extend(node.exits)
    return {way: owed(exits) for way, exits in collected.items()}


def _remap_line(
    owner: str,
    symbol: str,
    line: int | None,
    ways_by_owner: Mapping[str, Sequence[Way]],
    line_maps: Mapping[Way, Mapping[int, int]],
) -> int | None:
    if line is None:
        return None
    named = [way for way in ways_by_owner.get(owner, ()) if way[1] == symbol]
    if len(named) != 1:
        return line
    line_map = line_maps.get(named[0])
    if line_map is None:
        return line
    return line_map.get(line, line)


def _remap_exit_tie(
    tie: ExitTie,
    ways_by_owner: Mapping[str, Sequence[Way]],
    line_maps: Mapping[Way, Mapping[int, int]],
) -> ExitTie:
    new_line = _remap_line(tie.owner, tie.symbol, tie.line, ways_by_owner, line_maps)
    return tie if new_line == tie.line else replace(tie, line=new_line)


def _remap_exit_left_out(
    left: ExitLeftOut,
    ways_by_owner: Mapping[str, Sequence[Way]],
    line_maps: Mapping[Way, Mapping[int, int]],
) -> ExitLeftOut:
    new_line = _remap_line(left.owner, left.symbol, left.line, ways_by_owner, line_maps)
    return left if new_line == left.line else replace(left, line=new_line)


async def check_conformance(
    files: RunFiles,
    published: PublishedModel,
    *,
    facts: ModelFacts | None,
    changed_files: Sequence[str],
    texts: Mapping[str, str] | None,
    live_index: FrozenIndex | None,
    live_graph: CodeGraph | None,
    frozen_graph: CodeGraph | None,
    frozen_index: FrozenIndex | _Unset | None = _UNSET,
    working_digests: Mapping[str, str] | None = None,
    sysml_errors: Sequence[SysmlProblem] = (),
    model_error: str | None = None,
    plan: Plan | None = None,
) -> ConformanceReport:
    """Run single-pass live `exact_checks` conformance against `published` with zero IO."""
    normalized_changed = tuple(sorted(set(changed_files)))
    live_lagging, lagging_files = _detect_live_lag(
        published=published,
        changed_files=normalized_changed,
        texts=texts,
        live_index=live_index,
        live_graph=live_graph,
        working_digests=working_digests,
    )
    stale = (
        live_index is None
        or live_index.version_label != published.version.code_version
        or bool(normalized_changed)
        or live_lagging
    )

    if facts is None:
        parse_reason = _parse_error_reason(sysml_errors, model_error)
        return _skipped_all_report(published, stale, normalized_changed, parse_reason)

    if frozen_graph is None or frozen_index is None:
        return _skipped_all_report(published, stale, normalized_changed, _REASON_FROZEN_MISSING)

    held = resolve_held(published.version.pass_name, plan)
    active_facts = (
        normalize_exit_lines(facts, frozen_graph, live_graph)
        if live_graph is not None and not live_lagging
        else facts
    )
    index_for_files: FrozenIndex | None = (
        live_index
        if live_index is not None
        else (frozen_index if isinstance(frozen_index, FrozenIndex) else None)
    )
    model_files = frozenset(doc.path for doc in published.documents)

    skipped_reasons = _initial_skip_reasons(
        active_facts=active_facts,
        held=held,
        texts=texts,
        live_index=live_index,
        live_graph=live_graph,
        live_lagging=live_lagging,
        lagging_files=lagging_files,
        index_for_files=index_for_files,
    )

    pairs = None
    crossings = None
    ways = None
    test_reach = None
    if live_index is not None and live_graph is not None and not live_lagging:
        if "structure" in held:
            pairs = await part_pairs(files, active_facts, model_files, live_index, only=None)
            crossings = await part_crossings(
                files, active_facts, model_files, live_index, only=None
            )
        if holds_ways(held):
            untested = live_index.code - live_index.tests
            ways = tuple(
                part_ways(live_graph, owed_files(active_facts, part, untested), None, part)
                for part in parts_of_their_own(active_facts)
            )
        groups = reach_groups(active_facts, model_files, live_index.code, live_index.tests)
        test_reach = await reach_of_tests(files, live_index, groups)

    spec_graph = live_graph or frozen_graph
    spec_inputs = (
        _build_spec_inputs(
            published,
            active_facts,
            spec_graph,
            texts,
            test_reach or {},
        )
        if texts is not None
        else None
    )

    kept: frozenset[str] = index_for_files.kept if index_for_files is not None else frozenset()
    code: frozenset[str] = index_for_files.code if index_for_files is not None else frozenset()
    tests: frozenset[str] = index_for_files.tests if index_for_files is not None else frozenset()
    ids_before = {
        e.element_id: e.qualified_name for e in active_facts.elements if e.element_id is not None
    }
    raw_problems = exact_checks(
        CheckInput(
            problems=(),
            facts=active_facts,
            kept=kept,
            code=code,
            tests=tests,
            ids_before=ids_before,
            part=None,
            own_agent_pieces=frozenset(),
            model_files=model_files,
            pairs=pairs,
            held=held,
            test_reach=test_reach,
            texts=texts,
            specifications=spec_inputs,
            crossings=crossings,
            stated_open=stated_places((f.path, f.text) for f in published.texts),
            ways=ways,
            graph=live_graph if (live_graph is not None and not live_lagging) else None,
        )
    )

    unread_properties = _unread_spec_properties(active_facts, spec_inputs)
    classified = _filter_and_classify(
        raw_problems,
        has_index=index_for_files is not None,
        live_lagging=live_lagging,
        live_graph=live_graph,
        lagging_files=lagging_files,
        unread_properties=unread_properties,
    )
    findings = _enrich_findings(
        classified,
        facts=active_facts,
        published=published,
        test_reach=test_reach,
        code=code,
        tests=tests,
        model_files=model_files,
    )
    violated_families: set[CheckFamily] = {family for family, _ in classified}
    ledger = tuple(
        _ledger_entry(family, violated_families, skipped_reasons) for family in CHECK_FAMILIES
    )
    drifted_parts = tuple(sorted({f.part for f in findings if f.part is not None}))
    summary_status = _summary_status(ledger, findings)
    return ConformanceReport(
        model_version_id=published.version.id,
        code_version=published.version.code_version,
        stale=stale,
        summary_status=summary_status,
        changed_files=normalized_changed,
        ledger=ledger,
        findings=findings,
        drifted_parts=drifted_parts,
        untrusted_repo_text=True,
    )


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _detect_live_lag(
    *,
    published: PublishedModel,
    changed_files: Sequence[str],
    texts: Mapping[str, str] | None,
    live_index: FrozenIndex | None,
    live_graph: CodeGraph | None,
    working_digests: Mapping[str, str] | None,
) -> tuple[bool, frozenset[str]]:
    if live_index is None or live_graph is None:
        return True, frozenset()
    lagging: set[str] = set()
    relevant = set(changed_files) | live_index.kept
    if live_index.digests is not None:
        if texts is not None:
            for path in relevant & texts.keys():
                digest = (
                    working_digests[path]
                    if working_digests is not None and path in working_digests
                    else _sha256_text(texts[path])
                )
                if live_index.digests.get(path) != digest:
                    lagging.add(path)
        if working_digests is not None:
            for path, digest in working_digests.items():
                if path in relevant and live_index.digests.get(path) != digest:
                    lagging.add(path)
            for path in set(changed_files) & live_index.kept:
                if path not in working_digests:
                    lagging.add(path)
    elif changed_files and live_index.version_label == published.version.code_version:
        return True, frozenset(changed_files)
    return bool(lagging), frozenset(lagging)


def _parse_error_reason(
    sysml_errors: Sequence[SysmlProblem],
    model_error: str | None,
) -> str:
    if model_error:
        return model_error
    if sysml_errors:
        first = sysml_errors[0]
        return f"SysML parse error at {first.path}:{first.line}: {first.message}"
    return "model could not be parsed (SysmlInvalid)"


def _skipped_all_report(
    published: PublishedModel,
    stale: bool,
    changed_files: tuple[str, ...],
    reason: str,
) -> ConformanceReport:
    return ConformanceReport(
        model_version_id=published.version.id,
        code_version=published.version.code_version,
        stale=stale,
        summary_status="incomplete",
        changed_files=changed_files,
        ledger=tuple(CheckLedgerEntry(family, "skipped", reason) for family in CHECK_FAMILIES),
        findings=(),
        drifted_parts=(),
        untrusted_repo_text=True,
    )


def _initial_skip_reasons(
    *,
    active_facts: ModelFacts,
    held: frozenset[str],
    texts: Mapping[str, str] | None,
    live_index: FrozenIndex | None,
    live_graph: CodeGraph | None,
    live_lagging: bool,
    lagging_files: frozenset[str],
    index_for_files: FrozenIndex | None,
) -> dict[CheckFamily, str]:
    reasons: dict[CheckFamily, str] = {}
    if live_lagging:
        reasons["ways_in"] = _REASON_LIVE_LAG
        reasons["exits"] = _REASON_LIVE_LAG
        reasons["crossings"] = _REASON_LIVE_LAG
    if index_for_files is None:
        reasons["realizations"] = _REASON_LIVE_LAG
    if texts is None:
        reasons["ties"] = _REASON_TEXTS_MISSING
        reasons["observations"] = _REASON_TEXTS_MISSING
    elif live_lagging:
        tests: frozenset[str] = (
            index_for_files.tests if index_for_files is not None else frozenset()
        )
        if (
            live_index is None
            or live_graph is None
            or reach_needed(active_facts, held)
            or bool(lagging_files & tests)
            or _has_test_sources(active_facts, tests)
        ):
            reasons["observations"] = _REASON_LIVE_LAG
    return reasons


def _has_test_sources(facts: ModelFacts, tests: frozenset[str]) -> bool:
    return any(
        src.path.strip() in tests
        for element in facts.elements
        if element.kind in ("requirement def", "verification def")
        for src in element.sources
    )


def _build_spec_inputs(
    published: PublishedModel,
    facts: ModelFacts,
    graph: CodeGraph,
    texts: Mapping[str, str],
    test_reach: Mapping[str, Mapping[str, int]],
) -> SpecInputs | None:
    found = spec_parts(published.texts, facts)
    if not found:
        return None
    parts = tuple(
        PartSpec(
            part=part,
            module=module,
            files=own_files(module, fill, published.texts),
            reading=None,
            problems=(),
            runs=(),
        )
        for part, module, fill in found
    )
    return SpecInputs(
        parts=parts,
        graph=graph,
        texts=texts,
        generated={},
        test_reach=test_reach,
    )


def _unread_spec_properties(
    facts: ModelFacts,
    spec_inputs: SpecInputs | None,
) -> frozenset[str]:
    """Property requirements whose `@Mage::Property` names an unread spec module defining the op."""
    if spec_inputs is None or not facts.property_marks:
        return frozenset()
    unread_specs = {spec.module: spec for spec in spec_inputs.parts if spec.reading is None}
    if not unread_specs:
        return frozenset()
    elements = {element.qualified_name: element for element in facts.elements}
    confirmed: set[str] = set()
    for mark in facts.property_marks:
        spec = unread_specs.get(mark.module)
        if spec is None:
            continue
        pattern = re.compile(
            rf"(?m)^[ \t]*(?:LOCAL[ \t]+)?{re.escape(mark.operator)}(?:[ \t]*\([^)]*\))?[ \t]*=="
        )
        if any(f.path.endswith(".tla") and pattern.search(f.text) for f in spec.files):
            for target in (mark.owner, *mark.about):
                element = elements.get(target)
                if (
                    element is not None
                    and element.kind == "requirement def"
                    and not element.sources
                ):
                    confirmed.add(target)
    return frozenset(confirmed)


def _filter_and_classify(
    problems: Sequence[Problem],
    *,
    has_index: bool,
    live_lagging: bool,
    live_graph: CodeGraph | None,
    lagging_files: frozenset[str],
    unread_properties: frozenset[str] = frozenset(),
) -> list[tuple[CheckFamily, Problem]]:
    kept: list[tuple[CheckFamily, Problem]] = []
    for problem in problems:
        family = _classify_problem(problem)
        if family is None:
            continue
        if not has_index and (family == "realizations" or problem.code == "source-missing"):
            continue
        if problem.code == "source-missing" and problem.where in unread_properties:
            continue
        if problem.code in ("spec-code-symbol", "spec-code-outside") and (
            live_graph is None
            or (
                live_lagging
                and (not lagging_files or _spec_problem_targets_lagging(problem, lagging_files))
            )
        ):
            continue
        kept.append((family, problem))
    return kept


def _spec_problem_targets_lagging(problem: Problem, lagging_files: frozenset[str]) -> bool:
    padded = f" {problem.message} "
    return any(f" {path} " in padded or f" {path}:" in padded for path in lagging_files)


def _classify_problem(problem: Problem) -> CheckFamily | None:
    return _classify_code_and_message(problem.code, problem.where, problem.message)


def _classify_code_and_message(code: str, where: str, msg: str) -> CheckFamily | None:
    if code in _REALIZATION_CODES:
        return "realizations"
    if code in _WAYS_IN_CODES:
        return "ways_in"
    if code in _EXITS_CODES:
        return "exits"
    if code in _CROSSINGS_CODES:
        return "crossings"
    if code in _TIES_CODES:
        return "ties"
    if code in _OBSERVATION_CODES:
        return "observations"
    if code == "statement-unneeded":
        return _classify_statement_unneeded(where, msg)
    if code == "statement-unread":
        return _classify_statement_unread(msg)
    return None


def _classify_statement_unneeded(where: str, msg: str) -> CheckFamily | None:
    where_file = where.split(":", 1)[0]
    if where_file.endswith(".tla"):
        # Only spec-code-* problems are kept from TLA+ Fills (Spec 2 §2.1).
        return None
    if "is tied to no way in" in msg or "@Mage::Exit" in msg or "@Mage::ExitNotModelled" in msg:
        return "exits"
    if "@Mage::NotAWayIn" in msg or "@Mage::WayIn" in msg:
        return "ways_in"
    if "@Mage::Crossing" in msg:
        return "crossings"
    if "@Mage::NotConnected" in msg or "@Mage::Separate" in msg or "@Mage::NotSpecified" in msg:
        return "ties"
    if (
        "@Mage::NotVerifying" in msg
        or "@Mage::NotInGraph" in msg
        or "@Mage::NoRequirements" in msg
        or "@Mage::NotAUseCase" in msg
    ):
        return "observations"
    return None


def _classify_statement_unread(msg: str) -> CheckFamily | None:
    if "@Mage::WayIn" in msg:
        return "ways_in"
    if "@Mage::Exit" in msg or "@Mage::ExitNotModelled" in msg:
        return "exits"
    return None


def _enrich_findings(
    classified: Sequence[tuple[CheckFamily, Problem]],
    *,
    facts: ModelFacts,
    published: PublishedModel,
    test_reach: Mapping[str, Mapping[str, int]] | None,
    code: frozenset[str],
    tests: frozenset[str],
    model_files: frozenset[str],
) -> tuple[ConformanceFinding, ...]:
    elements = {e.qualified_name: e for e in facts.elements}
    part_defs = {e.qualified_name for e in facts.elements if e.kind == "part def"}
    joinings = {j.qualified_name: j for j in facts.joinings}
    cases_by_name = {c.qualified_name: c for c in facts.cases}
    fill_to_spec = {
        fill: (part, module) for part, module, fill in spec_parts(published.texts, facts)
    }
    part_code = part_files(facts, model_files, code, tests)

    return tuple(
        _build_finding(
            problem,
            facts=facts,
            elements=elements,
            part_defs=part_defs,
            joinings=joinings,
            cases_by_name=cases_by_name,
            fill_to_spec=fill_to_spec,
            test_reach=test_reach,
            part_code=part_code,
        )
        for _, problem in classified
    )


def _build_finding(
    problem: Problem,
    *,
    facts: ModelFacts,
    elements: Mapping[str, ModelElement],
    part_defs: set[str],
    joinings: Mapping[str, Joining],
    cases_by_name: Mapping[str, Case],
    fill_to_spec: Mapping[str, tuple[str, str]],
    test_reach: Mapping[str, Mapping[str, int]] | None,
    part_code: Mapping[str, frozenset[str]],
) -> ConformanceFinding:
    if problem.code in SPEC_CODE_TIE_CODES:
        fill_path = problem.where.split(":", 1)[0]
        part, module = fill_to_spec.get(fill_path, (None, None))
        touched = _touched(facts, fill_path, part) if part is not None else None
        specs = sorted(
            {*(touched.specifications if touched else ()), *((module,) if module else ())}
        )
        return ConformanceFinding(
            code=problem.code,
            part=part,
            path=fill_path,
            message=problem.message,
            affected_requirements=touched.requirements if touched else (),
            affected_cases=touched.cases if touched else (),
            affected_specs=tuple(specs),
        )

    if problem.code in ("not-covered", "test-untied", "test-answered-twice"):
        path = problem.where
        part = (
            whose_test(test_reach.get(path, {}), part_code)
            if problem.code in ("test-untied", "test-answered-twice") and test_reach is not None
            else None
        )
        touched = _touched(facts, path, part) if part is not None else None
        return ConformanceFinding(
            code=problem.code,
            part=part,
            path=path,
            message=problem.message,
            affected_requirements=touched.requirements if touched else (),
            affected_cases=touched.cases if touched else (),
            affected_specs=touched.specifications if touched else (),
        )

    element = elements.get(problem.where)
    if element is not None:
        return _finding_from_element(
            problem,
            element=element,
            facts=facts,
            part_defs=part_defs,
            cases_by_name=cases_by_name,
        )

    joining = joinings.get(problem.where)
    if joining is not None:
        part = joining.owner if joining.owner in part_defs else None
        touched = _touched(facts, joining.document, part) if part is not None else None
        return ConformanceFinding(
            code=problem.code,
            part=part,
            path=joining.document,
            message=problem.message,
            affected_requirements=touched.requirements if touched else (),
            affected_cases=touched.cases if touched else (),
            affected_specs=touched.specifications if touched else (),
        )

    return ConformanceFinding(
        code=problem.code,
        part=None,
        path=problem.where,
        message=problem.message,
    )


def _finding_from_element(
    problem: Problem,
    *,
    element: ModelElement,
    facts: ModelFacts,
    part_defs: set[str],
    cases_by_name: Mapping[str, Case],
) -> ConformanceFinding:
    path = element.document
    part = _resolve_owner_part(problem.where, element, facts, part_defs, cases_by_name)
    if element.kind in ("requirement def", "requirement"):
        return _requirement_finding(problem, path, element.qualified_name, part, facts)
    if element.kind == "verification def":
        case_obj = cases_by_name.get(element.qualified_name)
        touched = _touched(facts, path, part) if part is not None else None
        reqs = sorted(
            {*(touched.requirements if touched else ()), *(case_obj.verifies if case_obj else ())}
        )
        cases = sorted({*(touched.cases if touched else ()), element.qualified_name})
        return ConformanceFinding(
            code=problem.code,
            part=part,
            path=path,
            message=problem.message,
            affected_requirements=tuple(reqs),
            affected_cases=tuple(cases),
            affected_specs=touched.specifications if touched else (),
        )
    touched = _touched(facts, path, part) if part is not None else None
    return ConformanceFinding(
        code=problem.code,
        part=part,
        path=path,
        message=problem.message,
        affected_requirements=touched.requirements if touched else (),
        affected_cases=touched.cases if touched else (),
        affected_specs=touched.specifications if touched else (),
    )


def _resolve_owner_part(
    qname: str,
    element: ModelElement,
    facts: ModelFacts,
    part_defs: set[str],
    cases_by_name: Mapping[str, Case],
) -> str | None:
    if qname in part_defs:
        return qname
    enclosing = _enclosing_part_def(qname, part_defs)
    if enclosing is not None:
        return enclosing
    if element.kind == "action def":
        performers = sorted(
            {p.performer for p in facts.performs if p.action == qname and p.performer in part_defs}
        )
        if performers:
            doc_parts = {
                e.qualified_name
                for e in facts.elements
                if e.kind == "part def" and e.document == element.document
            }
            same_doc = [p for p in performers if p in doc_parts]
            return same_doc[0] if same_doc else performers[0]
        return _own_part_of_document(element.document, facts)
    if element.kind == "verification def":
        case = cases_by_name.get(qname)
        if case is not None and case.subject in part_defs:
            return case.subject
        return None
    if element.kind in ("requirement def", "requirement"):
        return _part_for_requirement(qname, facts, part_defs)
    return _own_part_of_document(element.document, facts)


def _enclosing_part_def(qname: str, part_defs: set[str]) -> str | None:
    matches = [p for p in part_defs if qname.startswith(f"{p}::")]
    return max(matches, key=len) if matches else None


def _own_part_of_document(document: str, facts: ModelFacts) -> str | None:
    in_doc = sorted(
        e.qualified_name for e in facts.elements if e.kind == "part def" and e.document == document
    )
    if not in_doc:
        return None
    stem = document.removesuffix(".sysml").rsplit("/", 1)[-1]
    own = f"{stem}::{stem}"
    return own if own in in_doc else (in_doc[0] if len(in_doc) == 1 else None)


def _part_for_requirement(qname: str, facts: ModelFacts, part_defs: set[str]) -> str | None:
    names = _requirement_names(qname, facts)
    satisfying = sorted(
        {s.by for s in facts.satisfactions if s.requirement in names and s.by in part_defs}
    )
    if satisfying:
        return satisfying[0]
    subjects = sorted(
        {
            c.subject
            for c in facts.cases
            if c.kind == "verification" and c.subject in part_defs and names & set(c.verifies)
        }
    )
    return subjects[0] if subjects else None


def _requirement_names(qname: str, facts: ModelFacts) -> set[str]:
    kinds = {e.qualified_name: e.kind for e in facts.elements}
    usages = {
        one for one, other in facts.references if other == qname and kinds.get(one) == "requirement"
    }
    return {qname, *usages}


def _requirement_finding(
    problem: Problem,
    path: str,
    req_name: str,
    part: str | None,
    facts: ModelFacts,
) -> ConformanceFinding:
    names = _requirement_names(req_name, facts)
    touched = _touched(facts, path, part) if part is not None else None
    reqs = set(touched.requirements if touched else ()) | {req_name}
    cases = set(touched.cases if touched else ()) | {
        c.qualified_name
        for c in facts.cases
        if c.kind == "verification" and (names & set(c.verifies))
    }
    specs = set(touched.specifications if touched else ())
    return ConformanceFinding(
        code=problem.code,
        part=part,
        path=path,
        message=problem.message,
        affected_requirements=tuple(sorted(reqs)),
        affected_cases=tuple(sorted(cases)),
        affected_specs=tuple(sorted(specs)),
    )


def _ledger_entry(
    family: CheckFamily,
    violated_families: set[CheckFamily],
    skipped_reasons: Mapping[CheckFamily, str],
) -> CheckLedgerEntry:
    if family in violated_families:
        return CheckLedgerEntry(family, "violated", None)
    if family in skipped_reasons:
        return CheckLedgerEntry(family, "skipped", skipped_reasons[family])
    return CheckLedgerEntry(family, "verified", None)


def _summary_status(
    ledger: tuple[CheckLedgerEntry, ...],
    findings: tuple[ConformanceFinding, ...],
) -> SummaryStatus:
    if findings or any(entry.status == "violated" for entry in ledger):
        return "violated"
    if any(entry.status == "skipped" for entry in ledger):
        return "incomplete"
    return "clean"


def _matches_paths(path: str, paths: Sequence[str]) -> bool:
    """Return True when `path` equals or lies under any directory prefix in `paths`."""
    return any(path == filt or path.startswith(f"{filt}/") for filt in paths)


def _finding_matches_paths(
    finding: ConformanceFinding,
    paths: Sequence[str],
    part_files: Mapping[str, Collection[str]],
) -> bool:
    """Keep `finding` if its path or any file realized by its owning part matches `paths`."""
    if _matches_paths(finding.path, paths):
        return True
    if finding.part is None:
        return False
    return any(_matches_paths(owned, paths) for owned in part_files.get(finding.part, ()))


def scope_conformance_report(
    report: ConformanceReport,
    *,
    paths: Sequence[str],
    part_files: Mapping[str, Collection[str]],
) -> ConformanceReport:
    """Filter `findings` to `paths` (or owned part files) and recompute ledger and summary."""
    scoped_findings = tuple(
        finding for finding in report.findings if _finding_matches_paths(finding, paths, part_files)
    )
    violated_families: set[CheckFamily] = set()
    for finding in scoped_findings:
        family = _classify_code_and_message(finding.code, finding.path, finding.message)
        if family is not None:
            violated_families.add(family)
    scoped_ledger = tuple(
        entry
        if entry.status == "skipped"
        else CheckLedgerEntry(
            entry.check,
            "violated" if entry.check in violated_families else "verified",
            None,
        )
        for entry in report.ledger
    )
    scoped_drifted = tuple(sorted({f.part for f in scoped_findings if f.part is not None}))
    return replace(
        report,
        summary_status=_summary_status(scoped_ledger, scoped_findings),
        ledger=scoped_ledger,
        findings=scoped_findings,
        drifted_parts=scoped_drifted,
    )
