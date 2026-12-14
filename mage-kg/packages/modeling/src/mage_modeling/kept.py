"""What earlier passes published is kept: a turn whose `Turn.keeps` is set changes nothing the
run's last published version holds, and adds to the files that version had only elements of the
kinds it keeps, or an outside part in the system's context package. Pure: the facts in, problems
out."""

from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import replace

from mage_core.sysml import Case, ElementKind, ModelElement, ModelFacts

from mage_modeling.cases import system_of
from mage_modeling.library import MAGE_FILE
from mage_modeling.problems import Problem

_KEEP = (
    "This piece of work may not change what earlier passes published: put it back as it was, and "
    "add beside it what you need."
)


def kept_problems(
    published: ModelFacts,
    facts: ModelFacts,
    keeps: frozenset[ElementKind],
    model_files: Iterable[str],
    exempt_files: AbstractSet[str] = frozenset(),
    exempt_elements: AbstractSet[str] | None = None,
) -> list[Problem]:
    """`published-changed` for each element of `published` that is gone or changed (its kind,
    document, doc, realizations, unassigned patterns or sources; never its id), and, of an element
    still there, a connection or interface with other ends, a directed feature with another
    direction, kind or type, a port typed otherwise, and a case with another subject, actors or
    steps, a `verify` fewer or another objective (a case may gain a `verify`, and an objective
    where it had none). `addition-not-allowed` for each element added to a file `published` had
    whose kind is not in `keeps`, unless it is an outside part: a `part def` directly in
    `<System>Context`, or a `part` of `<System>Context::<System>Context`. An element of kind
    `other` is never refused: the tool names no kind for it. Elements and facts owned by
    `exempt_files` are excluded from `published` only, unless `exempt_elements` is given, in
    which case only the named elements and their nested facts are excluded. Each problem is at the
    element's qualified name, and `also` names its file."""
    if exempt_elements is not None:
        published = _without_exempt_elements(published, exempt_elements)
    elif exempt_files:
        published = _without_exempt_files(published, exempt_files)
    now = {e.qualified_name: e for e in facts.elements}
    before = {e.qualified_name: e for e in published.elements}
    found = [*_gone_or_changed(before, now)]
    found.extend(_changed_facts(published, facts, before, now))
    found.extend(_added(before, now, keeps, model_files))
    return sorted(found, key=lambda p: (p.code, p.where, p.message))


def as_published(published: ModelFacts | None, facts: ModelFacts, name: str) -> bool:
    """Whether the element `name` is as the run's last published version has it: there, and with
    the same element (its id aside: MAGE adds ids after a pass), directed features, steps,
    perform and port typing. Such an element is not the turn's to fix: a rule of what the
    specification's generator cannot follow judges only what the turn wrote or changed (rulings
    R30, R39). With no published version (`None`: the caller did not say, R34), nothing is."""
    if published is None:
        return False
    was, now = _about(published, name), _about(facts, name)
    return was == now and any(was)


def _about(facts: ModelFacts, name: str) -> tuple[object, ...]:
    """What the facts say of the element `name` and of what it owns directly, in a fixed
    order."""
    return (
        tuple(replace(e, element_id=None) for e in facts.elements if e.qualified_name == name),
        frozenset(d for d in facts.directed if d.owner == name),
        frozenset(s for s in facts.steps if s.action == name),
        tuple(p for p in facts.performs if p.name == name),
        tuple(t for t in facts.ports if t.port == name),
    )


def _gone_or_changed(
    before: Mapping[str, ModelElement], now: Mapping[str, ModelElement]
) -> list[Problem]:
    found: list[Problem] = []
    for name, old in before.items():
        new = now.get(name)
        if new is None:
            found.append(
                _changed(old, f"The {old.kind} {name} that an earlier pass published is gone")
            )
            continue
        what = [
            field
            for field, was, is_ in (
                ("kind", old.kind, new.kind),
                ("file", old.document, new.document),
                ("doc", old.doc, new.doc),
                ("realizations", old.realizations, new.realizations),
                ("unassigned patterns", old.unassigned, new.unassigned),
                ("sources", old.sources, new.sources),
            )
            if was != is_
        ]
        if what:
            found.append(
                _changed(
                    old,
                    f"The {old.kind} {name} that an earlier pass published has another "
                    f"{', '.join(what)}",
                )
            )
    return found


def _changed_facts(
    published: ModelFacts,
    facts: ModelFacts,
    before: Mapping[str, ModelElement],
    now: Mapping[str, ModelElement],
) -> list[Problem]:
    """The facts of an element still there that changed; an element gone is reported once, by
    `_gone_or_changed`."""
    found: list[Problem] = []
    joinings = {j.qualified_name: j for j in facts.joinings}
    for old in published.joinings:
        new = joinings.get(old.qualified_name)
        if new is not None and (new.ends, new.ports) != (old.ends, old.ports):
            found.append(
                _at(
                    old.qualified_name,
                    old.document,
                    f"The {old.kind} {old.qualified_name} that an earlier pass published joins "
                    "other ends",
                )
            )
    directed = {(d.owner, d.name): d for d in facts.directed}
    for old in published.directed:
        name = f"{old.owner}::{old.name}"
        if name in before and name not in now:
            continue
        if directed.get((old.owner, old.name)) != old:
            found.append(
                _at(
                    name,
                    _document(before, name, old.owner),
                    f"The directed feature {name} that an earlier pass published was "
                    f"`{old.direction} {old.kind} {old.name} : {_type(old.type, old.conjugated)}`",
                )
            )
    ports = {p.port: p for p in facts.ports}
    for old in published.ports:
        if old.port in before and old.port not in now:
            continue
        if ports.get(old.port) != old:
            found.append(
                _at(
                    old.port,
                    _document(before, old.port, old.port),
                    f"The port {old.port} that an earlier pass published was typed by "
                    f"{_type(old.definition, old.conjugated)}",
                )
            )
    cases = {c.qualified_name: c for c in facts.cases}
    for old in published.cases:
        new = cases.get(old.qualified_name)
        if new is not None and not _case_kept(old, new):
            found.append(
                _at(
                    old.qualified_name,
                    old.document,
                    f"The case {old.qualified_name} that an earlier pass published has another "
                    "subject, actors, steps or objective, or verifies less (it may only gain a "
                    "`verify`, and an objective where it had none)",
                )
            )
    return found


def _case_kept(old: Case, new: Case) -> bool:
    return (
        (new.kind, new.subject, new.actors, new.steps)
        == (old.kind, old.subject, old.actors, old.steps)
        and set(old.verifies) <= set(new.verifies)
        and (old.objective is None or new.objective == old.objective)
    )


def _added(
    before: Mapping[str, ModelElement],
    now: Mapping[str, ModelElement],
    keeps: frozenset[ElementKind],
    model_files: Iterable[str],
) -> list[Problem]:
    files = {e.document for e in before.values()} - {MAGE_FILE}
    system = system_of(model_files)
    context = None if system is None else f"{system}Context"
    may = [f"`{kind}`" for kind in sorted(keeps)]
    if context is not None:
        may.append(
            f"an outside part (a `part def` in {context}, or a `part` of {context}::{context})"
        )
    allowed = f"may add there only {', '.join(may)}" if may else "may add nothing there"
    found: list[Problem] = []
    for name, new in now.items():
        if name in before or new.document not in files or new.kind == "other":
            continue
        if new.kind in keeps or _outside_part(new, context):
            continue
        found.append(
            Problem(
                "addition-not-allowed",
                name,
                f"The {new.kind} {name} is added to {new.document}, a file an earlier pass "
                f"published: this piece of work {allowed}. Remove it, or write it where this "
                "piece of work may.",
                also=new.document,
            )
        )
    return found


def _outside_part(element: ModelElement, context: str | None) -> bool:
    if context is None:
        return False
    segments = element.qualified_name.split("::")
    if segments[0] != context:
        return False
    return (element.kind == "part def" and len(segments) == 2) or (
        element.kind == "part" and segments[:2] == [context, context] and len(segments) == 3
    )


def _changed(element: ModelElement, what: str) -> Problem:
    return _at(element.qualified_name, element.document, what)


def _at(name: str, document: str | None, what: str) -> Problem:
    return Problem("published-changed", name, f"{what}. {_KEEP}", also=document)


def _document(before: Mapping[str, ModelElement], name: str, owner: str) -> str | None:
    element = before.get(name) or before.get(owner)
    return None if element is None else element.document


def _without_exempt_elements(
    published: ModelFacts, exempt_elements: AbstractSet[str]
) -> ModelFacts:
    return replace(
        published,
        elements=tuple(e for e in published.elements if e.qualified_name not in exempt_elements),
        joinings=tuple(
            j
            for j in published.joinings
            if j.qualified_name not in exempt_elements
            and not _any_ancestor_in(j.owner, exempt_elements)
        ),
        directed=tuple(
            d
            for d in published.directed
            if not _any_ancestor_in(f"{d.owner}::{d.name}", exempt_elements)
            and not _any_ancestor_in(d.owner, exempt_elements)
        ),
        ports=tuple(p for p in published.ports if not _any_ancestor_in(p.port, exempt_elements)),
        cases=tuple(c for c in published.cases if c.qualified_name not in exempt_elements),
    )


def _any_ancestor_in(name: str, exempt_elements: AbstractSet[str]) -> bool:
    current = name
    while current:
        if current in exempt_elements:
            return True
        current, sep, _ = current.rpartition("::")
        if not sep:
            break
    return False


def _without_exempt_files(published: ModelFacts, exempt_files: AbstractSet[str]) -> ModelFacts:
    docs = {e.qualified_name: e.document for e in published.elements}
    return replace(
        published,
        elements=tuple(e for e in published.elements if e.document not in exempt_files),
        joinings=tuple(j for j in published.joinings if j.document not in exempt_files),
        directed=tuple(
            d
            for d in published.directed
            if _document_of(docs, f"{d.owner}::{d.name}", d.owner) not in exempt_files
        ),
        ports=tuple(
            p for p in published.ports if _document_of(docs, p.port, p.port) not in exempt_files
        ),
        cases=tuple(c for c in published.cases if c.document not in exempt_files),
    )


def _document_of(docs: Mapping[str, str], name: str, owner: str) -> str | None:
    for candidate in (name, owner):
        current = candidate
        while current:
            if (doc := docs.get(current)) is not None:
                return doc
            current, sep, _ = current.rpartition("::")
            if not sep:
                break
    return None


def _type(name: str | None, conjugated: bool) -> str:
    return f"{'~' if conjugated else ''}{name or '(untyped)'}"
