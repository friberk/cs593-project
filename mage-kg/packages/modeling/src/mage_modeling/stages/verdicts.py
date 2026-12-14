"""The verdicts stage (plan "Taming the turns", group 4, g4.18; rulings R31): no agent. After the
specification pass, code writes into the model what the parts' specifications say, so that no
agent ever writes SysML for a specification.

`verdicts_documents` writes `<System>/Specifications.sysml` (`package <System>Specifications`,
every name in full):
- for each specified part, a `verification def <N>Specification` with its
  `@Mage::Specification`, the `analyze` verification method, the part as its subject, and an
  objective that verifies each requirement its properties state; beside it a
  `@Mage::Specification` about the ways in the module covers (a composition: those of its
  specified leaves), a `@Mage::Verdict` for each verdict of its runs, a `@Mage::Property` about
  each requirement a property states, and, for each property no document states, a
  `requirement def <N><Property>` marked by `@Mage::Property` with its reason, and its usage;
- a `@Mage::NotSpecified` with its reason for each part that is not specified: one whose agent
  wrote `@nothing` (the agent's reason), and each leaf or composition the generator does not
  follow (the generator's reason, rulings R30 and R32); and, from the specification pass on,
  each part that performs a way in no attached specification covers and that is stated by none
  of these (what the specification pass left: a module that could not be read, a `@nothing`
  with no reason, or no specification written), since a computed pass has no agent to send
  back. A part that performs nothing and has no pieces needs no statement, and gets none.

So after this pass `spec-missing` cannot fire when specifications are given. It also writes
`<System>/Specifications.trace.json` (the trace, `specs.trace`) and, for each violated verdict,
its counterexample as `[{action, state}]` in `<dir>/<N>.<config>.trace.json`. The same model and
specifications give the same files. No IO.

The requirement a property states is named by its **usage**, in the tags (`@requirement`), in
`verify` and in the findings alike (`specification_findings`)."""

import json
import posixpath
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from mage_core.specs import SpecFile
from mage_core.sysml import ModelFacts, SysmlDocument

from mage_modeling.cases import system_of
from mage_modeling.findings import ExitNotModelled
from mage_modeling.names import safe_name
from mage_modeling.recipe import Stage
from mage_modeling.specs import PartSpec, SpecInputs
from mage_modeling.specs.checked import (
    left_out_parts,
    part_tags,
    spec_verdicts,
    tags_by_part,
    unspecified,
)
from mage_modeling.specs.compose import leaves_under, own_parts
from mage_modeling.specs.holds import crossings
from mage_modeling.specs.layout import FILL
from mage_modeling.specs.names import own_module, short_name
from mage_modeling.specs.obligations import inexpressible_tests
from mage_modeling.specs.owed_exits import fill_exits_not_modelled
from mage_modeling.specs.skeleton import free_guards
from mage_modeling.specs.tags import SpecTags, read_tags
from mage_modeling.specs.trace import build_trace, trace_json
from mage_modeling.specs.verdicts import Verdict

SPECIFICATIONS_FILE = "Specifications.sysml"
TRACE_FILE = "Specifications.trace.json"
_SUFFIX = ".sysml"
_METHOD = (
    "@VerificationCases::VerificationMethod"
    " { kind = VerificationCases::VerificationMethodKind::analyze; }"
)


@dataclass(frozen=True)
class SpecificationFindings:
    """What `mage_modeling.findings.findings` is given of the specifications: every verdict, the
    requirement usage each stated property states by `(module, property)`, and each part that is
    not specified with its reason, as `(definition, reason)`."""

    verdicts: tuple[Verdict, ...]
    stated: Mapping[tuple[str, str], str]
    not_specified: tuple[tuple[str, str], ...]
    not_expressible: tuple[str, ...] = ()
    # the tests whose assertion a Fill says its specification cannot express
    # (`obligations.inexpressible_tests`)
    exits_not_modelled: tuple[ExitNotModelled, ...] = ()
    # the exits of ways in the Fills state they leave out, which the findings list


@dataclass(frozen=True)
class _Unstated:
    """A requirement no document states, kept in the model: its definition and its usage, by
    their names in the specifications' package."""

    definition: str
    usage: str
    module: str
    operator: str
    reason: str
    says: str


@dataclass(frozen=True)
class _Specified:
    definition: str
    spec: PartSpec
    folder: str
    fill_tags: SpecTags  # the agent's file's own
    tags: SpecTags  # every file of the part's, as the checks read them

    @property
    def module(self) -> str:
        return self.spec.module

    @property
    def case(self) -> str:
        return f"{self.module}Specification"

    @property
    def path(self) -> str:
        wanted = f"{self.module}.tla"
        found = (f.path for f in self.spec.files if posixpath.basename(f.path) == wanted)
        return next(found, posixpath.join(self.folder, wanted))

    def config(self, name: str) -> str:
        return posixpath.join(self.folder, f"{name}.cfg")


@dataclass(frozen=True)
class _Attachment:
    system: str
    specified: tuple[_Specified, ...]
    not_specified: Mapping[str, str]  # definition -> reason


def verdicts_documents(
    facts: ModelFacts, documents: Sequence[SysmlDocument], specs: SpecInputs | None = None
) -> tuple[SysmlDocument, ...]:
    """The files of the attachment (see the module's docstring); none for a model with nothing
    to attach."""
    attachment = _attach(facts, documents, specs)
    if attachment is None or not (attachment.specified or attachment.not_specified):
        return ()
    system = attachment.system
    package = f"{system}Specifications"
    written = [
        SysmlDocument(
            f"{system}/{SPECIFICATIONS_FILE}", _attachment_text(attachment, facts, package)
        )
    ]
    if attachment.specified and specs is not None:
        written.append(SysmlDocument(f"{system}/{TRACE_FILE}", _trace(attachment, facts, specs)))
    for one in attachment.specified:
        written.extend(_counterexamples(one))
    return tuple(written)


def specification_findings(
    facts: ModelFacts, documents: Sequence[SysmlDocument], specs: SpecInputs | None
) -> SpecificationFindings:
    """What the findings are given of the specifications, from what this pass writes: the
    caller passes `verdicts`, `stated`, `not_specified` and `not_expressible` on to
    `findings.findings`."""
    attachment = _attach(facts, documents, specs)
    if attachment is None:
        return SpecificationFindings((), {}, ())
    usages = _requirement_usages(facts)
    stated: dict[tuple[str, str], str] = {}
    verdicts: list[Verdict] = []
    for one in attachment.specified:
        verdicts.extend(spec_verdicts(one.spec))
        for operator in _properties(one):
            found = _stated(one.tags, operator, usages)
            if found:
                stated[(one.module, operator)] = found[0]
    files = [f for one in attachment.specified for f in one.spec.files]
    return SpecificationFindings(
        tuple(verdicts),
        stated,
        tuple(sorted(attachment.not_specified.items())),
        inexpressible_tests(files),
        fill_exits_not_modelled(f for spec in (specs.parts if specs else ()) for f in spec.files),
    )


VERDICTS = Stage(
    "verdicts",
    needs=frozenset({"specification"}),
    gives=frozenset({"verdicts"}),
    before=None,
    after=None,
    compute=verdicts_documents,
)


# --- what is specified, and what is not ---------------------------------------------------------


def _attach(
    facts: ModelFacts, documents: Sequence[SysmlDocument], specs: SpecInputs | None
) -> _Attachment | None:
    system = system_of(d.path for d in documents if d.path.endswith(_SUFFIX))
    if system is None:
        return None
    parts = {e.qualified_name: e for e in facts.elements if e.kind == "part def"}
    needs_a_word = {d for d in parts if _performs(facts, d) or _has_pieces(facts, d)}
    reasons: dict[str, list[str]] = {}
    for where, reason in unspecified(facts, specs):  # the generator's, for every part definition
        if where in needs_a_word:
            reasons.setdefault(where, []).append(reason)
    not_specified = {where: " ".join(dict.fromkeys(why)) for where, why in reasons.items()}
    # a composition that leaves out an action its part performs is still specified, from its
    # leaves: only the action is not (rulings R40)
    left_out = set(left_out_parts(facts))
    blocked = {
        where for where, why in reasons.items() if any((where, r) not in left_out for r in why)
    }
    specified: list[_Specified] = []
    left: dict[str, str] = {}  # why a part's specification is not attached, where it is known
    for spec in sorted(specs.parts if specs else (), key=_fill_path):
        fill = _fill_path(spec)
        folder = posixpath.dirname(fill)
        definition = spec.part  # the model's definition, as `checked.spec_parts` names it
        if definition not in parts or definition in blocked:
            continue
        text = next((f.text for f in spec.files if f.path == fill), "")
        fill_tags = read_tags(text, fill)
        if fill_tags.nothing is not None:
            if definition in needs_a_word and fill_tags.nothing.strip():
                said = not_specified.get(definition)
                not_specified[definition] = (
                    fill_tags.nothing if said is None else f"{fill_tags.nothing} {said}"
                )
            else:
                left.setdefault(definition, f"{spec.module}'s Fill says @nothing with no reason")
            continue
        if spec.reading is None:  # the specification pass refuses an unreadable module
            left.setdefault(definition, f"{spec.module} could not be read")
            continue
        specified.append(_Specified(definition, spec, folder, fill_tags, part_tags(spec)))
    specified.sort(key=lambda one: one.definition)
    if specs is not None:  # from the specification pass on (rulings R34)
        not_specified |= _unaccounted(facts, parts, specified, not_specified, left)
    return _Attachment(system, tuple(specified), not_specified)


def _unaccounted(
    facts: ModelFacts,
    parts: Iterable[str],
    specified: Sequence[_Specified],
    not_specified: Mapping[str, str],
    left: Mapping[str, str],
) -> dict[str, str]:
    """Each part that performs a way in no specification attached here covers and that is not
    stated yet, with why it has none (`left`, by definition, or no specification of it written).
    A computed pass cannot send the specification pass back, so it states what that pass left
    and never leaves a way in with no word (`spec-missing`)."""
    covered = {way for one in specified for way in _covered(one, specified, facts)}
    found: dict[str, str] = {}
    for definition in sorted(parts):
        ways = set(_ways_in(facts, definition))
        if not ways or ways <= covered or definition in not_specified:
            continue
        why = left.get(definition, "no specification of it was written in the specification pass")
        found[definition] = f"{definition} has no specification MAGE could attach: {why}."
    return found


def _fill_path(spec: PartSpec) -> str:
    wanted = f"{spec.module}{FILL}"
    return next((f.path for f in spec.files if posixpath.basename(f.path) == wanted), wanted)


def _performs(facts: ModelFacts, definition: str) -> bool:
    return any(p.performer == definition for p in facts.performs)


def _has_pieces(facts: ModelFacts, definition: str) -> bool:
    return leaves_under(definition, facts) != (definition,)


def _ways_in(facts: ModelFacts, definition: str) -> list[str]:
    return sorted({p.action for p in facts.performs if p.performer == definition and p.action})


def _covered(one: _Specified, specified: Sequence[_Specified], facts: ModelFacts) -> list[str]:
    """The ways in the module covers: a leaf's own, those of a part with pieces' own module (its
    own actions, rulings R40), or those of a composition's specified leaves and specified own
    modules."""
    if not _has_pieces(facts, one.definition) or one.module == own_module(one.definition):
        return _ways_in(facts, one.definition)
    modules = {(other.definition, other.module) for other in specified}
    held = [
        leaf for leaf in leaves_under(one.definition, facts) if (leaf, short_name(leaf)) in modules
    ] + [own for own in own_parts(one.definition, facts) if (own, own_module(own)) in modules]
    return sorted({way for part in held for way in _ways_in(facts, part)})


# --- properties ---------------------------------------------------------------------------------


def _requirement_usages(facts: ModelFacts) -> frozenset[str]:
    return frozenset(e.qualified_name for e in facts.elements if e.kind == "requirement")


def _properties(one: _Specified) -> list[str]:
    """The properties the part's tags state, of the operators its module defines."""
    reading = one.spec.reading
    defined: set[str] = {op.name for op in reading.operators} if reading is not None else set()
    return sorted(n for n in {*one.tags.requirement, *one.tags.unstated} if n in defined)


def _stated(tags: SpecTags, operator: str, usages: frozenset[str]) -> list[str]:
    return list(
        dict.fromkeys(t.text for t in tags.requirement.get(operator, ()) if t.text in usages)
    )


def _unstated(
    one: _Specified, operator: str, specified: Sequence[_Specified], package: str
) -> _Unstated:
    """The requirement an unstated property is kept as: the part's own, or, for a leaf's
    property a composition states again (`<Leaf>_<P>`), the leaf's."""
    for leaf in specified:
        prefix = f"{leaf.module}_"
        if leaf is not one and operator.startswith(prefix):
            own = operator.removeprefix(prefix)
            if own in leaf.fill_tags.unstated:
                return _own_unstated(leaf, own, package)
    return _own_unstated(one, operator, package)


def _own_unstated(one: _Specified, operator: str, package: str) -> _Unstated:
    name = f"{one.module}{operator[:1].upper()}{operator[1:]}"
    reason = _first(one.tags.unstated.get(operator, ()))
    says = _first(one.tags.says.get(operator, ())) or reason
    return _Unstated(
        f"{package}::{name}",
        f"{package}::{name[:1].lower()}{name[1:]}",
        one.module,
        operator,
        reason,
        says,
    )


def _first(tagged: Iterable[object]) -> str:
    for tie in tagged:
        return str(getattr(tie, "text", "")).strip().strip('"').strip()
    return ""


# --- the text -----------------------------------------------------------------------------------


def _attachment_text(attachment: _Attachment, facts: ModelFacts, package: str) -> str:
    usages = _requirement_usages(facts)
    blocks: list[str] = []
    for one in attachment.specified:
        blocks.append(_part_text(one, attachment.specified, facts, usages, package))
    statements = [
        f"    @Mage::NotSpecified about {definition} {{ reason = {_string(reason)}; }}"
        for definition, reason in sorted(attachment.not_specified.items())
    ]
    if statements:
        blocks.append("\n".join(statements))
    return f"package {package} {{\n" + "\n\n".join(blocks) + "\n}\n"


def _part_text(
    one: _Specified,
    specified: Sequence[_Specified],
    facts: ModelFacts,
    usages: frozenset[str],
    package: str,
) -> str:
    base = one.config(one.module)
    mark = (
        f"{{ path = {_string(one.path)}; module = {_string(one.module)};"
        f" config = {_string(base)}; }}"
    )
    stated: list[tuple[str, str]] = []  # (requirement usage, operator)
    unstated: dict[str, _Unstated] = {}
    for operator in _properties(one):
        found = _stated(one.tags, operator, usages)
        if found:
            stated.extend((usage, operator) for usage in found)
        elif operator in one.tags.unstated:
            kept = _unstated(one, operator, specified, package)
            unstated.setdefault(kept.definition, kept)
    verified = sorted({*(usage for usage, _ in stated), *(u.usage for u in unstated.values())})
    lines = [
        f"    verification def {one.case} {{",
        f"        doc /* {_doc(_purpose(one, facts))} */",
        f"        @Mage::Specification {mark}",
        f"        {_METHOD}",
        f"        subject {_lower(_short(one.definition))} : {one.definition};",
    ]
    if verified:
        lines += [
            "        objective {",
            *(f"            verify {u};" for u in verified),
            "        }",
        ]
    lines.append("    }")
    covered = _covered(one, specified, facts)
    if covered:
        lines.append(f"    @Mage::Specification about {', '.join(covered)} {mark}")
    for verdict in spec_verdicts(one.spec):
        lines.append(_verdict_text(one, verdict))
    for usage, operator in sorted(stated):
        lines.append(
            f"    @Mage::Property about {usage} {{ module = {_string(one.module)};"
            f" operator = {_string(operator)}; }}"
        )
    for kept in sorted(unstated.values(), key=lambda u: u.definition):
        if kept.module != one.module:
            continue  # a leaf's own requirement: written with the leaf
        lines += [
            f"    requirement def {_short(kept.definition)} {{",
            f"        doc /* {_doc(kept.says)} */",
            f"        @Mage::Property {{ module = {_string(kept.module)};"
            f" operator = {_string(kept.operator)}; unstated = {_string(kept.reason)}; }}",
            "    }",
            f"    requirement {_short(kept.usage)} : {_short(kept.definition)};",
        ]
    return "\n".join(lines)


def _purpose(one: _Specified, facts: ModelFacts) -> str:
    """What the case is, and, for a leaf's module or a part's own, the guards of its generated
    actions it leaves a free choice: what "holds" did not constrain."""
    said = (
        f"The specification of {one.definition} in TLA+, {one.path}, checked by TLC under each "
        "of its configurations."
    )
    if _has_pieces(facts, one.definition) and one.module != own_module(one.definition):
        return said  # a composition: each leaf's case says its own
    free = [
        f"{f.source} to {f.target} ({f.text or 'the guard is not read'})"
        for f in free_guards(one.definition, facts)
    ]
    if not free:
        return said
    return (
        f"{said} The guards it leaves a free choice, so that a run may take the way whatever the "
        f"condition: {'; '.join(free)}."
    )


def _verdict_text(one: _Specified, verdict: Verdict) -> str:
    trace = _trace_path(one, verdict) if verdict.result == "violated" else ""
    return (
        f"    @Mage::Verdict about {one.case} {{ config = {_string(one.config(verdict.config))};"
        f" result = {_string(verdict.result)}; property = {_string(verdict.property)};"
        f" states = {verdict.states}; trace = {_string(trace)};"
        f" assumptions = {_string('; '.join(verdict.assumptions))};"
        f"{'' if verdict.deadline is None else f' deadline = {verdict.deadline!r};'} }}"
    )


def _trace_path(one: _Specified, verdict: Verdict) -> str:
    return posixpath.join(one.folder, f"{one.module}.{verdict.config}.trace.json")


def _counterexamples(one: _Specified) -> list[SpecFile]:
    written: dict[str, SpecFile] = {}
    for verdict in spec_verdicts(one.spec):
        if verdict.result != "violated":
            continue
        steps = [{"action": s.action, "state": dict(s.state)} for s in verdict.trace]
        path = _trace_path(one, verdict)
        written.setdefault(path, SysmlDocument(path, _json(steps)))
    return list(written.values())


def _trace(attachment: _Attachment, facts: ModelFacts, specs: SpecInputs) -> str:
    kept = {one.spec.part for one in attachment.specified}
    parts = tuple(spec for spec in specs.parts if spec.part in kept)
    given = SpecInputs(parts, specs.graph, specs.texts, specs.generated, specs.test_reach)
    tags = tags_by_part(parts)
    trace = build_trace(
        given, tags, facts, crossings(given, tags, facts), tests=frozenset(specs.test_reach)
    )
    return trace_json(trace)


def _json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _string(text: str) -> str:
    """A SysML string literal of `text`, on one line."""
    flat = " ".join(text.split())
    return '"' + flat.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _doc(text: str) -> str:
    return " ".join(text.split()).replace("*/", "* /")


def _short(qualified: str) -> str:
    return qualified.rsplit("::", 1)[-1]


def _lower(name: str) -> str:
    return safe_name(name[:1].lower() + name[1:])
