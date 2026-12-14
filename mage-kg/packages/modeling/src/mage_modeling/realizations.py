"""Pure builder of the per-part realizations map written at model publish. No IO."""

from collections.abc import Sequence

from mage_core.json import JsonValue
from mage_core.sysml import Case, ModelElement, ModelFacts

from mage_modeling.specs.verdicts import Verdict


def build_realizations(
    facts: ModelFacts,
    verdicts: Sequence[Verdict] | None = None,
) -> dict[str, JsonValue]:
    """Build the `parts` map for `<repo>/.mage/realizations.json` from `facts` and `verdicts`.

    Returns `{qualified_name: {"patterns", "requirements_count", "verification_cases",
    "violated_verdicts"}}` keyed by each `part def`'s qualified name, without `version_id`
    (which `ModelStore.publish` stamps atomically).
    """
    part_defs = sorted(
        (element for element in facts.elements if element.kind == "part def"),
        key=lambda element: element.qualified_name,
    )
    if not part_defs:
        return {}

    satisfied_by_part = _satisfied_by_part(facts)
    verification_cases = [case for case in facts.cases if case.kind == "verification"]
    cases_by_subject: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for case in verification_cases:
        if case.subject is not None:
            cases_by_subject.setdefault(case.subject, []).append(
                (case.qualified_name, case.verifies)
            )
    modules_by_part = _modules_by_part(facts)
    violated_entries = [verdict for verdict in (verdicts or ()) if verdict.result == "violated"]

    parts: dict[str, JsonValue] = {}
    for element in part_defs:
        parts[element.qualified_name] = _part_entry(
            element,
            satisfied_by_part=satisfied_by_part.get(element.qualified_name, set()),
            subject_cases=cases_by_subject.get(element.qualified_name, ()),
            verification_cases=verification_cases,
            spec_modules=modules_by_part.get(element.qualified_name, set()),
            violated_entries=violated_entries,
        )
    return parts


def _part_entry(
    element: ModelElement,
    *,
    satisfied_by_part: set[str],
    subject_cases: Sequence[tuple[str, tuple[str, ...]]],
    verification_cases: Sequence[Case],
    spec_modules: set[str],
    violated_entries: Sequence[Verdict],
) -> dict[str, JsonValue]:
    qname = element.qualified_name
    requirements = set(satisfied_by_part)
    case_names: set[str] = set()
    for case_name, verifies in subject_cases:
        case_names.add(case_name)
        requirements.update(verifies)
    for case in verification_cases:
        # Link cross-part verification cases that verify any requirement satisfied by this part.
        if satisfied_by_part.intersection(case.verifies):
            case_names.add(case.qualified_name)

    violated = {
        _verdict_label(verdict)
        for verdict in violated_entries
        if verdict.part == qname or (not verdict.part and verdict.module in spec_modules)
    }

    patterns: list[JsonValue] = [*dict.fromkeys(element.realizations)]
    cases_list: list[JsonValue] = [*sorted(case_names)]
    violated_list: list[JsonValue] = [*sorted(violated)]
    return {
        "patterns": patterns,
        "requirements_count": len(requirements),
        "verification_cases": cases_list,
        "violated_verdicts": violated_list,
    }


def _satisfied_by_part(facts: ModelFacts) -> dict[str, set[str]]:
    satisfied: dict[str, set[str]] = {}
    for sat in facts.satisfactions:
        satisfied.setdefault(sat.by, set()).add(sat.requirement)
    return satisfied


def _modules_by_part(facts: ModelFacts) -> dict[str, set[str]]:
    modules: dict[str, set[str]] = {}
    for mark in facts.specifications:
        for target in mark.about:
            modules.setdefault(target, set()).add(mark.module)
    return modules


def _verdict_label(verdict: Verdict) -> str:
    prefix = verdict.module or verdict.part
    return f"{prefix}::{verdict.property}" if prefix else verdict.property
