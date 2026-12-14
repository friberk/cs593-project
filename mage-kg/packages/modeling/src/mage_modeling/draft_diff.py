"""Pure IO-free model and TLA+ specification delta calculation for design drafts. No IO."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from mage_core.drafts import DraftScope
from mage_core.specs import SpecFile
from mage_core.sysml import ElementKind, ModelElement, ModelFacts

from mage_modeling.specs.configs import KEEPS_GENERATED
from mage_modeling.specs.tags import read_tags

_PART_KINDS: frozenset[ElementKind] = frozenset({"part def", "part"})
_PORT_KINDS: frozenset[ElementKind] = frozenset({"port def", "port"})
_CONNECTION_KINDS: frozenset[ElementKind] = frozenset({"connection", "interface"})
_ACTION_KINDS: frozenset[ElementKind] = frozenset({"action def", "action", "perform"})
_REQUIREMENT_KINDS: frozenset[ElementKind] = frozenset({"requirement def", "requirement"})
_VERIFICATION_CASE_KINDS: frozenset[ElementKind] = frozenset({"verification def"})

_MODULE_RE = re.compile(r"-{4,}\s*MODULE\s+([A-Za-z0-9_]+)\s*-{4,}")
_TLA_DEF_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\s*\([^)]*\))?\s*==(.*)$")
_TLA_SECTION_RE = re.compile(
    r"^(?:EXTENDS|CONSTANTS?|VARIABLES?|ASSUME|ASSUMPTION|THEOREM|AXIOM|INSTANCE|LOCAL)\b"
)
_TLA_END_RE = re.compile(r"^={4,}\s*$")
_TLA_BLOCK_COMMENT_RE = re.compile(r"\(\*.*?\*\)", re.DOTALL)
_TLA_LINE_COMMENT_RE = re.compile(r"\\\*[^\n]*")
_CFG_WORD_RE = re.compile(r"\S+")
_CFG_CHECKED_KEYWORDS = frozenset({"INVARIANT", "INVARIANTS", "PROPERTY", "PROPERTIES"})
_CFG_DIRECTIVE_KEYWORDS = frozenset(
    {
        "SPECIFICATION",
        "INIT",
        "NEXT",
        "INVARIANT",
        "INVARIANTS",
        "PROPERTY",
        "PROPERTIES",
        "CONSTANT",
        "CONSTANTS",
        "CONSTRAINT",
        "CONSTRAINTS",
        "ACTION_CONSTRAINT",
        "ACTION_CONSTRAINTS",
        "SYMMETRY",
        "VIEW",
        "ALIAS",
        "POSTCONDITION",
        "CHECK_DEADLOCK",
        "TYPE",
    }
)


@dataclass(frozen=True)
class ElementDelta:
    """Added, modified, and removed qualified names for one SysML element category."""

    added: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.removed)


@dataclass(frozen=True)
class PlannedItem:
    """One `@Mage::Planned` entry attached to a model element."""

    qualified_name: str
    kind: ElementKind
    document: str
    target: str
    reason: str


@dataclass(frozen=True)
class PlannedDelta:
    """Added, modified, removed, and currently active `@Mage::Planned` items."""

    added: tuple[PlannedItem, ...] = ()
    modified: tuple[PlannedItem, ...] = ()
    removed: tuple[PlannedItem, ...] = ()
    current: tuple[PlannedItem, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.removed)


@dataclass(frozen=True)
class TlaPropertyDelta:
    """Added, modified, and removed TLA+ properties across `.tla` and `.cfg` files."""

    added: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.removed)


@dataclass(frozen=True)
class DraftDiff:
    """Pure structural, behavioral, requirement, verification, TLA+, and target-scope diff."""

    parts: ElementDelta
    ports: ElementDelta
    connections: ElementDelta
    actions: ElementDelta
    requirements: ElementDelta
    verification_cases: ElementDelta
    tla_properties: TlaPropertyDelta
    planned: PlannedDelta
    scope: DraftScope


def draft_diff(
    base_facts: ModelFacts,
    draft_facts: ModelFacts,
    *,
    base_texts: Sequence[SpecFile] | Mapping[str, str] = (),
    draft_texts: Sequence[SpecFile] | Mapping[str, str] = (),
    spec_diffs: TlaPropertyDelta | None = None,
) -> DraftDiff:
    """Compute a pure diff between `base_facts`/`base_texts` and `draft_facts`/`draft_texts`."""
    base_by_name = _index_elements(base_facts)
    draft_by_name = _index_elements(draft_facts)
    base_sigs = {name: _signature(name, base_facts, base_by_name) for name in base_by_name}
    draft_sigs = {name: _signature(name, draft_facts, draft_by_name) for name in draft_by_name}

    parts = _category_delta(
        _part_names(base_facts), _part_names(draft_facts), base_sigs, draft_sigs
    )
    ports = _category_delta(
        _port_names(base_facts), _port_names(draft_facts), base_sigs, draft_sigs
    )
    connections = _category_delta(
        _connection_names(base_facts), _connection_names(draft_facts), base_sigs, draft_sigs
    )
    actions = _category_delta(
        _action_names(base_facts), _action_names(draft_facts), base_sigs, draft_sigs
    )
    requirements = _category_delta(
        _requirement_names(base_facts), _requirement_names(draft_facts), base_sigs, draft_sigs
    )
    verification_cases = _category_delta(
        _verification_case_names(base_facts),
        _verification_case_names(draft_facts),
        base_sigs,
        draft_sigs,
    )

    planned = _planned_delta(base_facts, draft_facts)

    base_spec_map = _normalize_texts(base_texts)
    draft_spec_map = _normalize_texts(draft_texts)
    tla_properties = (
        spec_diffs if spec_diffs is not None else _tla_property_delta(base_spec_map, draft_spec_map)
    )

    scope = _compute_scope(
        base_facts=base_facts,
        draft_facts=draft_facts,
        base_by_name=base_by_name,
        draft_by_name=draft_by_name,
        base_sigs=base_sigs,
        draft_sigs=draft_sigs,
        planned=planned,
        tla_properties=tla_properties,
        base_spec_map=base_spec_map,
        draft_spec_map=draft_spec_map,
    )

    return DraftDiff(
        parts=parts,
        ports=ports,
        connections=connections,
        actions=actions,
        requirements=requirements,
        verification_cases=verification_cases,
        tla_properties=tla_properties,
        planned=planned,
        scope=scope,
    )


def _index_elements(facts: ModelFacts) -> dict[str, ModelElement]:
    return {e.qualified_name: e for e in facts.elements}


def _part_names(facts: ModelFacts) -> set[str]:
    return {e.qualified_name for e in facts.elements if e.kind in _PART_KINDS}


def _port_names(facts: ModelFacts) -> set[str]:
    return {e.qualified_name for e in facts.elements if e.kind in _PORT_KINDS}


def _connection_names(facts: ModelFacts) -> set[str]:
    names = {e.qualified_name for e in facts.elements if e.kind in _CONNECTION_KINDS}
    names.update(j.qualified_name for j in facts.joinings)
    return names


def _action_names(facts: ModelFacts) -> set[str]:
    names = {e.qualified_name for e in facts.elements if e.kind in _ACTION_KINDS}
    names.update(p.name for p in facts.performs)
    return names


def _requirement_names(facts: ModelFacts) -> set[str]:
    return {e.qualified_name for e in facts.elements if e.kind in _REQUIREMENT_KINDS}


def _verification_case_names(facts: ModelFacts) -> set[str]:
    names = {e.qualified_name for e in facts.elements if e.kind in _VERIFICATION_CASE_KINDS}
    names.update(c.qualified_name for c in facts.cases if c.kind == "verification")
    return names


def _category_delta(
    base_names: set[str],
    draft_names: set[str],
    base_sigs: Mapping[str, tuple[object, ...]],
    draft_sigs: Mapping[str, tuple[object, ...]],
) -> ElementDelta:
    added = tuple(sorted(draft_names - base_names))
    removed = tuple(sorted(base_names - draft_names))
    modified = tuple(
        sorted(
            name for name in base_names & draft_names if base_sigs.get(name) != draft_sigs.get(name)
        )
    )
    return ElementDelta(added=added, modified=modified, removed=removed)


def _signature(
    qname: str,
    facts: ModelFacts,
    elements_by_name: Mapping[str, ModelElement],
) -> tuple[object, ...]:
    """Canonical semantic fingerprint of `qname` in `facts` (ignoring `element_id`)."""
    el = elements_by_name.get(qname)
    el_sig = (
        (
            el.kind,
            el.document,
            el.doc,
            el.realizations,
            el.unassigned,
            el.sources,
            el.planned,
        )
        if el is not None
        else None
    )
    is_req = el is not None and el.kind in _REQUIREMENT_KINDS
    return (
        el_sig,
        tuple(sorted(r for r in facts.references if r[0] == qname)),
        tuple(d for d in facts.directed if d.owner == qname),
        tuple(p for p in facts.ports if p.port == qname),
        tuple(b for b in facts.binds if b.owner == qname),
        tuple(j for j in facts.joinings if j.qualified_name == qname),
        tuple(p for p in facts.performs if p.name == qname or p.performer == qname),
        tuple(s for s in facts.steps if s.action == qname),
        tuple(s for s in facts.successions if s.action == qname),
        tuple(a for a in facts.attributes if a.action == qname),
        tuple(c for c in facts.cases if c.qualified_name == qname),
        tuple(
            s
            for s in facts.satisfactions
            if (s.requirement == qname if is_req else s.by == qname) or s.owner == qname
        ),
        tuple(w for w in facts.way_ins if w.owner == qname),
        tuple(n for n in facts.not_ways_in if n.owner == qname),
        tuple(x for x in facts.exit_ties if x.owner == qname),
        tuple(x for x in facts.exits_not_modelled if x.owner == qname),
        tuple(c for c in facts.crossing_answers if c.owner == qname),
        tuple(s for s in facts.separations if s.owner == qname),
        tuple(n for n in facts.not_connected if n.owner == qname),
        tuple(s for s in facts.specifications if qname in s.about),
        tuple(m for m in facts.property_marks if m.owner == qname or qname in m.about),
        tuple(n for n in facts.not_specified if qname in n.about),
        tuple(n for n in facts.not_verifying if n.owner == qname),
        tuple(n for n in facts.not_use_cases if n.owner == qname),
        tuple(n for n in facts.no_requirements if n.owner == qname),
        tuple(d for d in facts.dependencies if d.qualified_name == qname or d.client == qname),
        tuple(i for i in facts.imports if i.owner == qname),
    )


def _all_names(facts: ModelFacts) -> set[str]:
    names = {e.qualified_name for e in facts.elements}
    names.update(j.qualified_name for j in facts.joinings)
    names.update(p.name for p in facts.performs)
    names.update(c.qualified_name for c in facts.cases)
    return names


def _planned_items_map(facts: ModelFacts) -> dict[tuple[str, str, int], PlannedItem]:
    items: dict[tuple[str, str, int], PlannedItem] = {}
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for element in facts.elements:
        for entry in element.planned:
            target = entry.target.strip()
            key_prefix = (element.qualified_name, target)
            idx = counts[key_prefix]
            counts[key_prefix] = idx + 1
            items[(element.qualified_name, target, idx)] = PlannedItem(
                qualified_name=element.qualified_name,
                kind=element.kind,
                document=element.document,
                target=target,
                reason=entry.reason.strip(),
            )
    return items


def _planned_delta(base_facts: ModelFacts, draft_facts: ModelFacts) -> PlannedDelta:
    base_items = _planned_items_map(base_facts)
    draft_items = _planned_items_map(draft_facts)
    added = tuple(
        sorted(
            (draft_items[k] for k in draft_items.keys() - base_items.keys()),
            key=_planned_sort_key,
        )
    )
    removed = tuple(
        sorted(
            (base_items[k] for k in base_items.keys() - draft_items.keys()),
            key=_planned_sort_key,
        )
    )
    modified = tuple(
        sorted(
            (
                draft_items[k]
                for k in base_items.keys() & draft_items.keys()
                if base_items[k] != draft_items[k]
            ),
            key=_planned_sort_key,
        )
    )
    current = tuple(sorted(draft_items.values(), key=_planned_sort_key))
    return PlannedDelta(added=added, modified=modified, removed=removed, current=current)


def _planned_sort_key(item: PlannedItem) -> tuple[str, str, str]:
    return (item.qualified_name, item.target, item.reason)


def _normalize_texts(texts: Sequence[SpecFile] | Mapping[str, str]) -> dict[str, str]:
    if isinstance(texts, Mapping):
        return {path: text for path, text in texts.items() if path.endswith((".tla", ".cfg"))}
    return {doc.path: doc.text for doc in texts if doc.path.endswith((".tla", ".cfg"))}


def _strip_tla_comments(text: str) -> str:
    without_blocks = _TLA_BLOCK_COMMENT_RE.sub(" ", text)
    return _TLA_LINE_COMMENT_RE.sub("", without_blocks)


def _tla_module_name(path: str, text: str) -> str:
    match = _MODULE_RE.search(text)
    if match is not None:
        return match.group(1)
    return PurePosixPath(path).stem


def _extract_tla_operators(text: str) -> dict[str, str]:
    """Extract normalized operator definition bodies from a `.tla` module."""
    cleaned = _strip_tla_comments(text)
    defs: dict[str, str] = {}
    current_name: str | None = None
    current_lines: list[str] = []
    for raw in cleaned.splitlines():
        stripped = raw.strip()
        if _TLA_END_RE.match(stripped):
            if current_name is not None:
                defs[current_name] = " ".join(current_lines).strip()
                current_name = None
                current_lines = []
            break
        header = _TLA_DEF_RE.match(raw) if not raw.startswith((" ", "\t")) else None
        if header is not None:
            if current_name is not None:
                defs[current_name] = " ".join(current_lines).strip()
            current_name = header.group(1)
            current_lines = [header.group(2).strip()]
        elif current_name is not None:
            if not raw.startswith((" ", "\t")) and _TLA_SECTION_RE.match(stripped):
                defs[current_name] = " ".join(current_lines).strip()
                current_name = None
                current_lines = []
            elif stripped:
                current_lines.append(stripped)
    if current_name is not None:
        defs[current_name] = " ".join(current_lines).strip()
    return defs


def _extract_cfg_checks(cfg_text: str) -> tuple[str, ...]:
    cleaned = _strip_tla_comments(cfg_text)
    names: list[str] = []
    seen: set[str] = set()
    collecting = False
    for token in _CFG_WORD_RE.findall(cleaned):
        if token in _CFG_DIRECTIVE_KEYWORDS:
            collecting = token in _CFG_CHECKED_KEYWORDS
        elif collecting and token not in seen and token != KEEPS_GENERATED:
            seen.add(token)
            names.append(token)
    return tuple(names)


@dataclass(frozen=True)
class _TlaModuleInfo:
    path: str
    folder: str
    module: str
    operators: Mapping[str, str]
    req_tags: Mapping[str, tuple[str, ...]]
    unstated_tags: Mapping[str, tuple[str, ...]]


def _extract_tla_properties(
    files: Mapping[str, str],
) -> dict[str, tuple[object, ...]]:
    modules: list[_TlaModuleInfo] = []
    cfgs: list[tuple[str, str, tuple[str, ...]]] = []
    for path, text in sorted(files.items()):
        if path.endswith(".tla"):
            module = _tla_module_name(path, text)
            tags = read_tags(text, path)
            modules.append(
                _TlaModuleInfo(
                    path=path,
                    folder=str(PurePosixPath(path).parent),
                    module=module,
                    operators=_extract_tla_operators(text),
                    req_tags={
                        op: tuple(t.text for t in ties) for op, ties in tags.requirement.items()
                    },
                    unstated_tags={
                        op: tuple(t.text for t in ties) for op, ties in tags.unstated.items()
                    },
                )
            )
        elif path.endswith(".cfg"):
            cfgs.append((path, str(PurePosixPath(path).parent), _extract_cfg_checks(text)))

    prop_cfgs: dict[tuple[str, str], list[str]] = defaultdict(list)
    for cfg_path, cfg_folder, prop_names in cfgs:
        cfg_stem = PurePosixPath(cfg_path).stem
        for prop_name in prop_names:
            owner_module = _resolve_cfg_property_module(prop_name, cfg_folder, cfg_stem, modules)
            prop_cfgs[(owner_module, prop_name)].append(cfg_path)

    by_module = {m.module: m for m in modules}
    props: dict[str, tuple[object, ...]] = {}
    for mod in modules:
        tagged = {*mod.req_tags.keys(), *mod.unstated_tags.keys()} - {KEEPS_GENERATED}
        for op_name in sorted(tagged):
            key = f"{mod.module}::{op_name}"
            props[key] = (
                mod.operators.get(op_name, ""),
                mod.req_tags.get(op_name, ()),
                mod.unstated_tags.get(op_name, ()),
                tuple(sorted(prop_cfgs.get((mod.module, op_name), ()))),
            )
    for (owner_module, prop_name), cfg_paths in sorted(prop_cfgs.items()):
        key = f"{owner_module}::{prop_name}"
        if key in props:
            continue
        mod = by_module.get(owner_module)
        props[key] = (
            mod.operators.get(prop_name, "") if mod is not None else "",
            mod.req_tags.get(prop_name, ()) if mod is not None else (),
            mod.unstated_tags.get(prop_name, ()) if mod is not None else (),
            tuple(sorted(cfg_paths)),
        )
    return props


def _resolve_cfg_property_module(
    prop_name: str,
    cfg_folder: str,
    cfg_stem: str,
    modules: Sequence[_TlaModuleInfo],
) -> str:
    same_folder = [m for m in modules if m.folder == cfg_folder]
    candidates = same_folder or list(modules)
    tagged = [m for m in candidates if prop_name in m.req_tags or prop_name in m.unstated_tags]
    if len(tagged) == 1:
        return tagged[0].module
    defining = [m for m in candidates if prop_name in m.operators]
    if len(defining) == 1:
        return defining[0].module
    stem_match = next(
        (
            m.module
            for m in candidates
            if cfg_stem == m.module or cfg_stem.startswith(f"{m.module}_")
        ),
        None,
    )
    if stem_match is not None:
        return stem_match
    return cfg_stem


def _tla_property_delta(
    base_files: Mapping[str, str], draft_files: Mapping[str, str]
) -> TlaPropertyDelta:
    base_props = _extract_tla_properties(base_files)
    draft_props = _extract_tla_properties(draft_files)
    return TlaPropertyDelta(
        added=tuple(sorted(draft_props.keys() - base_props.keys())),
        modified=tuple(
            sorted(
                key
                for key in base_props.keys() & draft_props.keys()
                if base_props[key] != draft_props[key]
            )
        ),
        removed=tuple(sorted(base_props.keys() - draft_props.keys())),
    )


def _compute_scope(
    *,
    base_facts: ModelFacts,
    draft_facts: ModelFacts,
    base_by_name: Mapping[str, ModelElement],
    draft_by_name: Mapping[str, ModelElement],
    base_sigs: Mapping[str, tuple[object, ...]],
    draft_sigs: Mapping[str, tuple[object, ...]],
    planned: PlannedDelta,
    tla_properties: TlaPropertyDelta,
    base_spec_map: Mapping[str, str],
    draft_spec_map: Mapping[str, str],
) -> DraftScope:
    added_targets: set[str] = {
        item.target for item in (*planned.added, *planned.modified) if item.target
    }
    modified_targets: set[str] = set()
    removed_targets: set[str] = set()
    touched_parts: set[str] = set()

    base_part_defs = _part_defs_index(base_facts)
    draft_part_defs = _part_defs_index(draft_facts)
    base_way_ins = _way_ins_by_owner(base_facts)
    draft_way_ins = _way_ins_by_owner(draft_facts)
    base_cases = {c.qualified_name: c for c in base_facts.cases}
    draft_cases = {c.qualified_name: c for c in draft_facts.cases}

    base_names = _all_names(base_facts)
    draft_names = _all_names(draft_facts)

    # 1. Adjusted elements (present in both base and draft, with semantic changes)
    for qname in base_names & draft_names:
        if base_sigs.get(qname) == draft_sigs.get(qname):
            continue
        el = draft_by_name.get(qname)
        base_el = base_by_name.get(qname)
        direct_targets = _direct_realizing_targets(
            qname,
            el=el,
            base_el=base_el,
            draft_way_ins=draft_way_ins,
            base_way_ins=base_way_ins,
        )
        if direct_targets:
            modified_targets.update(direct_targets)
        else:
            for owner_part in _owning_part_defs(qname, el, draft_facts, draft_part_defs):
                modified_targets.update(_clean_targets(draft_part_defs[owner_part].realizations))
        _record_touched_parts(qname, el, draft_facts, draft_part_defs, draft_cases, touched_parts)

    # 2. Added elements
    for qname in draft_names - base_names:
        el = draft_by_name.get(qname)
        _record_touched_parts(qname, el, draft_facts, draft_part_defs, draft_cases, touched_parts)
        if el is not None and el.planned:
            continue
        if qname in draft_part_defs:
            modified_targets.update(_clean_targets(draft_part_defs[qname].realizations))
            continue
        direct_targets = _direct_realizing_targets(
            qname,
            el=el,
            base_el=None,
            draft_way_ins=draft_way_ins,
            base_way_ins=base_way_ins,
        )
        if direct_targets:
            modified_targets.update(direct_targets)
        for owner_part in _owning_part_defs(qname, el, draft_facts, draft_part_defs):
            if owner_part in base_part_defs:
                modified_targets.update(_clean_targets(draft_part_defs[owner_part].realizations))

    # 3. Removed elements
    for qname in base_names - draft_names:
        base_el = base_by_name.get(qname)
        _record_touched_parts(qname, base_el, base_facts, base_part_defs, base_cases, touched_parts)
        direct_targets = _direct_realizing_targets(
            qname,
            el=None,
            base_el=base_el,
            draft_way_ins=draft_way_ins,
            base_way_ins=base_way_ins,
        )
        if direct_targets:
            removed_targets.update(direct_targets)
        for owner_part in _owning_part_defs(qname, base_el, base_facts, base_part_defs):
            if owner_part in draft_part_defs and owner_part != qname:
                modified_targets.update(_clean_targets(draft_part_defs[owner_part].realizations))
                touched_parts.add(owner_part)

    # 4. TLA+ property/spec file changes map to their owning parts
    _apply_tla_scope(
        tla_properties=tla_properties,
        base_spec_map=base_spec_map,
        draft_spec_map=draft_spec_map,
        draft_facts=draft_facts,
        draft_part_defs=draft_part_defs,
        modified_targets=modified_targets,
        touched_parts=touched_parts,
    )

    return DraftScope(
        added_targets=tuple(sorted(added_targets)),
        modified_targets=tuple(sorted(modified_targets)),
        removed_targets=tuple(sorted(removed_targets)),
        touched_parts=tuple(sorted(touched_parts)),
    )


def _part_defs_index(facts: ModelFacts) -> dict[str, ModelElement]:
    return {e.qualified_name: e for e in facts.elements if e.kind == "part def"}


def _way_ins_by_owner(facts: ModelFacts) -> dict[str, tuple[str, ...]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for tie in facts.way_ins:
        path = tie.path.strip()
        if path:
            grouped[tie.owner].append(path)
    return {owner: tuple(paths) for owner, paths in grouped.items()}


def _clean_targets(patterns: Iterable[str]) -> set[str]:
    return {p.strip() for p in patterns if p.strip()}


def _direct_realizing_targets(
    qname: str,
    *,
    el: ModelElement | None,
    base_el: ModelElement | None,
    draft_way_ins: Mapping[str, tuple[str, ...]],
    base_way_ins: Mapping[str, tuple[str, ...]],
) -> set[str]:
    targets: set[str] = set()
    if el is not None:
        targets.update(_clean_targets(el.realizations))
    if base_el is not None:
        targets.update(_clean_targets(base_el.realizations))
    targets.update(draft_way_ins.get(qname, ()))
    targets.update(base_way_ins.get(qname, ()))
    return targets


def _enclosing_part_def(qname: str, part_defs: Mapping[str, ModelElement]) -> str | None:
    matches = [part for part in part_defs if qname == part or qname.startswith(f"{part}::")]
    return max(matches, key=len) if matches else None


def _owning_part_defs(
    qname: str,
    el: ModelElement | None,
    facts: ModelFacts,
    part_defs: Mapping[str, ModelElement],
) -> tuple[str, ...]:
    if qname in part_defs:
        return (qname,)
    enclosing = _enclosing_part_def(qname, part_defs)
    if enclosing is not None:
        return (enclosing,)
    performers = sorted(
        {
            p.performer
            for p in facts.performs
            if (p.action == qname or p.name == qname) and p.performer in part_defs
        }
    )
    if performers:
        return tuple(performers)
    if el is not None:
        if el.kind == "verification def":
            return ()
        same_doc = sorted(p for p, part_el in part_defs.items() if part_el.document == el.document)
        if same_doc:
            stem = PurePosixPath(el.document).stem
            own_name = f"{stem}::{stem}"
            if own_name in same_doc:
                return (own_name,)
            return tuple(same_doc)
    return ()


def _record_touched_parts(
    qname: str,
    el: ModelElement | None,
    facts: ModelFacts,
    part_defs: Mapping[str, ModelElement],
    cases: Mapping[str, object],
    touched_parts: set[str],
) -> None:
    if qname in part_defs:
        touched_parts.add(qname)
        return
    owners = _owning_part_defs(qname, el, facts, part_defs)
    if owners:
        touched_parts.update(owners)
    case = cases.get(qname)
    subject = getattr(case, "subject", None)
    if isinstance(subject, str) and subject in part_defs:
        touched_parts.add(subject)


def _apply_tla_scope(
    *,
    tla_properties: TlaPropertyDelta,
    base_spec_map: Mapping[str, str],
    draft_spec_map: Mapping[str, str],
    draft_facts: ModelFacts,
    draft_part_defs: Mapping[str, ModelElement],
    modified_targets: set[str],
    touched_parts: set[str],
) -> None:
    changed_spec_paths = {
        path
        for path in base_spec_map.keys() | draft_spec_map.keys()
        if base_spec_map.get(path) != draft_spec_map.get(path)
    }
    changed_modules = {
        prop.split("::", 1)[0]
        for prop in (*tla_properties.added, *tla_properties.modified, *tla_properties.removed)
        if "::" in prop
    }
    if not changed_spec_paths and not changed_modules:
        return

    matched_parts: set[str] = set()
    for spec_mark in draft_facts.specifications:
        if spec_mark.path in changed_spec_paths or spec_mark.module in changed_modules:
            for target in spec_mark.about:
                if target in draft_part_defs:
                    matched_parts.add(target)

    part_by_short: dict[str, list[str]] = defaultdict(list)
    for qname in draft_part_defs:
        part_by_short[qname.rsplit("::", 1)[-1]].append(qname)

    for module in changed_modules:
        stem = module.removesuffix("Fill")
        for candidate in (stem, stem.removesuffix("Own")):
            matched_parts.update(part_by_short.get(candidate, ()))

    for path in changed_spec_paths:
        pure = PurePosixPath(path)
        stem = pure.stem.removesuffix("Fill")
        for candidate in (stem, stem.removesuffix("Own"), pure.parent.name):
            if candidate:
                matched_parts.update(part_by_short.get(candidate, ()))

    for part in matched_parts:
        touched_parts.add(part)
        modified_targets.update(_clean_targets(draft_part_defs[part].realizations))
