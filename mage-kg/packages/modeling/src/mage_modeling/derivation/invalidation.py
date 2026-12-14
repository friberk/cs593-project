"""Pure dependency-cone invalidation planner and file-ownership exemptions (Spec 4 §§3.2-3.3).

Determines which parts and passes need re-derivation on a `scope="drifted"` run, signals root
structural shifts that require falling back to `scope="full"`, supports runtime ADR 0048
request-carrying pulls during `behavior`, and computes file-ownership exemptions (`exempted_files`
and `ids_removable`) for `kept_problems` and `_ids`. No IO.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, cast

from mage_core.index.graph import CodeGraph
from mage_core.json import JsonValue
from mage_core.runfiles import relation_examples
from mage_core.sysml import ElementKind, ModelElement, ModelFacts, SysmlDocument

from mage_modeling.cases import is_verification_file, system_of
from mage_modeling.derivation.model_files import realized
from mage_modeling.kinds import KIND_NEEDS
from mage_modeling.links import in_context
from mage_modeling.patterns import PatternError, matched
from mage_modeling.specs.layout import spec_folder
from mage_modeling.stages.verdicts import SPECIFICATIONS_FILE, TRACE_FILE
from mage_modeling.ties import parts_with_pieces

if TYPE_CHECKING:
    from mage_modeling.conformance import ConformanceFinding, ConformanceReport

CODE_INVALIDATED_PASSES: tuple[str, ...] = (
    "structure",
    "behavior",
    "verification",
    "specification",
)
TEST_INVALIDATED_PASSES: tuple[str, ...] = ("verification",)
AGENT_PASSES: tuple[str, ...] = (
    "system",
    "structure",
    "behavior",
    "verification",
    "requirements",
    "specification",
)
ALWAYS_RUN_PASSES: tuple[str, ...] = ("requirements", "verdicts", "views")

_SUFFIX = ".sysml"
_VERIFICATION_SUFFIX = "Verification.sysml"
_REQUIREMENTS_FILE = "Requirements.sysml"
_OPEN_SUFFIX = ".open.json"
_SPEC_SUFFIXES = (".tla", ".cfg", ".trace.json")

_TEST_OBSERVATION_CODES: frozenset[str] = frozenset(
    {
        "test-untied",
        "test-answered-twice",
        "verification-unbacked",
        "subject-not-reached-most",
        "case-unobserved",
        "quote-not-found",
        "quote-unobserved",
        "observation-uncited",
        "source-missing",
    }
)
_OBSERVATION_STATEMENT_MARKERS: tuple[str, ...] = (
    "@Mage::NotVerifying",
    "@Mage::NotInGraph",
    "@Mage::NoRequirements",
    "@Mage::NotAUseCase",
)
_EXEMPTION_STAGE_ORDER: Mapping[str, int] = {
    "system": 0,
    "structure": 1,
    "behavior": 2,
    "verification": 3,
    "specification": 3,
    "requirements": 4,
    "verdicts": 4,
    "views": 5,
}


@dataclass(frozen=True)
class FileOwnershipExemptions:
    """Files and elements owned by invalidated parts for a pass, plus removable IDs."""

    exempted_files: frozenset[str]
    ids_removable: frozenset[str]
    exempt_elements: frozenset[str] | None = None


@dataclass(frozen=True)
class InvalidationPlan:
    """Pure invalidation result for a `scope="drifted"` derivation run."""

    fallback_to_full: bool
    fallback_reasons: tuple[str, ...]
    code_parts: frozenset[str]
    test_only_parts: frozenset[str]
    cone: frozenset[str]
    invalidated: Mapping[str, tuple[str, ...]]
    inherited: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        """Whether no part in any pass is invalidated and no full fallback was triggered."""
        return not self.fallback_to_full and not any(self.invalidated.values())

    def to_json(self, *, seed_version: str | None = None) -> dict[str, JsonValue]:
        """Serialize as the durable task payload kept by `RootFlow._notes_and_seed`."""
        return {
            "seed_version": seed_version,
            "fallback_to_full": self.fallback_to_full,
            "fallback_reasons": list(self.fallback_reasons),
            "inherited": list(self.inherited),
            "invalidated": {
                pass_name: list(parts) for pass_name, parts in self.invalidated.items()
            },
            "test_only_parts": list[JsonValue](sorted(self.test_only_parts)),
        }


@dataclass(frozen=True)
class _PartHierarchy:
    model_files: frozenset[str]
    system: str | None
    root_part: str | None
    part_docs: Mapping[str, str]
    children_by_parent: Mapping[str, tuple[str, ...]]
    parent_of: Mapping[str, str]
    owner_of_node: Mapping[str, str]
    path_to_part: Mapping[str, str]
    short_to_parts: Mapping[str, tuple[str, ...]]


def sibling_uses(
    facts: ModelFacts,
    model_files: AbstractSet[str],
    code: AbstractSet[str],
    tests: AbstractSet[str],
    graph: CodeGraph,
) -> dict[str, tuple[tuple[str, str], ...]]:
    """Build per-parent `(caller, callee)` sibling edges from `graph` and realized code files."""
    untested = frozenset(code) - frozenset(tests)
    file_uses = frozenset((edge.source_file, edge.target_file) for edge in relation_examples(graph))
    by_parent: dict[str, tuple[tuple[str, str], ...]] = {}
    for parent, children in parts_with_pieces(facts, frozenset(model_files)).items():
        groups = {child: realized(facts, child, untested) for child in children}
        groups_of: dict[str, list[str]] = {}
        for child, files in groups.items():
            for file in files:
                groups_of.setdefault(file, []).append(child)
        edges = sorted(
            {
                (user, used)
                for user_file, used_file in file_uses
                for user in groups_of.get(user_file, ())
                for used in groups_of.get(used_file, ())
                if user != used
            }
        )
        if edges:
            by_parent[parent] = tuple(edges)
    return by_parent


def dependency_cone(
    parts: Iterable[str],
    facts: ModelFacts,
    *,
    uses: Mapping[str, Iterable[tuple[str, str]]] | Iterable[tuple[str, str]] = (),
    graph: CodeGraph | None = None,
    code: AbstractSet[str] | None = None,
    tests: AbstractSet[str] = frozenset(),
    model_files: AbstractSet[str] | None = None,
) -> frozenset[str]:
    """Compute `cone(P) = P | ancestors(P) | transitive caller siblings of P within each parent`,
    returning canonical file-backed part definitions."""
    hierarchy = _build_hierarchy(facts, model_files)
    resolved_seeds = _resolve_many(parts, hierarchy, allow_inplace=True, label="parts")
    if not resolved_seeds:
        return frozenset()
    uses_by_parent = _normalize_uses(
        uses, hierarchy, facts=facts, graph=graph, code=code, tests=tests
    )
    return _compute_cone(resolved_seeds, hierarchy, uses_by_parent)


def pull_request_parts(
    active: AbstractSet[str],
    pulled: Iterable[str],
    facts: ModelFacts,
    *,
    model_files: AbstractSet[str] | None = None,
) -> frozenset[str]:
    """Add dynamically pulled ADR 0048 request-carrying parts (and all ancestors) to `active`."""
    hierarchy = _build_hierarchy(facts, model_files)
    updated = set(active)
    for raw in pulled:
        part = _resolve_part(raw, hierarchy, allow_inplace=False)
        if part is None:
            raise ValueError(f"Unknown part for ADR 0048 pull: {raw!r}")
        current: str | None = part
        while current is not None and current not in updated:
            updated.add(current)
            current = hierarchy.parent_of.get(current)
    return frozenset(updated)


def extend_invalidation_for_requests(
    plan: InvalidationPlan,
    pulled: Iterable[str],
    facts: ModelFacts,
    *,
    model_files: AbstractSet[str] | None = None,
) -> InvalidationPlan:
    """Return a copy of `plan` adding `pulled` parts and their ancestors to downstream passes."""
    pulled_with_ancestors = pull_request_parts(frozenset(), pulled, facts, model_files=model_files)
    updated_invalidated = dict(plan.invalidated)
    for pass_name in ("behavior", "verification", "specification"):
        current = frozenset(updated_invalidated.get(pass_name, ()))
        updated_invalidated[pass_name] = tuple(sorted(current | pulled_with_ancestors))
    updated_inherited = tuple(step for step in plan.inherited if not updated_invalidated.get(step))
    return InvalidationPlan(
        fallback_to_full=plan.fallback_to_full,
        fallback_reasons=plan.fallback_reasons,
        code_parts=plan.code_parts,
        test_only_parts=plan.test_only_parts,
        cone=plan.cone,
        invalidated=updated_invalidated,
        inherited=updated_inherited,
    )


def plan_invalidation(
    facts: ModelFacts,
    *,
    report: ConformanceReport | None = None,
    drifted_parts: Iterable[str] = (),
    request_parts: Iterable[str] = (),
    findings: Sequence[ConformanceFinding] = (),
    changed_files: Iterable[str] = (),
    code: AbstractSet[str] | None = None,
    tests: AbstractSet[str] = frozenset(),
    kept: AbstractSet[str] | None = None,
    realized_files: Mapping[str, AbstractSet[str]] | None = None,
    uses: Mapping[str, Iterable[tuple[str, str]]] | Iterable[tuple[str, str]] = (),
    graph: CodeGraph | None = None,
    model_files: AbstractSet[str] | None = None,
) -> InvalidationPlan:
    """Compute the pure pass-by-part invalidation plan for a `scope="drifted"` run."""
    hierarchy = _build_hierarchy(facts, model_files)
    all_findings: tuple[ConformanceFinding, ...] = (
        *(report.findings if report is not None else ()),
        *findings,
    )
    all_changed = tuple(
        dict.fromkeys((*(report.changed_files if report is not None else ()), *changed_files))
    )
    all_drifted = tuple(
        dict.fromkeys((*(report.drifted_parts if report is not None else ()), *drifted_parts))
    )

    fallback_reasons = _fallback_reasons(
        facts,
        hierarchy,
        findings=all_findings,
        code=code,
        tests=tests,
        kept=kept,
        realized_files=realized_files,
    )
    if fallback_reasons:
        return InvalidationPlan(
            fallback_to_full=True,
            fallback_reasons=fallback_reasons,
            code_parts=frozenset(),
            test_only_parts=frozenset(),
            cone=frozenset(),
            invalidated={pass_name: () for pass_name in CODE_INVALIDATED_PASSES},
            inherited=(),
        )

    requested_raw = _resolve_many(
        request_parts, hierarchy, allow_inplace=True, label="request_parts"
    )
    drifted_raw = _resolve_many(all_drifted, hierarchy, allow_inplace=True, label="drifted_parts")
    code_seeds, test_only_parts = _classify_impacted_parts(
        requested_raw=requested_raw,
        drifted_raw=drifted_raw,
        findings=all_findings,
        changed_files=all_changed,
        tests=tests,
        hierarchy=hierarchy,
    )

    if not code_seeds and not test_only_parts:
        return InvalidationPlan(
            fallback_to_full=False,
            fallback_reasons=(),
            code_parts=frozenset(),
            test_only_parts=frozenset(),
            cone=frozenset(),
            invalidated={pass_name: () for pass_name in CODE_INVALIDATED_PASSES},
            inherited=AGENT_PASSES,
        )

    uses_by_parent = _normalize_uses(
        uses, hierarchy, facts=facts, graph=graph, code=code, tests=tests
    )
    cone = _compute_cone(code_seeds, hierarchy, uses_by_parent) if code_seeds else frozenset[str]()
    code_parts = frozenset(hierarchy.owner_of_node.get(p, p) for p in code_seeds)
    remaining_test_only = frozenset(p for p in test_only_parts if p not in cone)
    verification_closure = _close_test_only_verification(remaining_test_only, hierarchy)
    verification_parts = tuple(sorted(cone | verification_closure))
    code_tuple = tuple(sorted(cone))
    invalidated: dict[str, tuple[str, ...]] = {
        "structure": code_tuple,
        "behavior": code_tuple,
        "verification": verification_parts,
        "specification": code_tuple,
    }
    inherited = ("system",) if cone else ("system", "structure", "behavior", "specification")
    return InvalidationPlan(
        fallback_to_full=False,
        fallback_reasons=(),
        code_parts=code_parts,
        test_only_parts=remaining_test_only,
        cone=cone,
        invalidated=invalidated,
        inherited=inherited,
    )


def file_ownership_exemptions(
    invalidated: Mapping[str, Collection[str]],
    facts: ModelFacts,
    texts: Iterable[SysmlDocument | str] = (),
    *,
    model_files: AbstractSet[str] | None = None,
    include_verdicts: bool = False,
    pass_name: str | None = None,
    test_only_parts: Collection[str] | None = None,
) -> FileOwnershipExemptions:
    """Compute pass-scoped file/element exemptions and removable IDs."""
    text_paths = tuple(item.path if isinstance(item, SysmlDocument) else item for item in texts)
    fact_files = frozenset(e.document for e in facts.elements if e.document)
    extra_model_files = frozenset(p for p in text_paths if p.endswith(_SUFFIX))
    combined_model_files = (
        frozenset(model_files) | extra_model_files
        if model_files is not None
        else fact_files | extra_model_files
    )
    hierarchy = _build_hierarchy(facts, combined_model_files)
    exempted: set[str] = set()
    part_sysml_files: set[str] = set()
    single_pass_sysml: set[str] = set()

    if pass_name in (None, "structure", "behavior"):
        stages_for_parts = ("structure", "behavior") if pass_name is None else (pass_name,)
        for stage in stages_for_parts:
            for part in _resolve_owner_parts(invalidated.get(stage, ()), hierarchy):
                if doc := hierarchy.part_docs.get(part):
                    exempted.add(doc)
                    part_sysml_files.add(doc)

    verification_parts = _verification_owned_parts(invalidated, hierarchy, test_only_parts)
    if pass_name in (None, "verification") and hierarchy.system is not None:
        for part in verification_parts:
            short = part.rsplit("::", 1)[-1]
            vfile = f"{hierarchy.system}/{short}{_VERIFICATION_SUFFIX}"
            exempted.add(vfile)
            single_pass_sysml.add(vfile)

    if pass_name in (None, "specification"):
        for part in _resolve_owner_parts(invalidated.get("specification", ()), hierarchy):
            doc = hierarchy.part_docs.get(part)
            if doc is None:
                continue
            folder = PurePosixPath(spec_folder(doc))
            for path in text_paths:
                if PurePosixPath(path).parent != folder or not path.endswith(_SPEC_SUFFIXES):
                    continue
                if (
                    hierarchy.system is not None
                    and path == f"{hierarchy.system}/{TRACE_FILE}"
                    and not include_verdicts
                ):
                    continue
                exempted.add(path)

    open_stages = CODE_INVALIDATED_PASSES if pass_name is None else (pass_name,)
    for stage in open_stages:
        raw_stage_parts = (
            verification_parts
            if stage == "verification"
            else _resolve_owner_parts(invalidated.get(stage, ()), hierarchy)
        )
        for part in raw_stage_parts:
            doc = hierarchy.part_docs.get(part)
            if doc is None:
                continue
            prefix = f"{doc.removesuffix(_SUFFIX)}.{stage}."
            for path in text_paths:
                if path.startswith(prefix) and path.endswith(_OPEN_SUFFIX):
                    exempted.add(path)

    if pass_name in (None, "requirements"):
        if hierarchy.system is not None:
            rfile = f"{hierarchy.system}/{_REQUIREMENTS_FILE}"
            exempted.add(rfile)
            single_pass_sysml.add(rfile)
            req_open_prefix = f"{hierarchy.system}.requirements."
            for path in text_paths:
                if path.startswith(req_open_prefix) and path.endswith(_OPEN_SUFFIX):
                    exempted.add(path)
        else:
            for path in hierarchy.model_files:
                if path == _REQUIREMENTS_FILE or path.endswith(f"/{_REQUIREMENTS_FILE}"):
                    exempted.add(path)
                    single_pass_sysml.add(path)

    if hierarchy.system is not None and (
        pass_name == "verdicts" or (pass_name is None and include_verdicts)
    ):
        specs_file = f"{hierarchy.system}/{SPECIFICATIONS_FILE}"
        exempted.add(specs_file)
        single_pass_sysml.add(specs_file)
        exempted.add(f"{hierarchy.system}/{TRACE_FILE}")

    frozen_exempted = frozenset(exempted)
    if pass_name is None:
        exempt_elements: frozenset[str] | None = None
        ids_removable = frozenset(
            element.element_id
            for element in facts.elements
            if element.element_id is not None and element.document in frozen_exempted
        )
    else:
        elements_by_qname = {e.qualified_name: e for e in facts.elements}
        pass_idx = _EXEMPTION_STAGE_ORDER.get(pass_name, 0)
        eligible = {
            element.qualified_name
            for element in facts.elements
            if element.document in single_pass_sysml
            or (
                element.document in part_sysml_files
                and (
                    pass_name == "structure"
                    or _effective_stage(element, elements_by_qname) >= pass_idx
                )
            )
        }
        exempt_elements = frozenset(eligible)
        ids_removable = frozenset(
            element.element_id
            for element in facts.elements
            if element.element_id is not None and element.qualified_name in exempt_elements
        )
    return FileOwnershipExemptions(
        exempted_files=frozen_exempted,
        ids_removable=ids_removable,
        exempt_elements=exempt_elements,
    )


def _close_test_only_verification(
    test_only: AbstractSet[str],
    hierarchy: _PartHierarchy,
) -> frozenset[str]:
    closed: set[str] = set(test_only)
    queue = deque(sorted(closed))
    while queue:
        current = queue.popleft()
        parent = hierarchy.parent_of.get(current)
        if parent is None:
            continue
        owner = hierarchy.owner_of_node.get(parent, parent)
        if owner not in closed:
            closed.add(owner)
            queue.append(owner)
    return frozenset(closed)


def _resolve_owner_parts(
    raw_parts: Iterable[str],
    hierarchy: _PartHierarchy,
) -> tuple[str, ...]:
    resolved: list[str] = []
    seen: set[str] = set()
    for raw_part in raw_parts:
        part = _resolve_part(raw_part, hierarchy, allow_inplace=False) or raw_part
        if part not in seen:
            seen.add(part)
            resolved.append(part)
    return tuple(resolved)


def _verification_owned_parts(
    invalidated: Mapping[str, Collection[str]],
    hierarchy: _PartHierarchy,
    test_only_parts: Collection[str] | None,
) -> tuple[str, ...]:
    candidates = _resolve_owner_parts(invalidated.get("verification", ()), hierarchy)
    if test_only_parts is None:
        return candidates
    direct = set(_resolve_owner_parts(invalidated.get("behavior", ()), hierarchy)) | set(
        _resolve_owner_parts(test_only_parts, hierarchy)
    )
    return tuple(part for part in candidates if part in direct)


def _element_stage(kind: ElementKind) -> int:
    need = KIND_NEEDS.get(kind)
    return 0 if need is None else _EXEMPTION_STAGE_ORDER.get(need, 0)


def _effective_stage(
    element: ModelElement,
    elements_by_qname: Mapping[str, ModelElement],
) -> int:
    stage = _element_stage(element.kind)
    current = element.qualified_name
    while "::" in current:
        current = current.rpartition("::")[0]
        parent = elements_by_qname.get(current)
        if parent is not None:
            stage = max(stage, _element_stage(parent.kind))
    return stage


def _context_roots(facts: ModelFacts) -> frozenset[str]:
    packages = frozenset(e.qualified_name for e in facts.elements if e.kind == "package")
    systems = frozenset(
        e.qualified_name.split("::", 1)[0] for e in facts.elements if "/" not in e.document
    )
    return packages | systems


def _build_hierarchy(facts: ModelFacts, model_files: AbstractSet[str] | None) -> _PartHierarchy:
    files = (
        frozenset(model_files)
        if model_files is not None
        else frozenset(e.document for e in facts.elements if e.document)
    )
    system = system_of(files)
    context_roots = _context_roots(facts)

    part_docs: dict[str, str] = {}
    path_to_part: dict[str, str] = {}
    short_to_parts_mut: dict[str, list[str]] = {}
    for element in facts.elements:
        if element.kind != "part def" or in_context(element, context_roots):
            continue
        qname = element.qualified_name
        part_docs[qname] = element.document
        short = qname.rsplit("::", 1)[-1]
        short_to_parts_mut.setdefault(short, []).append(qname)
        stem = element.document.removesuffix(_SUFFIX).rsplit("/", 1)[-1]
        if qname == f"{stem}::{stem}":
            path_to_part[element.document.removesuffix(_SUFFIX)] = qname

    root_candidate = f"{system}::{system}" if system is not None else None
    root_part = root_candidate if root_candidate in part_docs else None

    children_by_parent = parts_with_pieces(facts, files)
    parent_of: dict[str, str] = {
        child: parent for parent, children in children_by_parent.items() for child in children
    }
    owner_of_node: dict[str, str] = {}
    for qname, document in part_docs.items():
        part_path = document.removesuffix(_SUFFIX)
        owner = path_to_part.get(part_path)
        owner_of_node[qname] = owner if owner is not None else qname

    return _PartHierarchy(
        model_files=files,
        system=system,
        root_part=root_part,
        part_docs=part_docs,
        children_by_parent=children_by_parent,
        parent_of=parent_of,
        owner_of_node=owner_of_node,
        path_to_part=path_to_part,
        short_to_parts={k: tuple(sorted(v)) for k, v in short_to_parts_mut.items()},
    )


def _resolve_part(raw: str, hierarchy: _PartHierarchy, *, allow_inplace: bool) -> str | None:
    if raw in hierarchy.part_docs:
        return raw if allow_inplace else hierarchy.owner_of_node.get(raw, raw)
    if raw in hierarchy.path_to_part:
        return hierarchy.path_to_part[raw]
    matches = hierarchy.short_to_parts.get(raw)
    if matches and len(matches) == 1:
        found = matches[0]
        return found if allow_inplace else hierarchy.owner_of_node.get(found, found)
    return None


def _resolve_many(
    raw_parts: Iterable[str],
    hierarchy: _PartHierarchy,
    *,
    allow_inplace: bool,
    label: str,
) -> set[str]:
    resolved: set[str] = set()
    for raw in raw_parts:
        part = _resolve_part(raw, hierarchy, allow_inplace=allow_inplace)
        if part is None:
            raise ValueError(f"Unknown part in {label}: {raw!r}")
        resolved.add(part)
    return resolved


def _resolve_sibling(raw: str, children: Sequence[str]) -> str | None:
    if raw in children:
        return raw
    tail = raw.rsplit("/", 1)[-1]
    if "/" in raw:
        candidate = f"{tail}::{tail}"
        if candidate in children:
            return candidate
    matches = [c for c in children if c.rsplit("::", 1)[-1] == raw]
    return matches[0] if len(matches) == 1 else None


def _normalize_uses(
    uses: Mapping[str, Iterable[tuple[str, str]]] | Iterable[tuple[str, str]],
    hierarchy: _PartHierarchy,
    *,
    facts: ModelFacts,
    graph: CodeGraph | None,
    code: AbstractSet[str] | None,
    tests: AbstractSet[str],
) -> dict[str, tuple[tuple[str, str], ...]]:
    if isinstance(uses, Mapping):
        uses_map = cast("Mapping[str, Iterable[tuple[str, str]]]", uses)
        grouped: dict[str, list[tuple[str, str]]] = {}
        for raw_parent, pairs in uses_map.items():
            parent = _resolve_part(raw_parent, hierarchy, allow_inplace=False) or raw_parent
            children = hierarchy.children_by_parent.get(parent, ())
            for raw_caller, raw_callee in pairs:
                caller = _resolve_sibling(raw_caller, children)
                callee = _resolve_sibling(raw_callee, children)
                if caller is not None and callee is not None and caller != callee:
                    grouped.setdefault(parent, []).append((caller, callee))
        return {k: tuple(sorted(set(v))) for k, v in grouped.items()}

    pair_list = list(uses)
    if pair_list:
        grouped = {}
        for raw_caller, raw_callee in pair_list:
            caller = _resolve_part(raw_caller, hierarchy, allow_inplace=True)
            callee = _resolve_part(raw_callee, hierarchy, allow_inplace=True)
            if caller is None or callee is None or caller == callee:
                continue
            parent = hierarchy.parent_of.get(caller)
            if parent is not None and hierarchy.parent_of.get(callee) == parent:
                grouped.setdefault(parent, []).append((caller, callee))
        return {k: tuple(sorted(set(v))) for k, v in grouped.items()}

    if graph is not None and code is not None:
        return sibling_uses(facts, hierarchy.model_files, code, tests, graph)
    return {}


def _compute_cone(
    seeds: Iterable[str],
    hierarchy: _PartHierarchy,
    uses_by_parent: Mapping[str, Sequence[tuple[str, str]]],
) -> frozenset[str]:
    callers_by_parent: dict[str, dict[str, set[str]]] = {}
    for parent, pairs in uses_by_parent.items():
        rev: dict[str, set[str]] = {}
        for caller, callee in pairs:
            if caller != callee:
                rev.setdefault(callee, set()).add(caller)
        callers_by_parent[parent] = rev

    active = {seed for seed in seeds if seed in hierarchy.part_docs}
    queue = deque(sorted(active))
    while queue:
        current = queue.popleft()
        parent = hierarchy.parent_of.get(current)
        if parent is None:
            continue
        if parent not in active:
            active.add(parent)
            queue.append(parent)
        for caller in callers_by_parent.get(parent, {}).get(current, ()):
            if caller not in active:
                active.add(caller)
                queue.append(caller)

    return frozenset(hierarchy.owner_of_node.get(node, node) for node in active)


def _fallback_reasons(
    facts: ModelFacts,
    hierarchy: _PartHierarchy,
    *,
    findings: Sequence[ConformanceFinding],
    code: AbstractSet[str] | None,
    tests: AbstractSet[str],
    kept: AbstractSet[str] | None,
    realized_files: Mapping[str, AbstractSet[str]] | None,
) -> tuple[str, ...]:
    reasons: list[str] = []
    for finding in findings:
        if finding.code == "not-covered":
            reasons.append(f"unassigned code file: {finding.path}")

    if code is not None:
        untested = frozenset(code) - frozenset(tests)
        accounted = _accounted_files(facts, untested)
        for path in sorted(untested - accounted):
            reasons.append(f"unassigned code file: {path}")

    context_roots = _context_roots(facts)
    for element in sorted(facts.elements, key=lambda el: el.qualified_name):
        if element.kind != "part def" or in_context(element, context_roots):
            continue
        if (
            hierarchy.root_part is not None
            and element.qualified_name == hierarchy.root_part
            and not element.realizations
        ):
            continue
        if element.planned and not element.realizations:
            continue
        if realized_files is not None and element.qualified_name in realized_files:
            if not realized_files[element.qualified_name]:
                reasons.append(
                    f"emptied part (all realizing files removed): {element.qualified_name}"
                )
            continue
        if not element.realizations:
            continue
        if code is not None:
            matched_files = realized(
                facts, element.qualified_name, frozenset(code) - frozenset(tests)
            )
            if not matched_files:
                reasons.append(
                    f"emptied part (all realizing files removed): {element.qualified_name}"
                )
        elif kept is not None:
            matched_files = realized(
                facts, element.qualified_name, frozenset(kept) - frozenset(tests)
            )
            if not matched_files:
                reasons.append(
                    f"emptied part (all realizing files removed): {element.qualified_name}"
                )

    return tuple(dict.fromkeys(reasons))


def _accounted_files(facts: ModelFacts, files: frozenset[str]) -> frozenset[str]:
    accounted: set[str] = set()
    for element in facts.elements:
        for pattern in (*element.realizations, *element.unassigned):
            try:
                accounted.update(matched(pattern, files))
            except PatternError:
                continue
    return frozenset(accounted)


def _classify_impacted_parts(
    *,
    requested_raw: AbstractSet[str],
    drifted_raw: AbstractSet[str],
    findings: Sequence[ConformanceFinding],
    changed_files: Sequence[str],
    tests: AbstractSet[str],
    hierarchy: _PartHierarchy,
) -> tuple[set[str], set[str]]:
    code_seeds = set(requested_raw)
    findings_by_owner: dict[str, list[ConformanceFinding]] = {}
    code_from_findings: set[str] = set()

    for finding in findings:
        target = _finding_target(finding, hierarchy)
        if target is None:
            continue
        owner = hierarchy.owner_of_node.get(target, target)
        findings_by_owner.setdefault(owner, []).append(finding)
        if not _is_test_only_finding(finding, hierarchy.system):
            code_from_findings.add(target)

    code_seeds.update(code_from_findings)
    test_only_parts: set[str] = set()
    code_owners = {hierarchy.owner_of_node.get(p, p) for p in code_seeds}

    for owner, owner_findings in findings_by_owner.items():
        if owner in code_owners:
            continue
        if owner_findings and all(
            _is_test_only_finding(f, hierarchy.system) for f in owner_findings
        ):
            test_only_parts.add(owner)

    test_set = frozenset(tests)
    changed_set = frozenset(changed_files)
    all_tests_changed = bool(changed_set) and changed_set <= test_set
    for raw in drifted_raw:
        owner = hierarchy.owner_of_node.get(raw, raw)
        if owner in code_owners or owner in findings_by_owner:
            continue
        if all_tests_changed:
            test_only_parts.add(owner)
        else:
            code_seeds.add(raw)
            code_owners.add(owner)

    return code_seeds, test_only_parts


def _finding_target(
    finding: ConformanceFinding,
    hierarchy: _PartHierarchy,
) -> str | None:
    if finding.part is not None:
        resolved = _resolve_part(finding.part, hierarchy, allow_inplace=True)
        return resolved if resolved is not None else finding.part
    if finding.code == "not-covered" or _is_requirements_only_finding(finding, hierarchy.system):
        return None
    return hierarchy.root_part


def _is_verification_path(path: str, system: str | None) -> bool:
    if system is not None:
        return is_verification_file(path, system)
    return "/" in path and path.rsplit("/", 1)[-1].endswith(_VERIFICATION_SUFFIX)


def _is_requirements_only_finding(finding: ConformanceFinding, system: str | None) -> bool:
    if system is not None and finding.path == f"{system}/{_REQUIREMENTS_FILE}":
        return True
    if finding.path == _REQUIREMENTS_FILE or finding.path.endswith(f"/{_REQUIREMENTS_FILE}"):
        return True
    return finding.code == "statement-unneeded" and any(
        marker in finding.message for marker in ("@Mage::NoRequirements", "@Mage::NotAUseCase")
    )


def _is_test_only_finding(finding: ConformanceFinding, system: str | None) -> bool:
    if finding.code in _TEST_OBSERVATION_CODES:
        return True
    if finding.code == "statement-unneeded" and any(
        marker in finding.message for marker in _OBSERVATION_STATEMENT_MARKERS
    ):
        return True
    return finding.code in (
        "pattern-matches-nothing",
        "pattern-invalid",
    ) and _is_verification_path(finding.path, system)
