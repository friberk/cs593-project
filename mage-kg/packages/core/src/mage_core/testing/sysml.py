"""Test support for the `SysmlTool` port: an in-memory fake and the contract every tool meets.

Each adapter's tests subclass `SysmlToolContract` as `Test<Adapter>Contract` and override the `tool`
fixture. The contract's model is a small bookshop: a system file `Bookshop.sysml`, a part file
`Bookshop/Payments.sysml` and MAGE's library `Mage.sysml`; `ties()` is a model of four parts for
what a model ties, `step_5()` one of the requirements, cases and views of steps 5 and 6, and
`step_6()` the same with its views as MAGE's views generator writes them.

`FakeSysmlTool` reads, with regular expressions, the shapes of the toy models that MAGE's own tests
use (see its docstring), so that a derivation's tests need no helper process. A shape it cannot
read is a problem that names it, never a silent pass.
"""

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, cast

import pytest

from mage_core import sysml as view_data
from mage_core.sysml import (
    UNCONVERTED,
    UNNAMED_AT_THE_TOP,
    ActionAttribute,
    AddBind,
    AddConnection,
    AddPackage,
    AddPart,
    AddPartDef,
    AddPerform,
    AddPort,
    AddRequirement,
    AddSatisfy,
    AddVerify,
    Bind,
    Case,
    CrossingAnswer,
    DependencyTie,
    DirectedFeature,
    ElementKind,
    ExitLeftOut,
    ExitTie,
    Import,
    Joining,
    ModelEdit,
    ModelElement,
    ModelFacts,
    NoRequirements,
    NotAUseCase,
    NotAWayIn,
    NotConnected,
    NotSpecified,
    NotVerifying,
    Perform,
    Planned,
    PortTyping,
    PropertyMark,
    Satisfaction,
    Separation,
    Source,
    SpecificationMark,
    SysmlDocument,
    SysmlInvalid,
    SysmlProblem,
    SysmlTool,
    TopMember,
    WayInTie,
    repeated_name,
)

_STANDARD_LIBRARIES = frozenset(
    {
        "ScalarValues",
        "ISQ",
        "SI",
        "Views",
        "StandardViewDefinitions",
        "SysML",
        "OpenSysMLRenderings",
    }
)
"""The standard library packages the fake knows: a name below them always resolves."""

_PARTS_FILTER = "(@SysML::PartDefinition or @SysML::PartUsage) and not @SysML::ConnectionUsage"
"""The one `filter` the fake reads: the views generator's, of the parts and nothing else."""
_FILTERED = frozenset({"part def", "part", "actor", "stakeholder"})
"""What `_PARTS_FILTER` keeps: part definitions and part usages (an actor and a stakeholder are
part usages); a connection usage is one too, and the filter leaves it out."""
_RENDERINGS = {
    "Views::asTreeDiagram": "tree",
    "Views::asInterconnectionDiagram": "interconnection",
    "Views::asElementTable": "table",
}
_RENDERED_BY_DEFINITION = {
    "StandardViewDefinitions::ActionFlowView": "action",
    "OpenSysMLRenderings::CaseView": "case",
}
"""The kind of a view with no `render`, by the definition that types it."""

_IDENTITY = "IdentityMetadata::"
"""OpenSysML's identity metadata: read as ids, never as a reference or a library used."""

_ELEMENT_ID = "IdentityMetadata::ElementId"
_PROJECT_REF = "IdentityMetadata::ProjectRef"
_REALIZATION = "Mage::Realization"
_UNASSIGNED = "Mage::Unassigned"
_PLANNED = "Mage::Planned"
_NOT_CONNECTED = "Mage::NotConnected"
_NOT_IN_GRAPH = "Mage::NotInGraph"
_SOURCE = "Mage::Source"
_NOT_VERIFYING = "Mage::NotVerifying"
_CROSSING = "Mage::Crossing"
_SEPARATE = "Mage::Separate"
_WAY_IN = "Mage::WayIn"
_NOT_A_WAY_IN = "Mage::NotAWayIn"
_EXIT = "Mage::Exit"
_EXIT_NOT_MODELLED = "Mage::ExitNotModelled"
_NOT_A_USE_CASE = "Mage::NotAUseCase"
_SPECIFICATION = "Mage::Specification"
_PROPERTY = "Mage::Property"
_NOT_SPECIFIED = "Mage::NotSpecified"
_NO_REQUIREMENTS = "Mage::NoRequirements"

_TOKEN = re.compile(
    r"""
      \s+
    | //[^\n]*
    | doc\s*/\*(?P<doc>.*?)\*/
    | @(?P<meta>[\w:]+)
      (?:\s+about\s+(?P<about>[\w:]+(?:\s*,\s*[\w:]+)*))?
      \s*\{(?P<features>(?:\s*\w+\s*=\s*(?:"(?:[^"\\]|\\.)*"|-?\d+)\s*;)*)\s*\}
    | (?P<visibility>(?:private|public|protected)\s+)?
      import\s+(?P<imported>[\w:]+?)(?P<all>::\*\*?)?\s*;
    | alias\s+(?P<alias>\w+)\s+for\s+(?P<target>[\w:]+)\s*;
    | (?:binding\s+(?:\w+\s+)?)?
      bind\s+(?P<bound>\w+(?:\.\w+)*)\s*=\s*(?P<bound_to>\w+(?:\.\w+)*)\s*;
    | perform\s+action\s+(?P<perform>\w+)(?:\s*:\s*(?P<performed>[\w:]+))?\s*
      (?:;|\{(?P<assigned>(?:\s*(?:inout|in|out)\s+port\s+\w+(?:\s*=\s*[\w:]+)?\s*;)*)\s*\})
    | (?P<objective>objective)\s*\{
    | verify\s+(?:requirement\s+\w+\s*:\s*(?P<verified_type>[\w:]+)|(?P<verified>[\w:]+))\s*;
    | satisfy\s+
      (?:requirement\s+(?P<satisfying>\w+)\s*:\s*(?P<satisfied_type>[\w:]+)|(?P<satisfied>[\w:]+))
      (?:\s+by\s+(?P<by>[\w:]+))?\s*;
    | expose\s+(?P<exposed>[\w:]+?)(?P<depth>::\*\*?)?\s*;
    | filter\s+(?P<filter>[^;]*?)\s*;
    | render\s+(?P<rendering>[\w:]+)\s*;
    | end\s+(?P<end>\w+)\s*::>\s*(?P<chain>\w+(?:\.\w+)*)\s*;
    | dependency\s+(?P<dependency>\w+)
      \s+from\s+(?P<clients>[\w:]+(?:\s*,\s*[\w:]+)*)
      \s+to\s+(?P<suppliers>[\w:]+(?:\s*,\s*[\w:]+)*)\s*;
    | (?:(?P<direction>inout|in|out|end)\s+)?(?P<library>library\s+)?
      (?P<keyword>package
        |(?:part|port|item|attribute|enum|interface|metadata|action|requirement|verification
          |use\s+case|concern|viewpoint|view)\s+def
        |part|port|item|attribute|interface|connection|requirement|verification|view|action
        |actor|stakeholder|subject)
      \s+(?P<name>\w+)
      (?:\s*:>\s*(?P<general>[\w:]+))?
      (?:\s*:\s*(?P<conjugated>~)?(?P<type>[\w:]+))?
      (?:\s+connect\s+(?P<one>\w+(?:\.\w+)*)\s+to\s+(?P<other>\w+(?:\.\w+)*))?
      \s*(?P<opens>[{;])
    | (?P<close>\})
    """,
    re.VERBOSE | re.DOTALL,
)
_FEATURE = re.compile(r'(\w+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|(-?\d+))')
_ESCAPED = re.compile(r"\\(.)")


def _features(written: str) -> tuple[tuple[str, str], ...]:
    """A metadata usage's features, a string's escapes read (`\\"` is `"`), a number as written."""
    return tuple(
        (name, number or _ESCAPED.sub(r"\1", text))
        for name, text, number in _FEATURE.findall(written)
    )


_JOINING_KINDS: dict[str, Literal["connection", "interface"]] = {
    "connection": "connection",
    "interface": "interface",
}

_KINDS: dict[str, ElementKind] = {
    "package": "package",
    "part def": "part def",
    "part": "part",
    "port def": "port def",
    "port": "port",
    "item def": "item def",
    "attribute def": "attribute def",
    "enum def": "enum def",
    "interface def": "interface def",
    "interface": "interface",
    "connection": "connection",
    "dependency": "dependency",
    "action def": "action def",
    "requirement def": "requirement def",
    "requirement": "requirement",
    "verification def": "verification def",
    "use case def": "use case def",
    "concern def": "concern def",
    "viewpoint def": "viewpoint def",
    "view def": "view def",
    "view": "view",
    "attribute": "attribute",
    "item": "item",
    "action": "action",
    "subject": "reference",
    "actor": "part",  # an actor and a stakeholder are part usages
    "stakeholder": "part",
}
_IDENTIFIED_USAGES = frozenset({"part", "port", "interface", "connection", "actor", "stakeholder"})
_CASE_KINDS: dict[str, Literal["verification", "use case"]] = {
    "verification def": "verification",
    "use case def": "use case",
}


@dataclass
class _Reference:
    name: str
    scope: list[_Frame]  # innermost first
    document: str
    line: int
    metadata_of: _Element | None = None
    features: tuple[tuple[str, str], ...] = ()  # a metadata usage's (feature, value)s
    about: tuple[str, ...] = ()  # the names a metadata usage names after `about`, as written
    resolved: str | None = None  # set once every name is declared

    def value(self, feature: str) -> str:
        """The value of `feature`, or "" when it is not given."""
        return next((v for f, v in self.features if f == feature), "")


@dataclass
class _Requirement:
    """The requirement a `satisfy` or a `verify` names: a requirement usage (`noDoubleCharge`),
    or, `typed`, the definition that types the usage it declares (`requirement x : R`)."""

    reference: _Reference
    typed: bool


@dataclass
class _Satisfy:
    requirement: _Requirement
    by: _Reference | None  # None: the element it is written in satisfies
    owner: _Element


@dataclass
class _Element:
    qualified_name: str
    keyword: str
    document: str
    line: int
    library: bool
    indent: str
    opens: int  # the offset of its `{` or `;`
    braced: bool
    direction: Literal["in", "out", "inout"] | None = None  # `in`, `out` or `inout`
    owner: _Element | None = None  # the element it is declared in
    closes: int = -1  # the offset of its `}`
    doc: str | None = None
    element_id: str | None = None
    project_id: str | None = None
    realizations: list[str] = field(default_factory=list[str])
    unassigned: list[str] = field(default_factory=list[str])
    sources: list[Source] = field(default_factory=list[Source])
    planned: list[Planned] = field(default_factory=list[Planned])
    type: _Reference | None = None  # `: T` or `: ~T`
    conjugated: bool = False  # typed `: ~T`
    general: _Reference | None = None  # `:> G`
    ends: tuple[str, str] | None = None  # a joining's two feature chains, as written
    written_ends: list[str] = field(default_factory=list[str])  # `end x ::> chain;` in its body
    not_in_graph: str | None = None
    clients: list[_Reference] = field(default_factory=list[_Reference])  # a dependency's
    suppliers: list[_Reference] = field(default_factory=list[_Reference])
    verifies: list[_Requirement] = field(default_factory=list[_Requirement])  # a case's
    objective: _Element | None = None  # a case's, which is no element of the model
    exposes: list[tuple[_Reference, str]] = field(default_factory=list[tuple[_Reference, str]])
    # a view's: each `expose`, with its `::*` or `::**` ("" for none)
    filtered: bool = False  # a view with the parts filter
    rendering: str | None = None  # a view's `render`, as written


@dataclass
class _Bind:
    """A `bind one = other;`, with its two feature chains as written."""

    owner: _Element
    document: str
    line: int
    chains: tuple[str, str]


@dataclass
class _Perform:
    """A `perform action name : Action { in port p = value; ... }`, with the references it names."""

    owner: _Element
    name: str
    action: _Reference | None
    bindings: list[tuple[str, _Reference | None]]


@dataclass
class _Import:
    reference: _Reference
    owner: str  # the namespace it is written in
    wildcard: bool
    visibility: Literal["public", "private", "protected"]


@dataclass
class _Frame:
    element: _Element | None
    namespace: str
    imports: list[str] = field(default_factory=list[str])  # "A::*" or "A::B"


@dataclass
class _Parsed:
    elements: list[_Element] = field(default_factory=list[_Element])
    aliases: list[_Element] = field(default_factory=list[_Element])  # names, not elements
    references: list[_Reference] = field(default_factory=list[_Reference])
    problems: list[SysmlProblem] = field(default_factory=list[SysmlProblem])
    satisfactions: list[_Satisfy] = field(default_factory=list[_Satisfy])
    binds: list[_Bind] = field(default_factory=list[_Bind])
    performs: list[_Perform] = field(default_factory=list[_Perform])
    imports: list[_Import] = field(default_factory=list[_Import])
    unnamed_tops: list[_Unnamed] = field(default_factory=list["_Unnamed"])


@dataclass(frozen=True)
class _Unnamed:
    """An element with no name at a document's top (an import, a `doc` or a metadata usage), at
    its place among the top's members: OpenSysML's id of it is that place."""

    document: str
    place: int
    line: int
    column: int
    kind: Literal["import", "doc", "comment", "metadata"]


def _unconverted(unnamed: Sequence[_Unnamed], order: dict[str, int]) -> tuple[SysmlProblem, ...]:
    """OpenSysML's refusal to convert a model in which two documents have an element with no
    name at one place of their tops, in its words: the first such element, in the order of the
    documents, at the place of a document before it."""
    first: dict[int, _Unnamed] = {}
    for u in sorted(unnamed, key=lambda u: (order[u.document], u.place)):
        earlier = first.setdefault(u.place, u)
        if earlier.document != u.document:
            return (
                SysmlProblem(
                    u.document,
                    u.line,
                    f"{UNCONVERTED}: cannot convert the declaration of @{u.place} at "
                    f"{u.document}:{u.line}:{u.column}: its id lands on the same IRI as "
                    f"@{u.place} at {earlier.document}:{earlier.line}:{earlier.column}, which "
                    "another document declares, and merging two elements into one subject would "
                    f"be a different model. {UNNAMED_AT_THE_TOP}",
                    first_path=earlier.document,
                ),
            )
    return ()


def _join(namespace: str, name: str) -> str:
    return f"{namespace}::{name}" if namespace else name


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _cannot_read(path: str, line: int, what: str) -> SysmlProblem:
    return SysmlProblem(path, line, f"FakeSysmlTool cannot read: {what}")


def _no_two_ends(joining: _Element) -> SysmlProblem:
    """OpenSysML's own rule: a connection or an interface usage relates two elements at least."""
    return SysmlProblem(joining.document, joining.line, f"{joining.qualified_name} has no two ends")


def _parse(document: SysmlDocument, into: _Parsed) -> None:
    text, path = document.text, document.path
    stack = [_Frame(None, "")]
    position = 0
    members = 0  # the members of the document's top so far
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            snippet = text[position:].split("\n", 1)[0].strip()
            into.problems.append(_cannot_read(path, _line(text, position), snippet))
            return
        position = match.end()
        top = stack[-1]
        line = _line(text, match.start())
        if len(stack) == 1 and match[0].strip() and not match[0].startswith("//"):
            kind = (
                "doc"
                if match["doc"] is not None
                else "metadata"
                if match["meta"]
                else "import"
                if match["imported"]
                else None
            )
            if kind is not None:
                column = match.start() - text.rfind("\n", 0, match.start())
                into.unnamed_tops.append(_Unnamed(path, members, line, column, kind))
            members += 1
        if match["doc"] is not None:
            if top.element is not None and top.element.doc is None:
                top.element.doc = match["doc"].strip()
        elif match["meta"] is not None:
            into.references.append(
                _Reference(
                    match["meta"],
                    stack[::-1],
                    path,
                    line,
                    metadata_of=top.element,
                    features=_features(match["features"]),
                    about=tuple(n.strip() for n in (match["about"] or "").split(",") if n.strip()),
                )
            )
        elif match["imported"] is not None:
            if match["visibility"] is None:
                into.problems.append(
                    SysmlProblem(path, line, "import without a visibility indicator")
                )
            # an import is read from where it stands, never through the imports beside it
            scope = [replace(top, imports=[]), *stack[-2::-1]]
            reference = _Reference(match["imported"], scope, path, line)
            into.references.append(reference)
            if match["visibility"] is not None and not any(
                f.element is not None and f.element.library for f in stack
            ):
                visibility = cast(
                    Literal["public", "private", "protected"], match["visibility"].strip()
                )
                into.imports.append(
                    _Import(reference, top.namespace, match["all"] is not None, visibility)
                )
            top.imports.append(match["imported"] + ("::*" if match["all"] else ""))
        elif match["alias"] is not None:
            into.aliases.append(
                _Element(
                    qualified_name=_join(top.namespace, match["alias"]),
                    keyword="alias",
                    document=path,
                    line=line,
                    library=top.element is not None and top.element.library,
                    indent="",
                    opens=match.start(),
                    braced=False,
                )
            )
            into.references.append(_Reference(match["target"], stack[::-1], path, line))
        elif match["bound"] is not None:
            if top.element is not None:  # one at a document's top joins nothing
                into.binds.append(
                    _Bind(top.element, path, line, (match["bound"], match["bound_to"]))
                )
        elif match["end"] is not None:
            joining = top.element
            if joining is None or joining.keyword not in _JOINING_KINDS or joining.ends:
                into.problems.append(_cannot_read(path, line, " ".join(match[0].split())))
                return
            joining.written_ends.append(match["chain"])
            into.elements.append(
                _Element(
                    qualified_name=_join(top.namespace, match["end"]),
                    keyword="end",
                    document=path,
                    line=line,
                    library=joining.library,
                    indent="",
                    opens=match.end() - 1,
                    braced=False,
                    owner=joining,
                )
            )
        elif match["perform"] is not None:
            # read, as a bind is, for the names it resolves; a literal value names no feature
            action = (
                _Reference(match["performed"], stack[::-1], path, line)
                if match["performed"]
                else None
            )
            if action is not None:
                into.references.append(action)
            bindings: list[tuple[str, _Reference | None]] = []
            for port, bound in re.findall(
                r"port\s+(\w+)(?:\s*=\s*([\w:]+))?\s*;", match["assigned"] or ""
            ):
                if not bound:
                    continue  # a port with no value is no binding
                value = None if bound[0].isdigit() else _Reference(bound, stack[::-1], path, line)
                if value is not None:
                    into.references.append(value)
                bindings.append((port, value))
            if top.element is not None:
                into.performs.append(_Perform(top.element, match["perform"], action, bindings))
        elif match["objective"] is not None:
            case = top.element
            if case is None or case.keyword not in _CASE_KINDS:
                into.problems.append(_cannot_read(path, line, "objective outside a case"))
                return
            objective = _Element(
                qualified_name=case.qualified_name,
                keyword="objective",
                document=path,
                line=line,
                library=case.library,
                indent=text[text.rfind("\n", 0, match.start()) + 1 : match.start()],
                opens=match.end() - 1,
                braced=True,
                owner=case,
            )
            case.objective = case.objective or objective
            stack.append(_Frame(objective, case.qualified_name))
        elif match["verified"] is not None or match["verified_type"] is not None:
            objective = top.element
            if objective is None or objective.keyword != "objective":
                into.problems.append(_cannot_read(path, line, "verify outside an objective"))
                return
            name = match["verified_type"] or match["verified"]
            verified = _Reference(name, stack[::-1], path, line)
            into.references.append(verified)
            assert objective.owner is not None  # the case, as an objective is read only in one
            objective.owner.verifies.append(
                _Requirement(verified, typed=match["verified_type"] is not None)
            )
        elif match["satisfied"] is not None or match["satisfied_type"] is not None:
            if top.element is None:
                into.problems.append(_cannot_read(path, line, "satisfy outside every element"))
                return
            if match["satisfying"] is not None:
                satisfying = _Element(
                    qualified_name=_join(top.namespace, match["satisfying"]),
                    keyword="satisfy",
                    document=path,
                    line=line,
                    library=top.element.library,
                    indent="",
                    opens=match.end() - 1,
                    braced=False,
                    owner=top.element,
                    type=_Reference(match["satisfied_type"], stack[::-1], path, line),
                )
                into.elements.append(satisfying)
                assert satisfying.type is not None
                satisfied = _Requirement(satisfying.type, typed=True)
            else:
                satisfied = _Requirement(
                    _Reference(match["satisfied"], stack[::-1], path, line), typed=False
                )
            by = _Reference(match["by"], stack[::-1], path, line) if match["by"] else None
            into.references.extend(r for r in (satisfied.reference, by) if r is not None)
            into.satisfactions.append(_Satisfy(satisfied, by, top.element))
        elif match["exposed"] is not None:
            exposed = _Reference(match["exposed"], stack[::-1], path, line)
            into.references.append(exposed)
            if top.element is not None and top.element.keyword == "view":
                top.element.exposes.append((exposed, match["depth"] or ""))
        elif match["filter"] is not None or match["rendering"] is not None:
            view = top.element
            written = " ".join(match[0].split())
            if view is None or view.keyword != "view":
                into.problems.append(_cannot_read(path, line, f"{written} outside a view"))
                return
            if match["filter"] is not None and " ".join(match["filter"].split()) != _PARTS_FILTER:
                into.problems.append(_cannot_read(path, line, written))
                return
            if match["filter"] is not None:
                view.filtered = True
                for name in re.findall(r"@([\w:]+)", match["filter"]):
                    into.references.append(_Reference(name, stack[::-1], path, line))
            else:  # a rendering usage, named after its rendering, as in OpenSysML
                view.rendering = match["rendering"]
                rendering = _Reference(match["rendering"], stack[::-1], path, line)
                into.references.append(rendering)
                into.elements.append(
                    _Element(
                        qualified_name=_join(top.namespace, rendering.name.rsplit("::", 1)[-1]),
                        keyword="render",
                        document=path,
                        line=line,
                        library=view.library,
                        indent="",
                        opens=match.end() - 1,
                        braced=False,
                        owner=view,
                        type=rendering,
                    )
                )
        elif match["dependency"] is not None:
            dependency = _Element(
                qualified_name=_join(top.namespace, match["dependency"]),
                keyword="dependency",
                document=path,
                line=line,
                library=top.element is not None and top.element.library,
                indent="",
                opens=match.end() - 1,
                braced=False,
                owner=top.element,
            )
            for names, sides in (
                (match["clients"], dependency.clients),
                (match["suppliers"], dependency.suppliers),
            ):
                for name in names.split(","):
                    sides.append(_Reference(name.strip(), stack[::-1], path, line))
            into.references.extend(dependency.clients + dependency.suppliers)
            into.elements.append(dependency)
        elif match["keyword"] is not None:
            keyword = " ".join(match["keyword"].split())
            line_start = text.rfind("\n", 0, match.start()) + 1
            element = _Element(
                qualified_name=_join(top.namespace, match["name"]),
                keyword=keyword,
                document=path,
                line=line,
                library=match["library"] is not None
                or (top.element is not None and top.element.library),
                indent=text[line_start : match.start()],
                opens=match.start("opens"),
                braced=match["opens"] == "{",
                direction=cast(Literal["in", "out", "inout"], match["direction"])
                if match["direction"] in ("in", "out", "inout")
                else None,
                owner=top.element,
            )
            into.elements.append(element)
            written = " ".join(match[0].split())
            if match["general"] is not None and not keyword.endswith(" def"):
                into.problems.append(_cannot_read(path, line, written))  # a usage's subsetting
            if match["one"] is not None and keyword not in _JOINING_KINDS:
                into.problems.append(_cannot_read(path, line, written))
            elif match["one"] is not None:
                element.ends = (match["one"], match["other"])
            elif keyword in _JOINING_KINDS and not element.braced:
                into.problems.append(_no_two_ends(element))
            if match["type"] is not None:
                element.type = _Reference(match["type"], stack[::-1], path, line)
                element.conjugated = match["conjugated"] is not None
                into.references.append(element.type)
            if match["general"] is not None:
                element.general = _Reference(match["general"], stack[::-1], path, line)
                into.references.append(element.general)
            if element.braced:
                stack.append(_Frame(element, element.qualified_name))
        elif match["close"] is not None:
            if len(stack) == 1:
                into.problems.append(SysmlProblem(path, line, "unexpected '}'"))
                return
            closed = stack.pop().element
            if closed is not None:
                closed.closes = match.start()
            if closed is not None and closed.keyword in _JOINING_KINDS and closed.ends is None:
                if len(closed.written_ends) == 2:
                    closed.ends = (closed.written_ends[0], closed.written_ends[1])
                elif closed.written_ends:
                    into.problems.append(
                        _cannot_read(path, closed.line, f"{closed.qualified_name} of many ends")
                    )
                else:
                    into.problems.append(_no_two_ends(closed))
    if len(stack) > 1:
        into.problems.append(SysmlProblem(path, _line(text, len(text)), "expected '}'"))


@dataclass
class _Model:
    elements: list[_Element]
    problems: tuple[SysmlProblem, ...]
    libraries: frozenset[str]
    joinings: tuple[Joining, ...] = ()
    dependencies: tuple[DependencyTie, ...] = ()
    references: tuple[tuple[str, str], ...] = ()
    ports: tuple[PortTyping, ...] = ()
    binds: tuple[Bind, ...] = ()
    not_connected: tuple[NotConnected, ...] = ()
    cases: tuple[Case, ...] = ()
    directed: tuple[DirectedFeature, ...] = ()
    satisfactions: tuple[Satisfaction, ...] = ()
    not_verifying: tuple[NotVerifying, ...] = ()
    attributes: tuple[ActionAttribute, ...] = ()
    not_use_cases: tuple[NotAUseCase, ...] = ()
    performs: tuple[Perform, ...] = ()
    imports: tuple[Import, ...] = ()
    crossing_answers: tuple[CrossingAnswer, ...] = ()
    separations: tuple[Separation, ...] = ()
    specifications: tuple[SpecificationMark, ...] = ()
    property_marks: tuple[PropertyMark, ...] = ()
    not_specified: tuple[NotSpecified, ...] = ()
    top_members: tuple[TopMember, ...] = ()
    no_requirements: tuple[NoRequirements, ...] = ()
    way_ins: tuple[WayInTie, ...] = ()
    not_ways_in: tuple[NotAWayIn, ...] = ()
    exit_ties: tuple[ExitTie, ...] = ()
    exits_not_modelled: tuple[ExitLeftOut, ...] = ()


def _resolve(name: str, scope: list[_Frame], declared: set[str]) -> str | None:
    """The qualified name `name` resolves to from `scope`, or `None`."""
    first, _, rest = name.partition("::")
    for frame in scope:
        candidates = [_join(frame.namespace, first)]
        for imported in frame.imports:
            if imported.endswith("::*"):
                candidates.append(_join(imported.removesuffix("::*"), first))
            elif imported.rsplit("::", 1)[-1] == first:
                candidates.append(imported)
        for candidate in candidates:
            if candidate in declared:
                full = _join(candidate, rest) if rest else candidate
                return full if full in declared else None
    if first in _STANDARD_LIBRARIES:
        return name
    return None


def _about(
    reference: _Reference, owner: _Element, declared: set[str]
) -> tuple[str, ...] | SysmlProblem:
    """What a metadata usage is about: the names after `about`, resolved from where it is written
    (the first that nothing declares is the problem), or, with none, the element it is in."""
    resolved = [_resolve(name, reference.scope, declared) for name in reference.about]
    missing = [n for n, found in zip(reference.about, resolved, strict=True) if found is None]
    if missing:
        return SysmlProblem(
            reference.document, reference.line, f"unresolved reference: {missing[0]}"
        )
    return tuple(cast(str, found) for found in resolved) or (owner.qualified_name,)


def _read(documents: Sequence[SysmlDocument]) -> _Model:
    parsed = _Parsed()
    for document in documents:
        _parse(document, parsed)
    declared = {e.qualified_name for e in parsed.elements}
    problems = list(parsed.problems)
    order = {d.path: i for i, d in enumerate(documents)}
    first: dict[str, _Element] = {}
    named = sorted(parsed.elements + parsed.aliases, key=lambda e: (order[e.document], e.line))
    for e in named:
        if e.library and "::" in e.qualified_name:
            continue  # declared inside a library package
        earlier = first.setdefault(e.qualified_name, e)
        if earlier is not e:
            problems.append(
                repeated_name(
                    e.qualified_name,
                    path=e.document,
                    line=e.line,
                    first_path=earlier.document,
                    first_line=earlier.line,
                )
            )
    identities = [r for r in parsed.references if r.name.startswith(_IDENTITY)]
    for reference in identities:
        owner = reference.metadata_of
        if owner is not None and reference.name == _ELEMENT_ID:
            owner.element_id = reference.value("id")
        elif owner is not None and reference.name == _PROJECT_REF:
            owner.project_id = reference.value("projectId")
    for reference in identities:
        owner = reference.metadata_of
        if reference.name == _ELEMENT_ID and not any(
            frame.element is not None and frame.element.project_id is not None
            for frame in reference.scope
        ):
            name = owner.qualified_name if owner is not None else "the document"
            problems.append(
                SysmlProblem(
                    reference.document,
                    reference.line,
                    f"ElementId on {name} has no enclosing ProjectRef to resolve against",
                )
            )
    libraries: set[str] = set()
    not_connected: list[NotConnected] = []
    not_verifying: list[NotVerifying] = []
    not_use_cases: list[NotAUseCase] = []
    crossing_answers: list[CrossingAnswer] = []
    separations: list[Separation] = []
    specifications: list[SpecificationMark] = []
    property_marks: list[PropertyMark] = []
    not_specified: list[NotSpecified] = []
    no_requirements: list[NoRequirements] = []
    way_ins: list[WayInTie] = []
    not_ways_in: list[NotAWayIn] = []
    exit_ties: list[ExitTie] = []
    exits_left: list[ExitLeftOut] = []
    for reference in parsed.references:
        if reference.name.startswith(_IDENTITY):
            continue
        resolved = _resolve(reference.name, reference.scope, declared)
        if resolved is None:
            problems.append(
                SysmlProblem(
                    reference.document, reference.line, f"unresolved reference: {reference.name}"
                )
            )
            continue
        reference.resolved = resolved
        for feature, _ in reference.features:
            if _join(resolved, feature) not in declared:
                problems.append(
                    SysmlProblem(
                        reference.document, reference.line, f"{feature} is no feature of {resolved}"
                    )
                )
        if resolved.split("::", 1)[0] in _STANDARD_LIBRARIES:
            libraries.add(resolved.split("::", 1)[0])
        owner = reference.metadata_of
        values = [value for _, value in reference.features]
        if owner is not None and resolved == _REALIZATION:
            owner.realizations.extend(values)
        elif owner is not None and resolved == _UNASSIGNED:
            owner.unassigned.extend(values)
        elif owner is not None and resolved == _SOURCE:
            owner.sources.append(Source(reference.value("path"), reference.value("quote")))
        elif owner is not None and resolved == _PLANNED:
            owner.planned.append(Planned(reference.value("target"), reference.value("reason")))
        elif owner is not None and resolved == _NOT_IN_GRAPH:
            joins_or_cases = owner.ends is not None or owner.keyword in _CASE_KINDS
            if joins_or_cases and owner.not_in_graph is None:
                owner.not_in_graph = reference.value("reason")
        elif resolved == _NOT_CONNECTED:
            if owner is None:
                problems.append(
                    _cannot_read(reference.document, reference.line, "@Mage::NotConnected here")
                )
            elif not owner.library:
                not_connected.append(
                    NotConnected(
                        owner.qualified_name,
                        reference.value("one"),
                        reference.value("other"),
                        reference.value("reason"),
                    )
                )
        elif resolved in (_NOT_VERIFYING, _NOT_A_USE_CASE, _NO_REQUIREMENTS):
            if owner is None:
                problems.append(_cannot_read(reference.document, reference.line, f"@{resolved}"))
            elif owner.library:
                continue
            elif resolved == _NOT_VERIFYING:
                not_verifying.append(
                    NotVerifying(
                        owner.qualified_name, reference.value("path"), reference.value("reason")
                    )
                )
            elif resolved == _NO_REQUIREMENTS:
                no_requirements.append(
                    NoRequirements(
                        owner.qualified_name, reference.value("path"), reference.value("reason")
                    )
                )
            else:
                not_use_cases.append(
                    NotAUseCase(
                        owner.qualified_name, reference.value("way"), reference.value("reason")
                    )
                )
        elif resolved in (_SPECIFICATION, _PROPERTY, _NOT_SPECIFIED):
            if owner is None:
                problems.append(_cannot_read(reference.document, reference.line, f"@{resolved}"))
                continue
            about = _about(reference, owner, declared)
            if isinstance(about, SysmlProblem):
                problems.append(about)
            elif resolved == _SPECIFICATION:
                specifications.append(
                    SpecificationMark(
                        about,
                        reference.document,
                        reference.value("path"),
                        reference.value("module"),
                    )
                )
            elif resolved == _PROPERTY:
                property_marks.append(
                    PropertyMark(
                        owner.qualified_name,
                        about,
                        reference.value("module"),
                        reference.value("operator"),
                        reference.value("unstated"),
                    )
                )
            else:
                not_specified.append(NotSpecified(about, reference.value("reason")))
        elif resolved in (_WAY_IN, _NOT_A_WAY_IN, _EXIT, _EXIT_NOT_MODELLED):
            if owner is None:
                problems.append(_cannot_read(reference.document, reference.line, f"@{resolved}"))
            elif owner.library:
                continue
            elif resolved == _WAY_IN:
                way_ins.append(
                    WayInTie(
                        owner.qualified_name, reference.value("path"), reference.value("symbol")
                    )
                )
            elif resolved == _NOT_A_WAY_IN:
                not_ways_in.append(
                    NotAWayIn(
                        owner.qualified_name,
                        reference.value("path"),
                        reference.value("symbol"),
                        reference.value("reason"),
                    )
                )
            elif resolved == _EXIT:
                exit_ties.append(
                    ExitTie(
                        owner.qualified_name,
                        _metadata_line(reference),
                        reference.value("step"),
                        reference.value("symbol"),
                    )
                )
            else:
                exits_left.append(
                    ExitLeftOut(
                        owner.qualified_name,
                        _metadata_line(reference),
                        reference.value("reason"),
                        reference.value("symbol"),
                    )
                )
        elif resolved in (_CROSSING, _SEPARATE):
            if owner is None:
                problems.append(_cannot_read(reference.document, reference.line, f"@{resolved}"))
            elif owner.library:
                continue
            elif resolved == _CROSSING:
                crossing_answers.append(
                    CrossingAnswer(
                        owner.qualified_name,
                        reference.value("other"),
                        reference.value("direction"),
                        reference.value("through"),
                        reference.value("definition"),
                        reference.value("reason"),
                    )
                )
            else:
                separations.append(
                    Separation(
                        owner.qualified_name,
                        reference.value("one"),
                        reference.value("other"),
                        reference.value("reason"),
                    )
                )
    joinings, unreadable = _joinings(parsed.elements)
    problems.extend(unreadable)
    binds, unread_binds = _binds(parsed.binds, parsed.elements)
    problems.extend(unread_binds)
    problems.extend(_misnamed(parsed))
    problems.sort(key=lambda p: (order[p.path], p.line))
    if not problems:  # OpenSysML converts only a model it reads with no problem
        problems.extend(_unconverted(parsed.unnamed_tops, order))
    top_level = {name for name in declared if "::" not in name}
    return _Model(
        parsed.elements,
        tuple(problems),
        frozenset(libraries - top_level),
        joinings=joinings,
        dependencies=tuple(
            sorted(
                (
                    DependencyTie(e.qualified_name, client.resolved, supplier.resolved)
                    for e in parsed.elements
                    if e.keyword == "dependency" and not e.library
                    for client in e.clients
                    for supplier in e.suppliers
                    if client.resolved is not None and supplier.resolved is not None
                ),
                key=lambda d: (d.qualified_name, d.client, d.supplier),
            )
        ),
        references=_references(parsed.elements),
        ports=_port_typings(parsed.elements),
        binds=binds,
        not_connected=tuple(
            sorted(not_connected, key=lambda n: (n.owner, n.one, n.other, n.reason))
        ),
        cases=_cases(parsed.elements),
        directed=_directed(parsed.elements),
        attributes=_attributes(parsed.elements),
        satisfactions=_satisfactions(parsed.satisfactions, parsed.elements),
        not_verifying=tuple(sorted(not_verifying, key=lambda n: (n.owner, n.path, n.reason))),
        not_use_cases=tuple(sorted(not_use_cases, key=lambda n: (n.owner, n.way, n.reason))),
        performs=_performs(parsed.performs, parsed.elements),
        imports=_imports(parsed.imports, parsed.elements),
        crossing_answers=tuple(
            sorted(
                crossing_answers,
                key=lambda c: (c.owner, c.other, c.direction, c.port, c.definition, c.reason),
            )
        ),
        separations=tuple(sorted(separations, key=lambda s: (s.owner, s.one, s.other, s.reason))),
        specifications=tuple(sorted(specifications, key=lambda m: (m.about, m.document, m.path))),
        property_marks=tuple(
            sorted(property_marks, key=lambda m: (m.owner, m.about, m.module, m.operator))
        ),
        not_specified=tuple(sorted(not_specified, key=lambda m: (m.about, m.reason))),
        top_members=tuple(
            TopMember(u.document, u.line, u.kind)
            for u in sorted(parsed.unnamed_tops, key=lambda u: (order[u.document], u.line))
        ),
        no_requirements=tuple(sorted(no_requirements, key=lambda n: (n.owner, n.path, n.reason))),
        way_ins=tuple(sorted(way_ins, key=lambda w: (w.owner, w.path, w.symbol))),
        not_ways_in=tuple(sorted(not_ways_in, key=lambda n: (n.owner, n.path, n.symbol, n.reason))),
        exit_ties=tuple(sorted(exit_ties, key=lambda e: (e.owner, e.line or 0, e.step))),
        exits_not_modelled=tuple(
            sorted(exits_left, key=lambda e: (e.owner, e.line or 0, e.reason))
        ),
    )


def _metadata_line(reference: _Reference) -> int | None:
    """The integer `line` of a metadata usage; None when it gives none."""
    text = reference.value("line")
    return int(text) if text.lstrip("-").isdigit() else None


def _performs(performs: Sequence[_Perform], elements: Sequence[_Element]) -> tuple[Perform, ...]:
    """Each `perform` a definition of the model writes: the action definition that types it, and
    for each port it redefines with a value, the port's name and the feature the value names."""
    members = _first_members(elements)
    found: list[Perform] = []
    for perform in performs:
        owner = perform.owner
        if owner.library or not owner.keyword.endswith(" def"):
            continue
        action = members.get(perform.action.resolved or "") if perform.action else None
        found.append(
            Perform(
                owner.qualified_name,
                _join(owner.qualified_name, perform.name),
                action.qualified_name
                if action is not None and action.keyword == "action def"
                else None,
                tuple(
                    sorted(
                        (port, value.resolved if value and value.resolved in members else None)
                        for port, value in perform.bindings
                    )
                ),
            )
        )
    return tuple(sorted(found, key=lambda p: (p.performer, p.name)))


def _imports(imports: Sequence[_Import], elements: Sequence[_Element]) -> tuple[Import, ...]:
    """Each `import` written outside a library package, with its visibility and what it imports,
    resolved; a library's is one into a library package, the standard ones included."""
    roots = {e.qualified_name for e in elements if e.library and "::" not in e.qualified_name}
    roots |= _STANDARD_LIBRARIES
    return tuple(
        sorted(
            (
                Import(
                    i.owner,
                    i.reference.document,
                    i.reference.resolved,
                    i.wildcard,
                    i.visibility,
                    library=i.reference.resolved.split("::", 1)[0] in roots,
                )
                for i in imports
                if i.reference.resolved is not None
            ),
            key=lambda i: (i.document, i.owner, i.imported, i.wildcard, i.visibility),
        )
    )


def _satisfactions(
    satisfies: Sequence[_Satisfy], elements: Sequence[_Element]
) -> tuple[Satisfaction, ...]:
    """Each `satisfy` whose requirement has a definition and whose satisfier, its `by` or else
    the element it is written in, is a typed part usage or a part definition."""
    members = {e.qualified_name: e for e in elements}
    found: list[Satisfaction] = []
    for satisfy in satisfies:
        if satisfy.owner.library:
            continue
        satisfier = (
            members.get(satisfy.by.resolved or "") if satisfy.by is not None else satisfy.owner
        )
        requirement = _definition(satisfy.requirement, members)
        if satisfier is not None and satisfier.keyword == "part" and satisfier.type is not None:
            by = satisfier.type.resolved
        elif satisfier is not None and satisfier.keyword == "part def":
            by = satisfier.qualified_name
        else:
            by = None
        if requirement is not None and by is not None:
            found.append(
                Satisfaction(
                    requirement,
                    by,
                    satisfy.owner.qualified_name,
                    by_definition=satisfier is not None and satisfier.keyword == "part def",
                )
            )
    return tuple(sorted(found, key=lambda s: (s.requirement, s.by, s.owner)))


def _misnamed(parsed: _Parsed) -> list[SysmlProblem]:
    """OpenSysML's rules: a `satisfy` and a `verify` name a requirement usage, and a `by` names
    a usage, never a definition."""
    members = {e.qualified_name: e for e in parsed.elements}

    def problem(reference: _Reference, message: str) -> SysmlProblem:
        return SysmlProblem(reference.document, reference.line, message)

    found: list[SysmlProblem] = []
    named = [s.requirement for s in parsed.satisfactions] + [
        v for e in parsed.elements for v in e.verifies
    ]
    for requirement in named:
        usage = members.get(requirement.reference.resolved or "")
        if not requirement.typed and usage is not None and usage.keyword != "requirement":
            found.append(problem(requirement.reference, "the target must be a requirement usage"))
    for satisfy in parsed.satisfactions:
        by = members.get(satisfy.by.resolved or "") if satisfy.by is not None else None
        if satisfy.by is not None and by is not None and by.keyword.endswith(("def", "package")):
            found.append(problem(satisfy.by, "by target must be a usage"))
    return found


def _definition(requirement: _Requirement, members: dict[str, _Element]) -> str | None:
    """The definition of the requirement a `satisfy` or a `verify` names: the type of the usage
    it names, or the type it declares."""
    if requirement.typed:
        return requirement.reference.resolved
    usage = members.get(requirement.reference.resolved or "")
    return usage.type.resolved if usage is not None and usage.type is not None else None


def _cases(elements: Sequence[_Element]) -> tuple[Case, ...]:
    """Each case definition with the definitions its own members name."""
    members = {e.qualified_name: e for e in elements}
    found: list[Case] = []
    for e in elements:
        kind = _CASE_KINDS.get(e.keyword)
        if kind is None or e.library:
            continue
        types_of = {  # the types of its own subject, actors and action usages
            keyword: sorted(
                m.type.resolved
                for m in elements
                if m.owner is e and m.keyword == keyword and m.type and m.type.resolved
            )
            for keyword in ("subject", "actor", "action")
        }
        found.append(
            Case(
                e.qualified_name,
                kind,
                e.document,
                subject=types_of["subject"][0] if types_of["subject"] else None,
                actors=tuple(types_of["actor"]),
                verifies=tuple(
                    sorted(d for v in e.verifies if (d := _definition(v, members)) is not None)
                ),
                steps=tuple(types_of["action"]),
                objective=(e.objective.doc or "") if e.objective is not None else None,
                untyped=tuple(
                    sorted(
                        m.qualified_name.rsplit("::", 1)[-1]
                        for m in elements
                        if m.owner is e and m.keyword in ("actor", "action") and m.type is None
                    )
                ),
                not_in_graph=e.not_in_graph,
            )
        )
    return tuple(sorted(found, key=lambda c: c.qualified_name))


_DIRECTED_KINDS: dict[str, Literal["item", "attribute", "port"]] = {
    "item": "item",
    "attribute": "attribute",
    "port": "port",
}


def _directed(elements: Sequence[_Element]) -> tuple[DirectedFeature, ...]:
    """Each directed feature a definition of the model owns, typed as it resolves. A feature is
    conjugated when its type is written `~T`."""
    return tuple(
        sorted(
            (
                DirectedFeature(
                    owner=e.owner.qualified_name,
                    name=e.qualified_name.rsplit("::", 1)[-1],
                    direction=e.direction,
                    kind=_DIRECTED_KINDS.get(e.keyword, "other"),
                    type=e.type.resolved if e.type is not None else None,
                    conjugated=e.conjugated,
                )
                for e in elements
                if e.direction is not None
                and not e.library
                and e.owner is not None
                and e.owner.keyword.endswith(" def")
            ),
            key=lambda d: (d.owner, d.name, d.direction),
        )
    )


def _attributes(elements: Sequence[_Element]) -> tuple[ActionAttribute, ...]:
    """Each attribute an action definition of the model owns itself, typed as it resolves (a
    directed one is a parameter of the action, not one of its attributes). Of an action's steps
    the fake reads nothing."""
    return tuple(
        sorted(
            (
                ActionAttribute(
                    action=e.owner.qualified_name,
                    name=e.qualified_name.rsplit("::", 1)[-1],
                    type=e.type.resolved if e.type is not None else None,
                )
                for e in elements
                if e.keyword == "attribute"
                and e.direction is None
                and not e.library
                and e.owner is not None
                and e.owner.keyword == "action def"
            ),
            key=lambda a: (a.action, a.name),
        )
    )


def _references(elements: Sequence[_Element]) -> tuple[tuple[str, str], ...]:
    """(referring, referred) for each type and specialization between the model's own
    declarations; a `verify requirement x : R` types a usage with no name of its own, so it is
    a reference of its case."""
    own = {e.qualified_name for e in elements if not e.library}
    return tuple(
        sorted(
            {
                (e.qualified_name, reference.resolved)
                for e in elements
                if not e.library
                for reference in (
                    e.type,
                    e.general,
                    *(v.reference for v in e.verifies if v.typed),
                )
                if reference is not None
                and reference.resolved in own
                and reference.resolved != e.qualified_name
            }
        )
    )


def _follow(
    members: dict[str, _Element], owner: _Element, chain: str
) -> tuple[_Element | None, _Element | None]:
    """The first and the last feature of a chain of simple names written in `owner`, followed
    through the features each type declares itself; the last is None when it cannot be
    followed."""
    names = chain.split(".")
    first = members.get(_join(owner.qualified_name, names[0]))
    feature = first
    for name in names[1:]:
        typed = feature.type.resolved if feature is not None and feature.type else None
        feature = members.get(_join(typed, name)) if typed is not None else None
    return first, feature


def _port(feature: _Element | None) -> str | None:
    """The feature's qualified name when it is a port usage of the model."""
    if feature is None or feature.keyword != "port" or feature.library:
        return None
    return feature.qualified_name


def _first_members(elements: Sequence[_Element]) -> dict[str, _Element]:
    members: dict[str, _Element] = {}
    for e in elements:
        members.setdefault(e.qualified_name, e)
    return members


def _joinings(
    elements: Sequence[_Element],
) -> tuple[tuple[Joining, ...], list[SysmlProblem]]:
    """The connections and interface usages with their two ends, and a problem at each one the
    fake cannot read: one outside a definition, or an end whose chain of features it cannot
    follow (an inherited feature, say)."""
    members = _first_members(elements)

    def end_type(first: _Element | None) -> str | None:
        """The type of the end's first feature when that is a part usage."""
        if first is None or first.keyword != "part" or first.type is None:
            return None
        return first.type.resolved

    found: list[Joining] = []
    problems: list[SysmlProblem] = []
    for e in elements:
        if e.ends is None or e.library:
            continue
        if e.owner is None:
            problems.append(_cannot_read(e.document, e.line, f"{e.keyword} outside a definition"))
            continue
        (one_first, one_last), (other_first, other_last) = (
            _follow(members, e.owner, chain) for chain in e.ends
        )
        if one_last is None or other_last is None:
            problems.append(_cannot_read(e.document, e.line, f"the ends of {e.qualified_name}"))
            continue
        found.append(
            Joining(
                e.qualified_name,
                _JOINING_KINDS[e.keyword],
                e.document,
                e.owner.qualified_name,
                (end_type(one_first), end_type(other_first)),
                e.not_in_graph,
                (_port(one_last), _port(other_last)),
            )
        )
    return tuple(sorted(found, key=lambda j: j.qualified_name)), problems


def _binds(
    binds: Sequence[_Bind], elements: Sequence[_Element]
) -> tuple[tuple[Bind, ...], list[SysmlProblem]]:
    """Each `bind` with the port usage each side's chain ends on, and a problem at each one whose
    chains the fake cannot follow."""
    members = _first_members(elements)
    found: list[Bind] = []
    problems: list[SysmlProblem] = []
    for bind in binds:
        if bind.owner.library:
            continue
        one, other = (_follow(members, bind.owner, chain)[1] for chain in bind.chains)
        if one is None or other is None:
            problems.append(_cannot_read(bind.document, bind.line, "the sides of a bind"))
            continue
        found.append(Bind(bind.owner.qualified_name, bind.document, (_port(one), _port(other))))
    return tuple(sorted(found, key=_bind_order)), problems


def _bind_order(bind: Bind) -> tuple[str, str, str, str]:
    one, other = bind.ports
    return bind.owner, bind.document, one or "", other or ""


def _port_typings(elements: Sequence[_Element]) -> tuple[PortTyping, ...]:
    """Each port usage of the model typed by one of the model's own port definitions."""
    members = _first_members(elements)
    found: list[PortTyping] = []
    for e in elements:
        if e.keyword != "port" or e.library or e.type is None:
            continue
        definition = members.get(e.type.resolved or "")
        if definition is not None and definition.keyword == "port def" and not definition.library:
            found.append(PortTyping(e.qualified_name, definition.qualified_name, e.conjugated))
    return tuple(sorted(found, key=lambda p: p.port))


def _valid(documents: Sequence[SysmlDocument]) -> _Model:
    model = _read(documents)
    if model.problems:
        raise SysmlInvalid(model.problems)
    return model


def _member(element: _Element, text: str, member: str) -> tuple[int, int, str]:
    """The edit `(offset, length, new text)` that adds `member` as the last member of `element`."""
    inner = element.indent + "    "
    if not element.braced:
        return element.opens, 1, f" {{\n{inner}{member}\n{element.indent}}}"
    line_start = text.rfind("\n", 0, element.closes) + 1
    if text[line_start : element.closes].strip():
        return element.closes, 0, f"{member} "
    return line_start, 0, f"{inner}{member}\n"


def _last_member(element: _Element, text: str, member: str) -> tuple[int, int, str]:
    """The edit `(offset, length, new text)` that writes `member` as the last member of `element`
    the way OpenSysML's editor does: on a line of its own, four spaces deeper than the element's
    header (the later lines of a member too). An element with no body gets one, and where the
    closing brace shares its line with other text, the member goes after that text on a new line
    and the brace goes on one of its own, at the header's indent."""
    inner = element.indent + "    "
    member = member.replace("\n", f"\n{inner}")
    if not element.braced:
        return element.opens, 1, f" {{\n{inner}{member}\n{element.indent}}}"
    line_start = text.rfind("\n", 0, element.closes) + 1
    if text[line_start : element.closes].strip():
        end = len(text[: element.closes].rstrip())
        return end, element.closes - end, f"\n{inner}{member}\n{element.indent}"
    return line_start, 0, f"{inner}{member}\n"


def _cannot_write(path: str, edit: ModelEdit, why: str) -> SysmlInvalid:
    return SysmlInvalid((SysmlProblem(path, 1, f"{edit!r}: {why}"),))


def _member_of(
    edit: AddPart
    | AddPartDef
    | AddPort
    | AddBind
    | AddConnection
    | AddPerform
    | AddRequirement
    | AddSatisfy
    | AddVerify,
) -> str:
    """The member an edit writes into its owner, as the editor writes it (its later lines
    relative to the first)."""
    match edit:
        case AddPart():
            return f"part {edit.name} : {edit.type};"
        case AddPartDef():
            if not edit.doc.strip() or "\n" in edit.doc:
                raise _cannot_write(
                    edit.document,
                    edit,
                    "FakeSysmlTool cannot write a doc that is empty or has several lines",
                )
            return f"part def {edit.name} {{\n    doc /* {edit.doc}*/\n}}"
        case AddPort():
            return f"port {edit.name} : {'~' if edit.conjugated else ''}{edit.type};"
        case AddBind():
            return f"binding bind {edit.inner} = {edit.outer};"
        case AddConnection():
            return f"connection {edit.name} connect {edit.source} to {edit.target};"
        case AddPerform():
            if not edit.ports:
                return f"perform action {edit.name} : {edit.action};"
            bound = "".join(f"\n    in port {port} = {value};" for port, value in edit.ports)
            return f"perform action {edit.name} : {edit.action} {{{bound}\n}}"
        case AddRequirement():
            return f"requirement {edit.name} : {edit.definition};"
        case AddSatisfy():
            return f"satisfy {edit.requirement} by {edit.by};"
        case AddVerify():
            return f"verify {edit.requirement};"


def _written(text: str, path: str, edit: ModelEdit) -> str:
    """The text of the document `path` after `edit`."""
    match edit:
        case AddPackage():
            newline = "" if not text or text.endswith("\n") else "\n"
            return f"{text}{newline}package {edit.name};\n"
        case AddVerify():
            return _verified(text, path, edit)
        case _:
            member = _member_of(edit)
    parsed = _Parsed()
    _parse(SysmlDocument(path, text), parsed)
    owner = next((e for e in parsed.elements if e.qualified_name == edit.owner), None)
    if owner is None:
        raise _cannot_write(path, edit, f"no namespace named {edit.owner} in {path}")
    offset, length, inserted = _last_member(owner, text, member)
    return text[:offset] + inserted + text[offset + length :]


def _verified(text: str, path: str, edit: AddVerify) -> str:
    """The text of the document `path` after `edit`: the `verify` is the last member of the
    objective of the case, which is made, as the case's last member, when the case has none."""
    parsed = _Parsed()
    _parse(SysmlDocument(path, text), parsed)
    case = next((e for e in parsed.elements if e.qualified_name == edit.case), None)
    if case is None:
        raise _cannot_write(path, edit, f"no namespace named {edit.case} in {path}")
    objective = case.objective
    if objective is None:
        offset, length, inserted = _last_member(
            case, text, f"objective {{\n    {_member_of(edit)}\n}}"
        )
    else:
        offset, length, inserted = _last_member(objective, text, _member_of(edit))
    return text[:offset] + inserted + text[offset + length :]


def _after(texts: dict[str, str], path: str, group: Sequence[ModelEdit]) -> str:
    """The text of the document `path` once `group` is written into it, in order."""
    text = texts.get(path, "")
    for edit in group:
        text = _written(text, path, edit)
    return text


def _edited(texts: dict[str, str], path: str, group: Sequence[ModelEdit]) -> str:
    """`_after`, or `SysmlInvalid` naming the first edit of `group` after which the model has a
    problem: the group is judged as a whole, as OpenSysML's editor judges its edits."""

    def problems(text: str) -> tuple[SysmlProblem, ...]:
        return _read([SysmlDocument(p, t) for p, t in {**texts, path: text}.items()]).problems

    text = _after(texts, path, group)
    found = problems(text)
    if not found:
        return text
    refused = group[-1]
    for count in range(1, len(group)):
        if shorter := problems(_after(texts, path, group[:count])):
            refused, found = group[count - 1], shorter
            break
    raise _cannot_write(path, refused, found[0].message)


def _kind_of(view: _Element) -> str | None:
    """What a view renders as: its `render`, or, with none, the definition that types it."""
    if view.rendering is not None:
        return _RENDERINGS.get(view.rendering)
    return _RENDERED_BY_DEFINITION.get(view.type.name) if view.type is not None else None


def _exposes(root: str, depth: str, element: _Element) -> bool:
    """Whether `expose <root><depth>` selects `element`: with `::*` the members of `root`, and
    otherwise `root` with every element below it."""
    if depth == "::*":
        return element.owner is not None and element.owner.qualified_name == root
    return element.qualified_name == root or element.qualified_name.startswith(f"{root}::")


def _type(element: _Element) -> str | None:
    """The type of a usage as it is written, as OpenSysML draws it."""
    return element.type.name if element.type is not None else None


class FakeSysmlTool:
    """A `SysmlTool` over the toy model's shapes, read with regular expressions.

    It reads only the shapes the toy and the contract use: `package` and `library package`,
    `part def`, `port def`, `item def`, `attribute def`, `enum def` (without literals),
    `interface def` and `metadata def`, a definition specializing one other (`item def A :> B;`);
    `part`, `port`, `item`, `attribute`, `interface` and `connection` usages, named and typed by a
    plain or qualified name (an `in`, `out`, `inout` or `end` before them, and `~` before the type,
    are read), each ended by `;` or a `{ … }` body; a named connection or interface usage with
    `connect a.b to c.d`, or with two `end x ::> a.b;` in its body (each end a chain of simple
    names from a feature declared in the definition it is written in, followed through the
    features each type declares itself; one without ends is a problem, as in OpenSysML);
    `bind a.b = c;` (a bind, each side followed as a joining's end is, and no joining);
    `dependency d from A, B to C;` (named,
    qualified names on each side); `doc /* … */`; metadata of string features such as
    `@Mage::Realization { path = "…"; }`, `@IdentityMetadata::ElementId { id = "…"; }`,
    `@Mage::NotConnected { one = "…"; other = "…"; reason = "…"; }` (in an element) and
    `@Mage::NotInGraph { reason = "…"; }` (or `{ }`; in a joining or a case), where a feature
    its `metadata def` does not declare is a problem, as in OpenSysML; `private import X::*;`
    (and `X::Y`);
    `alias X for Y;`; `//` comments.

    Of steps 5 and 6 it reads `action def`, `requirement def`, `verification def`,
    `use case def`, `concern def`, `viewpoint def` and `view def`; `requirement`,
    `verification`, `view`, `action` and `subject` usages, and `actor` and `stakeholder` usages
    (part usages, as in OpenSysML); an `objective { … }` in a case, holding a `doc` and
    `verify r;` or `verify requirement v : R;`; `satisfy r by p;`, `satisfy r;` and
    `satisfy requirement x : R by p;`, each name plain or qualified, where a `satisfy` or a
    `verify` of anything but a requirement usage, and a `by` of a definition, are problems, as
    in OpenSysML; `expose X::*;` (and `X::**`, `X`), whose name is resolved; `@Mage::Source {
    path = "…"; quote = "…"; }`, `@Mage::NotVerifying { path = "…"; reason = "…"; }` and
    `@Mage::NotAUseCase { way = "…"; reason = "…"; }`, `@Mage::Crossing { other = "…";
    direction = "…"; through = "…"; definition = "…"; reason = "…"; }` and `@Mage::Separate {
    one = "…"; other = "…"; reason = "…"; }` (in an element), and `@Mage::Specification`,
    `@Mage::Property` and `@Mage::NotSpecified` with string features, written in an element (it is
    what they are about) or as `@Mage::X about A::B, C { … }` (each name resolved from where it is
    written).

    Of the views MAGE's generator writes (`STEP_6_VIEWS`) it reads, in a `view` usage, each
    `expose`, the generator's one filter of the parts (`filter (@SysML::PartDefinition or
    @SysML::PartUsage) and not @SysML::ConnectionUsage;`; any other filter is a problem) and
    `render Views::…;`, a rendering usage named after its rendering, as in OpenSysML. `render`
    draws a view by its `render` (`asTreeDiagram`, `asInterconnectionDiagram`,
    `asElementTable`) or, with none, by its definition (`ActionFlowView`, `CaseView`); it shows
    what each `expose` selects (the members of `X::*`, or `X` and everything below it), the
    filter applied, and, in an interconnection of one `expose`, the part usages of its
    definition with their ports and the connections between them. It draws less than OpenSysML
    (no usage's type followed into its definition), never an element the model does not hold.

    A qualified name declared twice outside a library package is a problem at the second (a
    package in two files and an alias among them).

    `edit` writes the text OpenSysML's editor writes for each form it supports (`AddPart`,
    `AddPartDef`, `AddPackage`, `AddPort`, `AddBind` and `AddConnection`; the fake reads a bind as
    `bind a = b;` and as the editor's `binding bind a = b;`), edits a document at a time and
    judges the model it leaves with its own reader. A `doc` the editor would write over several
    lines, or none, is a problem that names it.

    It resolves names through the enclosing namespaces and their imports, the declared packages
    and the standard libraries `ScalarValues`, `ISQ` and `SI`, and those of the views (`Views`,
    `StandardViewDefinitions`, `SysML`, `OpenSysMLRenderings`); it does not read inheritance,
    redefinition, subsetting, enum literals, multiplicities or values. Any other shape (an unnamed
    connection or dependency, a usage's `:>`, an end through an inherited feature, a statement
    outside every element, an objective outside a case, a `verify` outside an objective, a
    `not satisfy`, a `by` through a chain of features) is a problem that names it, never a
    wrong fact.

    Of `ModelFacts` it fills every field but two: `steps` and `successions` stay `()`, because it
    reads no step or succession (an action definition's attributes it does read). It reads a
    `perform` with its action definition and the port each value names, as the real tool does
    (`perform action a : A { in port p = x; }`, with or without a type, a value or a body). A rule
    that reads steps or successions is tested with facts built by hand, and its reading with the
    real tool. An `import` is read by plain or
    qualified name only (an alias or a quoted name is a problem that names it), and its `library` is
    true for anything below a library root, a member of a standard library (`ScalarValues::Real`)
    among them (the real tool agrees, through the member's `isLibraryElement`). A directed
    feature is conjugated when its type is written `~T`.
    """

    async def check(self, documents: Sequence[SysmlDocument]) -> tuple[SysmlProblem, ...]:
        return _read(documents).problems

    async def facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
        model = _valid(documents)
        return ModelFacts(
            elements=tuple(
                ModelElement(
                    qualified_name=e.qualified_name,
                    kind=_KINDS.get(e.keyword, "other"),
                    document=e.document,
                    doc=e.doc,
                    element_id=e.element_id,
                    realizations=tuple(e.realizations),
                    unassigned=tuple(e.unassigned),
                    sources=tuple(e.sources),
                    planned=tuple(e.planned),
                )
                for e in model.elements
                if not e.library
            ),
            libraries=model.libraries,
            joinings=model.joinings,
            dependencies=model.dependencies,
            references=model.references,
            ports=model.ports,
            binds=model.binds,
            not_connected=model.not_connected,
            cases=model.cases,
            directed=model.directed,
            satisfactions=model.satisfactions,
            not_verifying=model.not_verifying,
            attributes=model.attributes,
            not_use_cases=model.not_use_cases,
            performs=model.performs,
            imports=model.imports,
            crossing_answers=model.crossing_answers,
            separations=model.separations,
            specifications=model.specifications,
            property_marks=model.property_marks,
            not_specified=model.not_specified,
            top_members=model.top_members,
            no_requirements=model.no_requirements,
            way_ins=model.way_ins,
            not_ways_in=model.not_ways_in,
            exit_ties=model.exit_ties,
            exits_not_modelled=model.exits_not_modelled,
        )

    async def add_ids(
        self, documents: Sequence[SysmlDocument], *, project_id: str, new_id: Callable[[], str]
    ) -> tuple[SysmlDocument, ...]:
        model = _valid(documents)
        result: list[SysmlDocument] = []
        for document in documents:
            edits: list[tuple[int, int, str]] = []
            for e in model.elements:
                if e.document != document.path or e.library:
                    continue
                if e.keyword == "package" and e.project_id is None:
                    member = f'@{_PROJECT_REF} {{ projectId = "{project_id}"; }}'
                elif e.element_id is None and (
                    e.keyword.endswith(" def") or e.keyword in _IDENTIFIED_USAGES
                ):
                    member = f'@{_ELEMENT_ID} {{ id = "{new_id()}"; }}'
                else:
                    continue
                edits.append(_member(e, document.text, member))
            text = document.text
            for offset, length, inserted in sorted(edits, reverse=True):
                text = text[:offset] + inserted + text[offset + length :]
            result.append(replace(document, text=text))
        return tuple(result)

    async def edit(
        self, documents: Sequence[SysmlDocument], edits: Sequence[ModelEdit]
    ) -> tuple[SysmlDocument, ...]:
        _valid(documents)
        texts = {d.path: d.text for d in documents}
        by_document: dict[str, list[ModelEdit]] = {}
        for edit in edits:
            by_document.setdefault(edit.document, []).append(edit)
        for path, group in by_document.items():
            texts[path] = _edited(texts, path, group)
        return tuple(SysmlDocument(path, text) for path, text in texts.items())

    async def close(self) -> None:
        return None

    async def render(self, documents: Sequence[SysmlDocument], view: str) -> view_data.RenderedView:
        model = _valid(documents)
        selected = next((e for e in model.elements if e.qualified_name == view), None)
        if selected is None:
            raise view_data.ViewNotRendered(view, f"no view named {view}")
        if selected.keyword != "view":
            raise view_data.ViewNotRendered(view, "not a view")
        kind = _kind_of(selected)
        if kind is None:
            raise view_data.ViewNotRendered(
                view, f"unsupported rendering: {selected.rendering or 'none'}"
            )
        elements: list[_Element] = []
        notices: list[str] = []
        for exposed, depth in selected.exposes:
            root = exposed.resolved or exposed.name
            found = [e for e in model.elements if _exposes(root, depth, e)]
            if not found:
                notices.append(f"the view exposes nothing in {root}; the rendering is empty")
            shown = {e.qualified_name for e in elements}
            elements.extend(e for e in found if e.qualified_name not in shown)
        if selected.filtered:
            elements = [e for e in elements if e.keyword in _FILTERED]
        if kind == "table":
            rows = tuple((e.qualified_name, e.keyword, _type(e) or "", "") for e in elements)
            columns = ("Element", "Kind", "Type", "Declared in")
            return view_data.RenderedView(view, kind, (), (), columns, rows, tuple(notices))
        root = None
        if kind == "interconnection":
            if len(selected.exposes) != 1:
                raise view_data.ViewNotRendered(view, "the fake draws an interconnection of one")
            root = selected.exposes[0][0].resolved
            elements = [
                e
                for e in elements
                if e.qualified_name == root
                or (e.keyword == "part" and e.owner and e.owner.qualified_name == root)
            ]
        ids = {e.qualified_name: f"n{i}" for i, e in enumerate(elements)}

        def ports(element: _Element) -> tuple[view_data.ViewPort, ...]:
            if kind != "interconnection":
                return ()
            owners = {element.qualified_name}
            if element.type and element.type.resolved:
                owners.add(element.type.resolved)
            return tuple(
                view_data.ViewPort(p.qualified_name.rsplit("::", 1)[-1], p.qualified_name)
                for p in model.elements
                if p.keyword == "port" and p.owner and p.owner.qualified_name in owners
            )

        nodes = tuple(
            view_data.ViewNode(
                id=ids[e.qualified_name],
                name=e.qualified_name.rsplit("::", 1)[-1],
                kind=e.keyword,
                type=_type(e),
                qualified_name=e.qualified_name,
                owner=ids.get(e.owner.qualified_name) if e.owner else None,
                ports=ports(e),
            )
            for e in elements
        )
        edges = tuple(
            view_data.ViewEdge(
                ids[e.owner.qualified_name], ids[e.qualified_name], "composition", None, None, None
            )
            for e in elements
            if e.keyword == "part" and e.owner and e.owner.qualified_name in ids
        )
        if root is not None:
            connections: list[view_data.ViewEdge] = []
            by_name = {n.qualified_name: n for n in nodes}
            for joining in model.elements:
                if joining.keyword != "connection" or not joining.owner or not joining.ends:
                    continue
                if joining.owner.qualified_name != root:
                    continue
                ends: list[tuple[str, str | None]] = []
                for end in joining.ends:
                    part, _, port = end.partition(".")
                    node = by_name[f"{root}::{part}"]
                    port_id = next(
                        (f"{node.id}.{i}" for i, p in enumerate(node.ports) if p.name == port),
                        None,
                    )
                    ends.append((node.id, port_id))
                connections.append(
                    view_data.ViewEdge(
                        ends[0][0], ends[1][0], "connection", None, ends[0][1], ends[1][1]
                    )
                )
            edges = tuple(connections)
        return view_data.RenderedView(view, kind, nodes, edges, (), (), tuple(notices))


MAGE_LIBRARY = """\
library package Mage {
    metadata def Realization {
        attribute path : ScalarValues::String;
    }

    metadata def Unassigned {
        attribute path : ScalarValues::String;
    }

    metadata def Planned {
        attribute target : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def NotConnected {
        attribute one : ScalarValues::String;
        attribute other : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def NotInGraph {
        attribute reason : ScalarValues::String;
    }

    metadata def Source {
        attribute path : ScalarValues::String;
        attribute quote : ScalarValues::String;
    }

    metadata def NotVerifying {
        attribute path : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def NotAUseCase {
        attribute way : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Crossing {
        attribute other : ScalarValues::String;
        attribute direction : ScalarValues::String;
        attribute through : ScalarValues::String;
        attribute definition : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Separate {
        attribute one : ScalarValues::String;
        attribute other : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Specification {
        attribute path : ScalarValues::String;
        attribute module : ScalarValues::String;
        attribute config : ScalarValues::String;
    }

    metadata def Property {
        attribute module : ScalarValues::String;
        attribute operator : ScalarValues::String;
        attribute unstated : ScalarValues::String;
    }

    metadata def NotSpecified {
        attribute reason : ScalarValues::String;
    }

    metadata def Verdict {
        attribute config : ScalarValues::String;
        attribute result : ScalarValues::String;
        attribute property : ScalarValues::String;
        attribute states : ScalarValues::Integer;
        attribute trace : ScalarValues::String;
        attribute assumptions : ScalarValues::String;
        attribute deadline : ScalarValues::Real;
    }

    metadata def NoRequirements {
        attribute path : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def WayIn {
        attribute path : ScalarValues::String;
        attribute symbol : ScalarValues::String;
    }

    metadata def NotAWayIn {
        attribute path : ScalarValues::String;
        attribute symbol : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }

    metadata def Exit {
        attribute line : ScalarValues::Integer;
        attribute symbol : ScalarValues::String;
        attribute step : ScalarValues::String;
    }

    metadata def ExitNotModelled {
        attribute line : ScalarValues::Integer;
        attribute symbol : ScalarValues::String;
        attribute reason : ScalarValues::String;
    }
}
"""
"""MAGE's library as the contract uses it. `mage_core` cannot import `mage_modeling`, so a test in
`mage_modeling` holds this equal to `mage_modeling.library.MAGE_SYSML`."""

BOOKSHOP = """\
package Bookshop {
    part def Bookshop {
        part payments : Payments::Payments;
    }
}
"""

PAYMENTS = """\
package Payments {
    part def Payments {
        doc /* Takes payment. */
        @Mage::Realization { path = "services/payments/**"; }
        port charges : ChargePort;
    }
    port def ChargePort {
        in item amount : ScalarValues::Real;
    }
}
"""

DOCUMENTS = (
    SysmlDocument("Mage.sysml", MAGE_LIBRARY),
    SysmlDocument("Bookshop.sysml", BOOKSHOP),
    SysmlDocument("Bookshop/Payments.sysml", PAYMENTS),
)

PROJECT = "bookshop"

_TOP_IMPORT = "private import ScalarValues::*;\n"
UNNAMED_AT_ONE_PLACE = (
    SysmlDocument("Shop.sysml", _TOP_IMPORT + "package Shop {\n    part def Shop;\n}\n"),
    SysmlDocument(
        "Shop/Billing.sysml", _TOP_IMPORT + "package Billing {\n    part def Billing;\n}\n"
    ),
)
"""Two documents that each open with an import at their top, an element with no name at the
first place of each: OpenSysML parses them and cannot convert the model they make."""


def with_text(documents: Sequence[SysmlDocument], path: str, text: str) -> list[SysmlDocument]:
    """`documents` with the text of the one at `path` replaced."""
    return [replace(d, text=text) if d.path == path else d for d in documents]


def _with_import(statement: str) -> list[SysmlDocument]:
    """`DOCUMENTS` with `statement` as the first member of the Bookshop package."""
    return with_text(
        DOCUMENTS,
        "Bookshop.sysml",
        BOOKSHOP.replace("package Bookshop {\n", f"package Bookshop {{\n    {statement}\n"),
    )


def element(facts: ModelFacts, qualified_name: str) -> ModelElement:
    """The one element of `facts` named `qualified_name`."""
    (found,) = [e for e in facts.elements if e.qualified_name == qualified_name]
    return found


def case_of(facts: ModelFacts, qualified_name: str) -> Case:
    """The one case of `facts` named `qualified_name`."""
    (found,) = [c for c in facts.cases if c.qualified_name == qualified_name]
    return found


class Ids:
    """A `new_id` for `add_ids` that counts its calls: `id-1`, `id-2`, …"""

    def __init__(self) -> None:
        self.given: list[str] = []

    def __call__(self) -> str:
        self.given.append(f"id-{len(self.given) + 1}")
        return self.given[-1]


def with_document(documents: Sequence[SysmlDocument], path: str, text: str) -> list[SysmlDocument]:
    """`documents` with one more document, at `path`, last."""
    return [*documents, SysmlDocument(path, text)]


def _payments(after_charges: str = "", at_end: str = "") -> list[SysmlDocument]:
    """The contract's model with `after_charges` added after `Payments::Payments::charges` (line
    5, so its first line is 6) and `at_end` before the package's closing brace (line 10, after
    the lines of `after_charges`)."""
    text = PAYMENTS.replace(
        "        port charges : ChargePort;\n",
        f"        port charges : ChargePort;\n{after_charges}",
    ).removesuffix("}\n")
    return with_text(DOCUMENTS, "Bookshop/Payments.sysml", f"{text}{at_end}}}\n")


def specified(statements: str) -> list[SysmlDocument]:
    """The contract's model with two action definitions in `Payments` (`Charge`, with a step
    `askInvoice`, and `Refund`) and the package `Specs`, in its own file, holding `statements`
    (its first line is 2)."""
    return with_document(
        _payments(
            at_end="    action def Charge {\n        action askInvoice;\n    }\n"
            "    action def Refund;\n"
        ),
        "Bookshop/Specs.sysml",
        f"package Specs {{\n{statements}}}\n",
    )


REPEATED_NAMES: dict[str, list[SysmlDocument]] = {
    "two usages of one kind in a definition": _payments("        port charges : ChargePort;\n"),
    "two definitions in a package": _payments(
        at_end="    part def Ledger { doc /* Books. */ }\n"
        "    part def Ledger { doc /* Books. */ }\n"
    ),
    "a port and an attribute": _payments("        attribute charges : ScalarValues::Integer;\n"),
    "a port and a part": _payments(
        "        part charges : Ledger;\n", at_end="    part def Ledger { doc /* Books. */ }\n"
    ),
    "two attributes, neither given an id": _payments(
        "        attribute size : ScalarValues::Integer;\n"
        "        attribute size : ScalarValues::Integer;\n"
    ),
    "a package in two files": with_document(
        DOCUMENTS,
        "Bookshop/Refunds.sysml",
        "package Payments {\n    part def Refunds { doc /* Refunds. */ }\n}\n",
    ),
    "an alias of a member's name": _payments(at_end="    alias ChargePort for Payments;\n"),
    "two aliases of one name": _payments(
        at_end="    alias Pay for Payments;\n    alias Pay for Payments;\n"
    ),
}
"""Models in which a name is declared twice in one namespace. MAGE's edit names an element by its
qualified name, so it cannot tell such declarations apart."""

DISTINCT_NAMES: dict[str, list[SysmlDocument]] = {
    "the contract's model": list(DOCUMENTS),
    "one name in two namespaces": _payments(
        at_end="    part def Refunds {\n"
        "        doc /* Refunds. */\n"
        "        port charges : ChargePort;\n"
        "    }\n"
    ),
    "a name repeated inside a library package": with_text(
        DOCUMENTS,
        "Mage.sysml",
        MAGE_LIBRARY.removesuffix("}\n") + "    metadata def Tag;\n    metadata def Tag;\n}\n",
    ),
    "an alias of a name of its own": _payments(at_end="    alias Pay for Payments;\n"),
}
"""Models whose every namespace declares each name once, outside a library package."""

TIE_BOOKSHOP = """\
package Bookshop {
    part def Bookshop {
        doc /* Sells books. */
        part payments : Payments::Payments;
        part billing : Billing::Billing;
        part checks : Checks::Checks;
        port outside : Billing::InvoicePort;
@@IN_BOOKSHOP@@    }
@@IN_PACKAGE@@}
"""

TIE_PAYMENTS = """\
package Payments {
    part def Payments {
        doc /* Takes payment. */
        port invoices : ~Billing::InvoicePort;
        port api : Api;
    }
    port def Api {
        doc /* What payments offer. */
        port requests : ~Billing::InvoicePort;
    }
    item def Paid :> Billing::Invoice;
}
"""

TIE_BILLING = """\
package Billing {
    part def Billing {
        doc /* Issues invoices. */
        port invoices : InvoicePort;
    }
    port def InvoicePort {
        doc /* Invoices asked for. */
        in item invoice : Invoice;
    }
    item def Invoice;
}
"""

TIE_CHECKS = """\
package Checks {
    part def Checks {
        doc /* Checks the shop. */
    }
}
"""

TIE_REFERENCES = (
    ("Billing::Billing::invoices", "Billing::InvoicePort"),
    ("Billing::InvoicePort::invoice", "Billing::Invoice"),
    ("Bookshop::Bookshop::billing", "Billing::Billing"),
    ("Bookshop::Bookshop::checks", "Checks::Checks"),
    ("Bookshop::Bookshop::outside", "Billing::InvoicePort"),
    ("Bookshop::Bookshop::payments", "Payments::Payments"),
    ("Payments::Api::requests", "Billing::InvoicePort"),
    ("Payments::Paid", "Billing::Invoice"),
    ("Payments::Payments::api", "Payments::Api"),
    ("Payments::Payments::invoices", "Billing::InvoicePort"),
)
"""Every reference of `ties()` between the model's own declarations, sorted."""


def ties(in_bookshop: str = "", in_package: str = "") -> list[SysmlDocument]:
    """A model of four parts for what a model ties: `Bookshop::Bookshop`, with the part usages
    `payments`, `billing` and `checks` and its own port `outside`, and the three definitions
    that type them, a file each. `in_bookshop` is added at the end of `Bookshop::Bookshop`, and
    `in_package` at the end of the package `Bookshop`."""
    bookshop = TIE_BOOKSHOP.replace("@@IN_BOOKSHOP@@", in_bookshop).replace(
        "@@IN_PACKAGE@@", in_package
    )
    return [
        SysmlDocument("Mage.sysml", MAGE_LIBRARY),
        SysmlDocument("Bookshop.sysml", bookshop),
        SysmlDocument("Bookshop/Payments.sysml", TIE_PAYMENTS),
        SysmlDocument("Bookshop/Billing.sysml", TIE_BILLING),
        SysmlDocument("Bookshop/Checks.sysml", TIE_CHECKS),
    ]


INVOICING = "        connection invoicing connect payments.invoices to billing.invoices;\n"

ACTING_BILLING = TIE_BILLING.replace(
    "    item def Invoice;\n",
    "    item def Invoice;\n"
    "    action def IssueInvoice {\n"
    "        doc /* Issues the invoice. */\n"
    "        in port invoices : InvoicePort;\n"
    "    }\n",
)
"""The package `Billing` of `ties()` with an action definition, the way in its part performs."""

ISSUING = (
    "        perform action issueInvoice : IssueInvoice {\n"
    "            in port invoices = Billing::invoices;\n"
    "        }\n"
)
"""The toy's perform of `IssueInvoice`, as the editor writes it in `Billing::Billing`."""

VERIFYING = """\
package PaymentsVerification {
    verification def NoObjective {
        doc /* No objective. */
        subject payments : Payments::Payments;
    }
    verification def OneLine {
        doc /* An objective on one line. */
        subject payments : Payments::Payments;
        objective { verify BookshopRequirements::noDoubleCharge; }
    }
    verification def Empty {
        doc /* An empty objective. */
        subject payments : Payments::Payments;
        objective { }
    }
    verification def Aimed {
        doc /* An objective with a doc. */
        subject payments : Payments::Payments;
        objective { doc /* the aim */ }
    }
    verification def Bare;
}
"""
"""Five cases of `PaymentsVerification` that hold an objective in every shape the editor meets."""

STEP_5_BOOKSHOP = """\
package Bookshop {
    part def Bookshop {
        doc /* Sells books. */
        part payments : Payments::Payments;
        satisfy BookshopRequirements::refundIsRecorded by payments;
        satisfy BookshopRequirements::orderIsPaid;
    }
}

package BookshopContext {
    part def Customer {
        doc /* Buys books. */
    }
    part def CardProvider {
        doc /* Charges cards. */
    }
}
"""

STEP_5_PAYMENTS = """\
package Payments {
    part def Payments {
        doc /* Takes payment. */
        @Mage::Realization { path = "services/payments/**"; }
    }
    action def ChargeOrder {
        doc /* Charges an order. */
    }
    action def Refund {
        doc /* Refunds an order. */
    }
    action def Settle {
        doc /* Settles the day's charges. */
    }
}
"""

STEP_5_VERIFICATION = """\
package PaymentsVerification {
    verification def ChargeTwiceIsRefused {
        doc /* A second charge of an order is refused, and its refund recorded. */
        @Mage::Realization { path = "tests/test_payments.py"; }
        subject payments : Payments::Payments;
        objective {
            verify requirement refunded : BookshopRequirements::RefundIsRecorded;
            verify BookshopRequirements::noDoubleCharge;
        }
    }
    @Mage::NotVerifying { path = "tests/conftest.py"; reason = "it holds fixtures only"; }
}
"""

STEP_5_REQUIREMENTS = """\
package BookshopRequirements {
    requirement def NoDoubleCharge {
        doc /* The system shall charge an order at most once. */
        @Mage::Source { path = "docs/requirements.md"; quote = "An order is charged once."; }
    }
    requirement def RefundIsRecorded {
        doc /* The system shall record every refund. */
        @Mage::Source { path = "tests/test_payments.py"; quote = "test_a_refund_is_recorded"; }
        @Mage::Source { path = "docs/requirements.md"; quote = "Refunds are recorded."; }
    }
    requirement def OrderIsPaid {
        doc /* The system shall take payment for every order. */
    }
    requirement noDoubleCharge : NoDoubleCharge;
    requirement refundIsRecorded : RefundIsRecorded;
    requirement orderIsPaid : OrderIsPaid;
    satisfy noDoubleCharge by Bookshop::Bookshop::payments;
    satisfy requirement paid : OrderIsPaid by Bookshop::Bookshop::payments;
    use case def PayForOrder {
        doc /* The customer pays for an order, and is refunded when it fails. */
        subject shop : Bookshop::Bookshop;
        actor customer : BookshopContext::Customer;
        actor provider : BookshopContext::CardProvider;
        objective { doc /* The order is paid. */ }
        action refund : Payments::Refund;
        action charge : Payments::ChargeOrder;
    }
    concern def FairCharges {
        doc /* Customers are never charged twice. */
        subject shop : Bookshop::Bookshop;
        stakeholder customer : BookshopContext::Customer;
    }
    @Mage::NotAUseCase { way = "Payments::Settle"; reason = "only a timer starts it"; }
@@AT_END@@}
"""

STEP_5_VIEWS = """\
package BookshopViews {
    viewpoint def Coverage {
        doc /* What each requirement is met by. */
    }
    view def RequirementsTable {
        doc /* The requirements, in a table. */
        satisfy requirement coverage : Coverage;
    }
    view requirements : RequirementsTable {
        expose BookshopRequirements::*;
    }
}
"""


def step_5(at_end: str = "") -> list[SysmlDocument]:
    """A model of the forms of steps 5 and 6 (requirements and views design, sections 4.2 to 4.6),
    each a file as the steps write them: the system with its context, the part `Payments` with
    three action definitions, its verification case, the requirements with a use case and a
    concern, and the views. `at_end` is added at the end of the package `BookshopRequirements`
    (its first line is line 34)."""
    return [
        SysmlDocument("Mage.sysml", MAGE_LIBRARY),
        SysmlDocument("Bookshop.sysml", STEP_5_BOOKSHOP),
        SysmlDocument("Bookshop/Payments.sysml", STEP_5_PAYMENTS),
        SysmlDocument("Bookshop/PaymentsVerification.sysml", STEP_5_VERIFICATION),
        SysmlDocument(
            "Bookshop/Requirements.sysml", STEP_5_REQUIREMENTS.replace("@@AT_END@@", at_end)
        ),
        SysmlDocument("Bookshop/Views.sysml", STEP_5_VIEWS),
    ]


STEP_5_KINDS: dict[str, ElementKind] = {
    "Bookshop": "package",
    "Bookshop::Bookshop": "part def",
    "Bookshop::Bookshop::payments": "part",
    "BookshopContext": "package",
    "BookshopContext::Customer": "part def",
    "BookshopContext::CardProvider": "part def",
    "Payments": "package",
    "Payments::Payments": "part def",
    "Payments::ChargeOrder": "action def",
    "Payments::Refund": "action def",
    "Payments::Settle": "action def",
    "PaymentsVerification": "package",
    "PaymentsVerification::ChargeTwiceIsRefused": "verification def",
    "PaymentsVerification::ChargeTwiceIsRefused::payments": "reference",  # its subject
    "BookshopRequirements": "package",
    "BookshopRequirements::NoDoubleCharge": "requirement def",
    "BookshopRequirements::RefundIsRecorded": "requirement def",
    "BookshopRequirements::OrderIsPaid": "requirement def",
    "BookshopRequirements::noDoubleCharge": "requirement",
    "BookshopRequirements::refundIsRecorded": "requirement",
    "BookshopRequirements::orderIsPaid": "requirement",
    "BookshopRequirements::paid": "other",  # a `satisfy` with a name
    "BookshopRequirements::PayForOrder": "use case def",
    "BookshopRequirements::PayForOrder::shop": "reference",
    "BookshopRequirements::PayForOrder::customer": "part",  # an actor is a part usage
    "BookshopRequirements::PayForOrder::provider": "part",
    "BookshopRequirements::PayForOrder::refund": "action",
    "BookshopRequirements::PayForOrder::charge": "action",
    "BookshopRequirements::FairCharges": "concern def",
    "BookshopRequirements::FairCharges::shop": "reference",
    "BookshopRequirements::FairCharges::customer": "part",  # a stakeholder is a part usage
    "BookshopViews": "package",
    "BookshopViews::Coverage": "viewpoint def",
    "BookshopViews::RequirementsTable": "view def",
    "BookshopViews::RequirementsTable::coverage": "other",
    "BookshopViews::requirements": "view",
}
"""Every element of `step_5()` with its kind: what neither an objective nor a `verify` adds."""

STEP_5_REFERENCES = (
    ("Bookshop::Bookshop::payments", "Payments::Payments"),
    ("BookshopRequirements::FairCharges::customer", "BookshopContext::Customer"),
    ("BookshopRequirements::FairCharges::shop", "Bookshop::Bookshop"),
    ("BookshopRequirements::PayForOrder::charge", "Payments::ChargeOrder"),
    ("BookshopRequirements::PayForOrder::customer", "BookshopContext::Customer"),
    ("BookshopRequirements::PayForOrder::provider", "BookshopContext::CardProvider"),
    ("BookshopRequirements::PayForOrder::refund", "Payments::Refund"),
    ("BookshopRequirements::PayForOrder::shop", "Bookshop::Bookshop"),
    ("BookshopRequirements::noDoubleCharge", "BookshopRequirements::NoDoubleCharge"),
    ("BookshopRequirements::orderIsPaid", "BookshopRequirements::OrderIsPaid"),
    ("BookshopRequirements::paid", "BookshopRequirements::OrderIsPaid"),
    ("BookshopRequirements::refundIsRecorded", "BookshopRequirements::RefundIsRecorded"),
    ("BookshopViews::RequirementsTable::coverage", "BookshopViews::Coverage"),
    ("BookshopViews::requirements", "BookshopViews::RequirementsTable"),
    # `verify requirement refunded : …` in the unnamed objective: the case is the nearest name
    ("PaymentsVerification::ChargeTwiceIsRefused", "BookshopRequirements::RefundIsRecorded"),
    ("PaymentsVerification::ChargeTwiceIsRefused::payments", "Payments::Payments"),
)
"""Every reference of `step_5()`, sorted: a `satisfy`, a `verify` of a usage and an `expose` make
none."""

STEP_5_IDENTIFIED = frozenset(
    {
        "Bookshop::Bookshop",
        "Bookshop::Bookshop::payments",
        "BookshopContext::CardProvider",
        "BookshopContext::Customer",
        "BookshopRequirements::FairCharges",
        "BookshopRequirements::FairCharges::customer",
        "BookshopRequirements::NoDoubleCharge",
        "BookshopRequirements::OrderIsPaid",
        "BookshopRequirements::PayForOrder",
        "BookshopRequirements::PayForOrder::customer",
        "BookshopRequirements::PayForOrder::provider",
        "BookshopRequirements::RefundIsRecorded",
        "BookshopViews::Coverage",
        "BookshopViews::RequirementsTable",
        "Payments::ChargeOrder",
        "Payments::Payments",
        "Payments::Refund",
        "Payments::Settle",
        "PaymentsVerification::ChargeTwiceIsRefused",
    }
)
"""What `add_ids` gives an id in `step_5()`: every definition, and the part usages (an actor and a
stakeholder are part usages); no requirement, view, subject or action usage, and no `satisfy`."""

STEP_6_VIEWS = """\
package BookshopViews {
    view parts : StandardViewDefinitions::GeneralView {
        expose Bookshop::**;
        filter (@SysML::PartDefinition or @SysML::PartUsage) and not @SysML::ConnectionUsage;
        render Views::asTreeDiagram;
    }

    view insideBookshop : StandardViewDefinitions::InterconnectionView {
        expose Bookshop::Bookshop;
        render Views::asInterconnectionDiagram;
    }

    view actionsPayments : StandardViewDefinitions::ActionFlowView {
        expose Payments::ChargeOrder;
        expose Payments::Refund;
        expose Payments::Settle;
    }

    view useCases : OpenSysMLRenderings::CaseView {
        expose BookshopRequirements::PayForOrder;
    }

    view requirements : StandardViewDefinitions::GridView {
        expose BookshopRequirements::NoDoubleCharge;
        expose BookshopRequirements::OrderIsPaid;
        expose BookshopRequirements::RefundIsRecorded;
        render Views::asElementTable;
    }
}
"""
"""The views document MAGE's views generator writes over `step_5()` without its own views (a test
in `mage_modeling` holds them equal, as `mage_core` cannot import the generator): view usages
typed by the standard view definitions, with `expose`, `filter` and `render` lines."""


def step_6() -> list[SysmlDocument]:
    """`step_5()` with its views as the views generator writes them (`STEP_6_VIEWS`)."""
    return with_text(step_5(), "Bookshop/Views.sysml", STEP_6_VIEWS)


STEP_6_VIEW_KINDS: dict[str, ElementKind] = {
    "BookshopViews": "package",
    "BookshopViews::parts": "view",
    "BookshopViews::parts::asTreeDiagram": "other",  # a `render` is a rendering usage
    "BookshopViews::insideBookshop": "view",
    "BookshopViews::insideBookshop::asInterconnectionDiagram": "other",
    "BookshopViews::actionsPayments": "view",
    "BookshopViews::useCases": "view",
    "BookshopViews::requirements": "view",
    "BookshopViews::requirements::asElementTable": "other",
}
"""Every element of `STEP_6_VIEWS` with its kind."""

STEP_6_RENDERINGS = {
    "BookshopViews::parts": "tree",
    "BookshopViews::insideBookshop": "interconnection",
    "BookshopViews::actionsPayments": "action",
    "BookshopViews::useCases": "case",
    "BookshopViews::requirements": "table",
}
"""The kind each view of `STEP_6_VIEWS` renders as: by its `render`, or, with none, by its
definition."""

STEP_6_EXPOSED = {
    "BookshopViews::parts": ("Bookshop::Bookshop", "Bookshop::Bookshop::payments"),
    "BookshopViews::insideBookshop": ("Bookshop::Bookshop", "Bookshop::Bookshop::payments"),
    "BookshopViews::actionsPayments": (
        "Payments::ChargeOrder",
        "Payments::Refund",
        "Payments::Settle",
    ),
    "BookshopViews::useCases": ("BookshopRequirements::PayForOrder",),
    "BookshopViews::requirements": (
        "BookshopRequirements::NoDoubleCharge",
        "BookshopRequirements::OrderIsPaid",
        "BookshopRequirements::RefundIsRecorded",
    ),
}
"""Elements each view of `STEP_6_VIEWS` shows, as a node or as a row's first cell."""


def _performing(perform: str) -> str:
    """A package whose part definition `Owner` writes `perform`, over an action `Act` that takes
    the port `x`."""
    return (
        "package P {\n"
        "    port def Q { }\n"
        "    action def Act {\n"
        "        in port x : Q;\n"
        "    }\n"
        "    part def Owner {\n"
        "        port x : Q;\n"
        f"{perform}\n"
        "    }\n"
        "}\n"
    )


class SysmlToolContract:
    """Behaviour every `SysmlTool` must show: checking a model, reading its facts and adding ids."""

    @pytest.fixture
    def tool(self) -> SysmlTool:
        raise NotImplementedError("override with the tool under test")

    async def test_a_valid_model_has_no_problem(self, tool: SysmlTool) -> None:
        assert await tool.check(DOCUMENTS) == ()

    async def test_an_unresolved_name_is_a_problem_with_its_file_and_line(
        self, tool: SysmlTool
    ) -> None:
        broken = PAYMENTS.replace("port charges : ChargePort;", "port charges : ChargePrt;")

        problems = await tool.check(with_text(DOCUMENTS, "Bookshop/Payments.sysml", broken))

        assert [(p.path, p.line) for p in problems] == [("Bookshop/Payments.sysml", 5)]
        assert "ChargePrt" in problems[0].message

    async def test_an_import_of_a_library_nothing_declares_is_a_problem(
        self, tool: SysmlTool
    ) -> None:
        importing = BOOKSHOP.replace(
            "package Bookshop {\n", "package Bookshop {\n    private import Stripe::*;\n"
        )

        problems = await tool.check(with_text(DOCUMENTS, "Bookshop.sysml", importing))

        assert [(p.path, p.line) for p in problems] == [("Bookshop.sysml", 2)]
        assert "Stripe" in problems[0].message

    async def test_facts_read_a_private_wildcard_import_of_a_library(self, tool: SysmlTool) -> None:
        facts = await tool.facts(_with_import("private import ScalarValues::*;"))

        assert facts.imports == (
            Import("Bookshop", "Bookshop.sysml", "ScalarValues", True, "private", True),
        )

    async def test_facts_read_an_import_of_one_library_member_as_a_library_import(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(_with_import("private import ScalarValues::Real;"))

        assert facts.imports == (
            Import("Bookshop", "Bookshop.sysml", "ScalarValues::Real", False, "private", True),
        )

    async def test_facts_read_an_import_of_one_member_of_the_models_package_as_no_library(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(_with_import("private import Payments::ChargePort;"))

        assert facts.imports == (
            Import("Bookshop", "Bookshop.sysml", "Payments::ChargePort", False, "private", False),
        )

    async def test_facts_read_a_public_import_of_a_model_element_as_no_wildcard(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(_with_import("public import Payments::ChargePort;"))

        assert facts.imports == (
            Import("Bookshop", "Bookshop.sysml", "Payments::ChargePort", False, "public", False),
        )

    async def test_facts_read_a_protected_import_of_a_model_package(self, tool: SysmlTool) -> None:
        inner = BOOKSHOP.replace(
            "package Bookshop {\n",
            "package Bookshop {\n    package Inner {\n        protected import Payments::*;\n"
            "    }\n",
        )

        facts = await tool.facts(with_text(DOCUMENTS, "Bookshop.sysml", inner))

        assert facts.imports == (
            Import("Bookshop::Inner", "Bookshop.sysml", "Payments", True, "protected", False),
        )

    async def test_facts_read_a_recursive_wildcard_import_as_a_wildcard(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(_with_import("private import ScalarValues::**;"))

        assert [(i.imported, i.wildcard) for i in facts.imports] == [("ScalarValues", True)]

    async def test_an_import_in_a_nested_package_has_that_package_as_its_owner(
        self, tool: SysmlTool
    ) -> None:
        nested = BOOKSHOP.replace(
            "package Bookshop {\n",
            "package Bookshop {\n    package Inner {\n        private import ScalarValues::*;\n"
            "    }\n",
        )

        facts = await tool.facts(with_text(DOCUMENTS, "Bookshop.sysml", nested))

        assert [i.owner for i in facts.imports] == ["Bookshop::Inner"]

    async def test_a_model_with_no_import_has_no_import_fact(self, tool: SysmlTool) -> None:
        assert (await tool.facts(DOCUMENTS)).imports == ()

    async def test_facts_list_definitions_with_their_doc_and_patterns(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(DOCUMENTS)

        payments = element(facts, "Payments::Payments")
        assert (payments.kind, payments.document, payments.doc) == (
            "part def",
            "Bookshop/Payments.sysml",
            "Takes payment.",
        )
        assert payments.realizations == ("services/payments/**",)
        assert payments.unassigned == ()
        assert payments.element_id is None
        charge_port = element(facts, "Payments::ChargePort")
        assert (charge_port.kind, charge_port.doc, charge_port.realizations) == (
            "port def",
            None,
            (),
        )

    async def test_facts_list_packages_and_usages_with_their_kind_and_file(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(DOCUMENTS)

        found = {
            name: (element(facts, name).kind, element(facts, name).document)
            for name in ("Bookshop", "Bookshop::Bookshop::payments", "Payments::Payments::charges")
        }
        assert found == {
            "Bookshop": ("package", "Bookshop.sysml"),
            "Bookshop::Bookshop::payments": ("part", "Bookshop.sysml"),
            "Payments::Payments::charges": ("port", "Bookshop/Payments.sysml"),
        }

    async def test_facts_give_an_attribute_and_an_item_usage_their_kinds(
        self, tool: SysmlTool
    ) -> None:
        kinds = _payments(
            at_end="    item def Parcel {\n"
            "        attribute weight : ScalarValues::Real;\n"
            "        item contents : Parcel;\n"
            "    }\n"
        )

        facts = await tool.facts(kinds)

        assert {
            name: element(facts, name).kind
            for name in (
                "Payments::Parcel",
                "Payments::Parcel::weight",
                "Payments::Parcel::contents",
            )
        } == {
            "Payments::Parcel": "item def",
            "Payments::Parcel::weight": "attribute",
            "Payments::Parcel::contents": "item",
        }

    async def test_facts_give_a_cases_subject_the_reference_kind(self, tool: SysmlTool) -> None:
        subject = _payments(
            at_end="    verification def Check {\n        subject sut : Payments;\n    }\n"
        )

        facts = await tool.facts(subject)

        assert element(facts, "Payments::Check::sut").kind == "reference"

    async def test_facts_read_unassigned_patterns(self, tool: SysmlTool) -> None:
        unassigned = BOOKSHOP.replace(
            "    part def Bookshop {\n",
            '    part def Bookshop {\n        @Mage::Unassigned { path = "docs/**"; }\n',
        )

        facts = await tool.facts(with_text(DOCUMENTS, "Bookshop.sysml", unassigned))

        bookshop = element(facts, "Bookshop::Bookshop")
        assert (bookshop.unassigned, bookshop.realizations) == (("docs/**",), ())

    async def test_facts_give_a_port_definitions_directed_features_with_their_types(
        self, tool: SysmlTool
    ) -> None:
        directed = _payments(
            at_end="    item def OrderToPay { doc /* An order. */ }\n"
            "    port def InvoicePort {\n"
            "        in item order : OrderToPay;\n"
            "        out attribute paid : ScalarValues::Boolean;\n"
            "        inout attribute balance : ScalarValues::Real;\n"
            "    }\n"
        )

        facts = await tool.facts(directed)

        assert [d for d in facts.directed if d.owner == "Payments::InvoicePort"] == [
            DirectedFeature(
                "Payments::InvoicePort", "balance", "inout", "attribute", "ScalarValues::Real"
            ),
            DirectedFeature("Payments::InvoicePort", "order", "in", "item", "Payments::OrderToPay"),
            DirectedFeature(
                "Payments::InvoicePort", "paid", "out", "attribute", "ScalarValues::Boolean"
            ),
        ]

    async def test_facts_give_an_action_definitions_port_parameters_with_their_directions(
        self, tool: SysmlTool
    ) -> None:
        action = _payments(
            at_end="    item def OrderToPay { doc /* An order. */ }\n"
            "    action def Charge {\n"
            "        in item order : OrderToPay;\n"
            "        out item receipt : OrderToPay;\n"
            "    }\n"
        )

        facts = await tool.facts(action)

        assert [
            (d.name, d.direction, d.kind) for d in facts.directed if d.owner == "Payments::Charge"
        ] == [
            ("order", "in", "item"),
            ("receipt", "out", "item"),
        ]

    async def test_facts_give_the_bookshops_charge_port_its_one_directed_feature(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(DOCUMENTS)

        assert facts.directed == (
            DirectedFeature("Payments::ChargePort", "amount", "in", "item", "ScalarValues::Real"),
        )

    async def test_a_feature_with_no_direction_is_no_directed_feature(
        self, tool: SysmlTool
    ) -> None:
        plain = _payments(
            at_end="    port def Plain {\n        attribute size : ScalarValues::Real;\n    }\n"
        )

        facts = await tool.facts(plain)

        assert [d for d in facts.directed if d.owner == "Payments::Plain"] == []

    async def test_a_directed_feature_with_no_type_has_none(self, tool: SysmlTool) -> None:
        untyped = _payments(at_end="    port def Loose {\n        in item note;\n    }\n")

        facts = await tool.facts(untyped)

        assert [d for d in facts.directed if d.owner == "Payments::Loose"] == [
            DirectedFeature("Payments::Loose", "note", "in", "item", None)
        ]

    async def test_a_cases_subject_and_actors_are_no_directed_features(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        cases = {c.qualified_name for c in facts.cases}
        assert cases
        assert [d for d in facts.directed if d.owner in cases] == []

    async def test_a_nested_definitions_directed_feature_belongs_to_it_not_to_its_owner(
        self, tool: SysmlTool
    ) -> None:
        nested = _payments(
            at_end="    part def Outer {\n"
            "        port def Inner {\n"
            "            in item x : ScalarValues::Real;\n"
            "        }\n"
            "    }\n"
        )

        facts = await tool.facts(nested)

        assert [(d.owner, d.name) for d in facts.directed if d.name == "x"] == [
            ("Payments::Outer::Inner", "x")
        ]

    async def test_a_port_typed_with_a_tilde_is_a_conjugated_directed_feature(
        self, tool: SysmlTool
    ) -> None:
        conjugated = _payments(
            at_end="    action def Charge {\n"
            "        in port gateway : ~ChargePort;\n"
            "        in port plain : ChargePort;\n"
            "    }\n"
        )

        facts = await tool.facts(conjugated)

        assert [d for d in facts.directed if d.owner == "Payments::Charge"] == [
            DirectedFeature(
                "Payments::Charge", "gateway", "in", "port", "Payments::ChargePort", True
            ),
            DirectedFeature(
                "Payments::Charge", "plain", "in", "port", "Payments::ChargePort", False
            ),
        ]

    async def test_an_attribute_an_action_definition_owns_is_one_of_its_attributes(
        self, tool: SysmlTool
    ) -> None:
        model = _payments(
            at_end="    action def Settle {\n"
            "        attribute tries : ScalarValues::Integer;\n"
            "        attribute ok : ScalarValues::Boolean;\n"
            "        attribute note;\n"
            "    }\n"
            "    part def Ledger {\n"
            "        attribute size : ScalarValues::Integer;\n"
            "    }\n"
        )

        facts = await tool.facts(model)

        assert facts.attributes == (
            ActionAttribute("Payments::Settle", "note", None),
            ActionAttribute("Payments::Settle", "ok", "ScalarValues::Boolean"),
            ActionAttribute("Payments::Settle", "tries", "ScalarValues::Integer"),
        )

    async def test_a_model_with_no_action_attribute_has_none(self, tool: SysmlTool) -> None:
        facts = await tool.facts(DOCUMENTS)

        assert facts.attributes == ()

    async def test_facts_of_an_invalid_model_raise(self, tool: SysmlTool) -> None:
        broken = with_text(
            DOCUMENTS,
            "Bookshop/Payments.sysml",
            PAYMENTS.replace("port charges : ChargePort;", "port charges : ChargePrt;"),
        )

        with pytest.raises(SysmlInvalid) as raised:
            await tool.facts(broken)

        assert raised.value.problems == await tool.check(broken)

    async def test_a_library_that_no_document_declares_is_reported(self, tool: SysmlTool) -> None:
        facts = await tool.facts(DOCUMENTS)

        assert facts.libraries == frozenset({"ScalarValues"})

    async def test_the_mage_library_is_used_but_is_no_element_of_the_model(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(DOCUMENTS)

        assert {e.document for e in facts.elements} == {"Bookshop.sysml", "Bookshop/Payments.sysml"}
        assert "Mage" not in facts.libraries

    async def test_the_model_of_requirements_cases_and_views_is_valid(
        self, tool: SysmlTool
    ) -> None:
        assert await tool.check(step_5()) == ()

        facts = await tool.facts(step_5())

        assert facts.libraries == frozenset({"ScalarValues"})

    async def test_facts_give_each_declaration_of_steps_5_and_6_its_kind(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert {e.qualified_name: e.kind for e in facts.elements} == STEP_5_KINDS

    async def test_the_references_of_cases_and_requirements_are_their_usages_types(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert facts.references == STEP_5_REFERENCES

    async def test_facts_read_the_sources_of_an_element_in_source_order(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert element(facts, "BookshopRequirements::RefundIsRecorded").sources == (
            Source("tests/test_payments.py", "test_a_refund_is_recorded"),
            Source("docs/requirements.md", "Refunds are recorded."),
        )
        assert element(facts, "BookshopRequirements::NoDoubleCharge").sources == (
            Source("docs/requirements.md", "An order is charged once."),
        )
        assert element(facts, "BookshopRequirements::OrderIsPaid").sources == ()

    async def test_a_case_cites_a_tests_line_whose_double_quotes_are_escaped(
        self, tool: SysmlTool
    ) -> None:
        """A verification case cites the line its test observes on (`mtk-dq6.51`), and a test's
        line holds string literals: `\\"` in a SysML string is a double quote."""
        cited = (
            '        @Mage::Source { path = "tests/test_payments.py"; '
            'quote = "assert ok == \\"C:\\\\yes\\""; }\n'
        )
        documents = [
            replace(
                d,
                text=d.text.replace(
                    '        @Mage::Realization { path = "tests/test_payments.py"; }\n'
                    "        subject payments",
                    '        @Mage::Realization { path = "tests/test_payments.py"; }\n'
                    + cited
                    + "        subject payments",
                ),
            )
            for d in step_5()
        ]

        facts = await tool.facts(documents)

        assert element(facts, "PaymentsVerification::ChargeTwiceIsRefused").sources == (
            Source("tests/test_payments.py", 'assert ok == "C:\\yes"'),
        )

    async def test_a_value_a_source_leaves_out_is_empty(self, tool: SysmlTool) -> None:
        cited = STEP_5_REQUIREMENTS.replace(
            "        doc /* The system shall take payment for every order. */\n",
            "        doc /* The system shall take payment for every order. */\n"
            '        @Mage::Source { path = "README.md"; }\n',
        ).replace("@@AT_END@@", "")

        facts = await tool.facts(with_text(step_5(), "Bookshop/Requirements.sysml", cited))

        assert element(facts, "BookshopRequirements::OrderIsPaid").sources == (
            Source("README.md", ""),
        )

    async def test_facts_list_each_case_definition_and_no_case_usage(self, tool: SysmlTool) -> None:
        usage = "    verification chargeTwice : PaymentsVerification::ChargeTwiceIsRefused;\n"

        facts = await tool.facts(step_5(usage))

        assert [(c.qualified_name, c.kind) for c in facts.cases] == [
            ("BookshopRequirements::PayForOrder", "use case"),
            ("PaymentsVerification::ChargeTwiceIsRefused", "verification"),
        ]

    async def test_facts_read_a_verification_case_with_its_subject_and_what_it_verifies(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert case_of(facts, "PaymentsVerification::ChargeTwiceIsRefused") == Case(
            "PaymentsVerification::ChargeTwiceIsRefused",
            "verification",
            "Bookshop/PaymentsVerification.sysml",
            subject="Payments::Payments",
            actors=(),
            verifies=(
                "BookshopRequirements::NoDoubleCharge",
                "BookshopRequirements::RefundIsRecorded",
            ),
            steps=(),
            objective="",
        )

    @pytest.mark.parametrize(
        ("body", "reason"),
        [
            ('{ reason = "the framework dispatches to it"; }', "the framework dispatches to it"),
            ('{ reason = ""; }', ""),
            ("{ }", ""),
        ],
    )
    async def test_facts_read_the_reason_of_not_in_graph_inside_a_verification_case(
        self, tool: SysmlTool, body: str, reason: str
    ) -> None:
        stated = STEP_5_VERIFICATION.replace(
            "        subject payments",
            f"        @Mage::NotInGraph {body}\n        subject payments",
        )
        documents = with_text(step_5(), "Bookshop/PaymentsVerification.sysml", stated)

        assert await tool.check(documents) == ()
        facts = await tool.facts(documents)
        case = case_of(facts, "PaymentsVerification::ChargeTwiceIsRefused")
        assert (case.not_in_graph, case.subject) == (reason, "Payments::Payments")
        unstated = case_of(await tool.facts(step_5()), "PaymentsVerification::ChargeTwiceIsRefused")
        assert unstated.not_in_graph is None

    async def test_a_case_that_specializes_another_has_no_subject_of_its_own(
        self, tool: SysmlTool
    ) -> None:
        specializing = (
            "    verification def NoDoubleChargeIsVerified"
            " :> PaymentsVerification::ChargeTwiceIsRefused {\n"
            "        doc /* The second charge's test verifies the stated requirement. */\n"
            "        objective { verify noDoubleCharge; }\n"
            "    }\n"
        )

        facts = await tool.facts(step_5(specializing))

        verified = case_of(facts, "BookshopRequirements::NoDoubleChargeIsVerified")
        assert (verified.subject, verified.verifies) == (
            None,
            ("BookshopRequirements::NoDoubleCharge",),
        )

    async def test_facts_read_a_use_case_with_its_actors_and_steps_sorted(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert case_of(facts, "BookshopRequirements::PayForOrder") == Case(
            "BookshopRequirements::PayForOrder",
            "use case",
            "Bookshop/Requirements.sysml",
            subject="Bookshop::Bookshop",
            actors=("BookshopContext::CardProvider", "BookshopContext::Customer"),
            verifies=(),
            steps=("Payments::ChargeOrder", "Payments::Refund"),
            objective="The order is paid.",
        )

    async def test_facts_read_each_satisfy_with_its_requirement_and_part_definitions(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        # the view definition's `satisfy` of its viewpoint has no part to give: no fact
        assert facts.satisfactions == (
            # at a package's top, by a part usage of the system's definition
            Satisfaction(
                "BookshopRequirements::NoDoubleCharge", "Payments::Payments", "BookshopRequirements"
            ),
            # in a part definition, with no `by`: the part definition itself
            Satisfaction(
                "BookshopRequirements::OrderIsPaid",
                "Bookshop::Bookshop",
                "Bookshop::Bookshop",
                by_definition=True,
            ),
            # `satisfy requirement paid : OrderIsPaid by …`: the requirement it declares
            Satisfaction(
                "BookshopRequirements::OrderIsPaid", "Payments::Payments", "BookshopRequirements"
            ),
            # in a part definition, by its own part usage
            Satisfaction(
                "BookshopRequirements::RefundIsRecorded", "Payments::Payments", "Bookshop::Bookshop"
            ),
        )

    async def test_a_satisfy_with_no_by_in_a_part_usage_is_satisfied_by_the_usages_type(
        self, tool: SysmlTool
    ) -> None:
        in_a_usage = "    part shop : Bookshop::Bookshop { satisfy noDoubleCharge; }\n"

        facts = await tool.facts(step_5(in_a_usage))

        assert (
            Satisfaction(
                "BookshopRequirements::NoDoubleCharge",
                "Bookshop::Bookshop",
                "BookshopRequirements::shop",
            )
            in facts.satisfactions
        )

    @pytest.mark.parametrize(
        "refused",
        [
            "satisfy NoDoubleCharge by Bookshop::Bookshop::payments;",
            "satisfy noDoubleCharge by Payments::Payments;",
            "verification def Twice { subject p : Payments::Payments;"
            " objective { verify NoDoubleCharge; } }",
        ],
    )
    async def test_satisfy_and_verify_name_a_requirement_usage_and_by_names_a_usage(
        self, tool: SysmlTool, refused: str
    ) -> None:
        problems = await tool.check(step_5(f"    {refused}\n"))

        assert [(p.path, p.line) for p in problems] == [("Bookshop/Requirements.sysml", 34)]

    async def test_facts_read_the_two_statements_of_step_5_with_their_owners(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert facts.not_verifying == (
            NotVerifying("PaymentsVerification", "tests/conftest.py", "it holds fixtures only"),
        )
        assert facts.not_use_cases == (
            NotAUseCase(
                "BookshopRequirements", way="Payments::Settle", reason="only a timer starts it"
            ),
        )

    async def test_a_value_a_statement_of_step_5_leaves_out_is_empty(self, tool: SysmlTool) -> None:
        left_out = (
            '    @Mage::NotVerifying { path = "tests/helpers.py"; }\n'
            '    @Mage::NotAUseCase { reason = "only a timer starts it"; }\n'
        )

        facts = await tool.facts(step_5(left_out))

        assert NotVerifying("BookshopRequirements", "tests/helpers.py", "") in facts.not_verifying
        assert (
            NotAUseCase("BookshopRequirements", "", "only a timer starts it") in facts.not_use_cases
        )

    async def test_facts_read_no_requirements_statements_with_their_owners(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            '    @Mage::NoRequirements { path = "AGENTS.md"; reason = "agent notes only"; }\n'
            '    @Mage::NoRequirements { path = "docs/install.md"; }\n'
        )

        facts = await tool.facts(step_5(stated))

        assert facts.no_requirements == (
            NoRequirements("BookshopRequirements", "AGENTS.md", "agent notes only"),
            NoRequirements("BookshopRequirements", "docs/install.md", ""),
        )

    async def test_a_use_cases_objective_is_its_doc_and_none_where_it_has_no_objective(
        self, tool: SysmlTool
    ) -> None:
        bare = "    use case def Bare {\n        subject shop : Bookshop::Bookshop;\n    }\n"

        facts = await tool.facts(step_5(bare))

        assert case_of(facts, "BookshopRequirements::PayForOrder").objective == "The order is paid."
        assert case_of(facts, "BookshopRequirements::Bare").objective is None

    async def test_an_objective_with_no_doc_is_empty_and_still_verifies(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        case = case_of(facts, "PaymentsVerification::ChargeTwiceIsRefused")
        assert (case.objective, case.verifies) == (
            "",
            (
                "BookshopRequirements::NoDoubleCharge",
                "BookshopRequirements::RefundIsRecorded",
            ),
        )

    async def test_an_untyped_actor_and_an_untyped_action_are_untyped_members_of_a_case(
        self, tool: SysmlTool
    ) -> None:
        loose = (
            "    use case def Loose {\n"
            "        subject shop : Bookshop::Bookshop;\n"
            "        actor customer : BookshopContext::Customer;\n"
            "        actor buyer;\n"
            "        action charge : Payments::ChargeOrder;\n"
            "        action settle;\n"
            "    }\n"
        )

        facts = await tool.facts(step_5(loose))

        case = case_of(facts, "BookshopRequirements::Loose")
        assert case.untyped == ("buyer", "settle")
        assert case.actors == ("BookshopContext::Customer",)
        assert case.steps == ("Payments::ChargeOrder",)

    async def test_a_case_with_every_member_typed_has_no_untyped_member(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        assert {c.untyped for c in facts.cases} == {()}

    async def test_a_satisfy_by_a_part_usage_is_not_by_a_definition(self, tool: SysmlTool) -> None:
        facts = await tool.facts(step_5())

        by_usage = [s for s in facts.satisfactions if s.owner == "BookshopRequirements"]
        assert [s.by_definition for s in by_usage] == [False, False]

    async def test_a_satisfy_written_in_a_part_definition_with_no_by_is_by_a_definition(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_5())

        (with_no_by,) = [
            s
            for s in facts.satisfactions
            if (s.owner, s.requirement)
            == ("Bookshop::Bookshop", "BookshopRequirements::OrderIsPaid")
        ]
        (with_a_by,) = [
            s
            for s in facts.satisfactions
            if (s.owner, s.requirement)
            == ("Bookshop::Bookshop", "BookshopRequirements::RefundIsRecorded")
        ]
        assert (with_no_by.by_definition, with_a_by.by_definition) == (True, False)

    async def test_a_satisfy_written_in_a_part_usage_with_no_by_is_not_by_a_definition(
        self, tool: SysmlTool
    ) -> None:
        in_a_usage = "    part shop : Bookshop::Bookshop { satisfy noDoubleCharge; }\n"

        facts = await tool.facts(step_5(in_a_usage))

        (found,) = [s for s in facts.satisfactions if s.owner == "BookshopRequirements::shop"]
        assert found.by_definition is False

    async def test_facts_read_a_crossing_and_a_separation_with_their_owners_and_every_value(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "out";'
            ' through = "invoices"; definition = "Billing::InvoicePort"; reason = "asks"; }\n'
            '        @Mage::Separate { one = "Payments"; other = "Billing"; reason = "r"; }\n'
        )

        facts = await tool.facts(ties(stated))

        assert facts.crossing_answers == (
            CrossingAnswer(
                "Bookshop::Bookshop",
                other="Billing::Billing",
                direction="out",
                port="invoices",
                definition="Billing::InvoicePort",
                reason="asks",
            ),
        )
        assert facts.separations == (Separation("Bookshop::Bookshop", "Payments", "Billing", "r"),)

    async def test_facts_read_the_ties_of_ways_in_and_exits_with_their_owners(
        self, tool: SysmlTool
    ) -> None:
        stated = _payments(
            after_charges=(
                '        @Mage::NotAWayIn { path = "pay.py"; symbol = "retry";'
                ' reason = "called through a policy"; }\n'
            ),
            at_end=(
                "    action def Charge {\n"
                '        @Mage::WayIn { path = "pay.py"; symbol = "charge"; }\n'
                '        @Mage::Exit { line = 24; symbol = "charge"; step = "answer"; }\n'
                '        @Mage::ExitNotModelled { line = 25; symbol = "charge";'
                ' reason = "one send answers both"; }\n'
                "        action answer;\n"
                "    }\n"
            ),
        )

        facts = await tool.facts(stated)

        assert facts.way_ins == (WayInTie("Payments::Charge", "pay.py", "charge"),)
        assert facts.exit_ties == (ExitTie("Payments::Charge", 24, "answer", "charge"),)
        assert facts.exits_not_modelled == (
            ExitLeftOut("Payments::Charge", 25, "one send answers both", "charge"),
        )
        assert facts.not_ways_in == (
            NotAWayIn("Payments::Payments", "pay.py", "retry", "called through a policy"),
        )

    async def test_an_exit_with_no_line_has_none(self, tool: SysmlTool) -> None:
        stated = _payments(
            at_end='    action def Charge {\n        @Mage::Exit { step = "answer"; }\n    }\n'
        )

        facts = await tool.facts(stated)

        assert facts.exit_ties == (ExitTie("Payments::Charge", None, "answer", ""),)

    async def test_a_value_a_crossing_or_a_separation_leaves_out_is_empty(
        self, tool: SysmlTool
    ) -> None:
        left_out = (
            '        @Mage::Crossing { other = "code in no part"; direction = "in";'
            ' reason = "nothing passes"; }\n'
            '        @Mage::Separate { one = "A"; }\n'
        )

        facts = await tool.facts(ties(left_out))

        assert facts.crossing_answers == (
            CrossingAnswer(
                "Bookshop::Bookshop",
                "code in no part",
                "in",
                port="",
                definition="",
                reason="nothing passes",
            ),
        )
        assert facts.separations == (Separation("Bookshop::Bookshop", "A", "", ""),)

    async def test_statements_of_one_definition_are_read_sorted(self, tool: SysmlTool) -> None:
        unsorted = (
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; }\n'
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "in"; }\n'
            '        @Mage::Crossing { other = "Api::Api"; direction = "out"; }\n'
            '        @Mage::Separate { one = "B"; other = "C"; }\n'
            '        @Mage::Separate { one = "A"; other = "D"; }\n'
        )

        facts = await tool.facts(ties(unsorted))

        assert [(c.other, c.direction) for c in facts.crossing_answers] == [
            ("Api::Api", "out"),
            ("Billing::Billing", "in"),
            ("Billing::Billing", "out"),
        ]
        assert [(s.one, s.other) for s in facts.separations] == [("A", "D"), ("B", "C")]

    async def test_a_statement_in_a_nested_usage_has_that_usage_as_its_owner(
        self, tool: SysmlTool
    ) -> None:
        nested = (
            "        part extra : Checks::Checks {\n"
            '            @Mage::Crossing { other = "Billing::Billing"; direction = "out"; }\n'
            '            @Mage::Separate { one = "A"; other = "B"; }\n'
            "        }\n"
        )

        facts = await tool.facts(ties(nested))

        assert [c.owner for c in facts.crossing_answers] == ["Bookshop::Bookshop::extra"]
        assert [s.owner for s in facts.separations] == ["Bookshop::Bookshop::extra"]

    async def test_a_crossing_and_a_separation_in_a_library_package_are_not_read(
        self, tool: SysmlTool
    ) -> None:
        in_library = (
            "library package Kept {\n"
            "    part def Held {\n"
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; }\n'
            '        @Mage::Separate { one = "A"; other = "B"; }\n'
            "    }\n"
            "}\n"
        )

        facts = await tool.facts(ties(in_package=in_library))

        assert facts.crossing_answers == ()
        assert facts.separations == ()

    async def test_each_statement_is_read_into_its_own_field_only(self, tool: SysmlTool) -> None:
        both = (
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "out"; }\n'
            '        @Mage::Separate { one = "A"; other = "B"; }\n'
            '        @Mage::NotConnected { one = "Checks"; other = "Billing"; reason = "r"; }\n'
            '        @Mage::NotVerifying { path = "tests/x.py"; reason = "r"; }\n'
        )

        facts = await tool.facts(ties(both))

        assert [c.other for c in facts.crossing_answers] == ["Billing::Billing"]
        assert [s.one for s in facts.separations] == ["A"]
        assert [n.one for n in facts.not_connected] == ["Checks"]
        assert [n.path for n in facts.not_verifying] == ["tests/x.py"]

    async def test_ids_are_added_to_the_new_definitions_and_to_actors_and_stakeholders(
        self, tool: SysmlTool
    ) -> None:
        before = await tool.facts(step_5())

        identified = await tool.add_ids(step_5(), project_id=PROJECT, new_id=Ids())

        assert await tool.check(identified) == ()
        after = await tool.facts(identified)
        assert {e.qualified_name for e in after.elements if e.element_id} == STEP_5_IDENTIFIED
        facts = (before.cases, before.satisfactions, before.not_verifying, before.not_use_cases)
        assert (after.cases, after.satisfactions, after.not_verifying, after.not_use_cases) == facts

    async def test_ids_are_added_to_definitions_and_main_usages_not_to_attributes(
        self, tool: SysmlTool
    ) -> None:
        with_attribute = with_text(
            DOCUMENTS,
            "Bookshop/Payments.sysml",
            PAYMENTS.replace(
                "        port charges : ChargePort;\n",
                "        port charges : ChargePort;\n"
                "        attribute size : ScalarValues::Integer;\n",
            ),
        )
        ids = Ids()

        facts = await tool.facts(await tool.add_ids(with_attribute, project_id=PROJECT, new_id=ids))

        identified = {e.qualified_name: e.element_id for e in facts.elements}
        assert {name for name, given in identified.items() if given is not None} == {
            "Bookshop::Bookshop",
            "Bookshop::Bookshop::payments",
            "Payments::Payments",
            "Payments::Payments::charges",
            "Payments::ChargePort",
        }
        assert sorted(given for given in identified.values() if given is not None) == sorted(
            ids.given
        )
        assert identified["Payments::Payments::size"] is None
        assert identified["Payments::ChargePort::amount"] is None
        assert identified["Bookshop"] is None

    async def test_each_package_of_the_model_gets_one_project_reference(
        self, tool: SysmlTool
    ) -> None:
        documents = await tool.add_ids(DOCUMENTS, project_id=PROJECT, new_id=Ids())

        texts = {d.path: d.text for d in documents}
        assert texts["Mage.sysml"] == MAGE_LIBRARY
        for path in ("Bookshop.sysml", "Bookshop/Payments.sysml"):
            assert texts[path].count("@IdentityMetadata::ProjectRef") == 1
            assert f'projectId = "{PROJECT}";' in texts[path]

    async def test_adding_ids_twice_changes_nothing_the_second_time(self, tool: SysmlTool) -> None:
        first = await tool.add_ids(DOCUMENTS, project_id=PROJECT, new_id=Ids())
        again = Ids()

        second = await tool.add_ids(first, project_id=PROJECT, new_id=again)

        assert second == first
        assert again.given == []

    async def test_ids_are_added_in_every_file_and_the_result_is_valid(
        self, tool: SysmlTool
    ) -> None:
        documents = await tool.add_ids(DOCUMENTS, project_id=PROJECT, new_id=Ids())

        assert [d.path for d in documents] == [d.path for d in DOCUMENTS]
        assert await tool.check(documents) == ()
        facts = await tool.facts(documents)
        for path in ("Bookshop.sysml", "Bookshop/Payments.sysml"):
            identifiable = [
                e
                for e in facts.elements
                if e.document == path and e.kind in ("part def", "port def", "part", "port")
            ]
            assert identifiable
            assert all(e.element_id is not None for e in identifiable)

    async def test_an_element_id_outside_a_project_reference_is_a_problem(
        self, tool: SysmlTool
    ) -> None:
        identified = PAYMENTS.replace(
            "        port charges : ChargePort;\n",
            "        port charges : ChargePort;\n"
            '        @IdentityMetadata::ElementId { id = "kept-1"; }\n',
        )

        problems = await tool.check(with_text(DOCUMENTS, "Bookshop/Payments.sysml", identified))

        assert [(p.path, p.line) for p in problems] == [("Bookshop/Payments.sysml", 6)]
        assert "ProjectRef" in problems[0].message

    async def test_an_element_that_has_an_id_keeps_it(self, tool: SysmlTool) -> None:
        identified = PAYMENTS.replace(
            "        port charges : ChargePort;\n",
            "        port charges : ChargePort;\n"
            '        @IdentityMetadata::ElementId { id = "kept-1"; }\n',
        ).replace(
            "package Payments {\n",
            "package Payments {\n"
            f'    @IdentityMetadata::ProjectRef {{ projectId = "{PROJECT}"; }}\n',
        )

        documents = await tool.add_ids(
            with_text(DOCUMENTS, "Bookshop/Payments.sysml", identified),
            project_id=PROJECT,
            new_id=Ids(),
        )

        facts = await tool.facts(documents)
        assert element(facts, "Payments::Payments").element_id == "kept-1"
        assert [e.element_id for e in facts.elements].count("kept-1") == 1

    async def test_an_edit_adds_a_part_usage_as_the_last_member_of_its_owner(
        self, tool: SysmlTool
    ) -> None:
        edit = AddPart("Bookshop.sysml", "Bookshop::Bookshop", "ledger", "Checks::Checks")

        edited = await tool.edit(ties(), [edit])

        assert edited == tuple(ties("        part ledger : Checks::Checks;\n"))
        facts = await tool.facts(edited)
        assert element(facts, "Bookshop::Bookshop::ledger").kind == "part"
        assert ("Bookshop::Bookshop::ledger", "Checks::Checks") in facts.references

    async def test_an_edit_adds_a_part_definition_with_its_doc_to_a_package(
        self, tool: SysmlTool
    ) -> None:
        edit = AddPartDef("Bookshop/Checks.sysml", "Checks", "Helper", "Helps the checks.")

        edited = await tool.edit(ties(), [edit])

        assert edited == tuple(
            with_text(
                ties(),
                "Bookshop/Checks.sysml",
                "package Checks {\n"
                "    part def Checks {\n"
                "        doc /* Checks the shop. */\n"
                "    }\n"
                "    part def Helper {\n"
                "        doc /* Helps the checks.*/\n"
                "    }\n"
                "}\n",
            )
        )
        helper = element(await tool.facts(edited), "Checks::Helper")
        assert (helper.kind, helper.doc) == ("part def", "Helps the checks.")

    @pytest.mark.parametrize(("conjugated", "mark"), [(True, "~"), (False, "")])
    async def test_an_edit_adds_a_port_usage_conjugated_or_not(
        self, tool: SysmlTool, conjugated: bool, mark: str
    ) -> None:
        edit = AddPort(
            "Bookshop/Checks.sysml",
            "Checks::Checks",
            "invoices",
            "Billing::InvoicePort",
            conjugated,
        )

        edited = await tool.edit(ties(), [edit])

        assert edited == tuple(
            with_text(
                ties(),
                "Bookshop/Checks.sysml",
                "package Checks {\n"
                "    part def Checks {\n"
                "        doc /* Checks the shop. */\n"
                f"        port invoices : {mark}Billing::InvoicePort;\n"
                "    }\n"
                "}\n",
            )
        )
        facts = await tool.facts(edited)
        assert element(facts, "Checks::Checks::invoices").kind == "port"
        assert ("Checks::Checks::invoices", "Billing::InvoicePort") in facts.references

    async def test_an_edit_adds_a_bind_that_joins_nothing(self, tool: SysmlTool) -> None:
        edit = AddBind("Bookshop.sysml", "Bookshop::Bookshop", "payments.invoices", "outside")

        edited = await tool.edit(ties(), [edit])

        assert edited == tuple(ties("        binding bind payments.invoices = outside;\n"))
        assert await tool.check(edited) == ()
        assert (await tool.facts(edited)).joinings == ()

    async def test_an_edit_adds_a_named_connection_that_joins_what_it_names(
        self, tool: SysmlTool
    ) -> None:
        edit = AddConnection(
            "Bookshop.sysml",
            "Bookshop::Bookshop",
            "invoicing",
            "payments.invoices",
            "billing.invoices",
        )

        edited = await tool.edit(ties(), [edit])

        assert edited == tuple(ties(INVOICING))
        assert (await tool.facts(edited)).joinings == (await tool.facts(ties(INVOICING))).joinings
        assert len((await tool.facts(edited)).joinings) == 1

    async def test_an_edit_adds_a_package_as_a_new_document_last(self, tool: SysmlTool) -> None:
        edited = await tool.edit(ties(), [AddPackage("Bookshop/Ledger.sysml", "Ledger")])

        assert edited == (*ties(), SysmlDocument("Bookshop/Ledger.sysml", "package Ledger;\n"))
        assert element(await tool.facts(edited), "Ledger").kind == "package"

    async def test_an_edit_adds_a_package_after_the_text_a_document_has(
        self, tool: SysmlTool
    ) -> None:
        edited = await tool.edit(ties(), [AddPackage("Bookshop/Checks.sysml", "Extras")])

        assert edited == tuple(
            with_text(ties(), "Bookshop/Checks.sysml", f"{TIE_CHECKS}package Extras;\n")
        )

    async def test_an_edit_may_add_a_definition_to_the_package_it_made_in_a_new_document(
        self, tool: SysmlTool
    ) -> None:
        edits = [
            AddPackage("Bookshop/Ledger.sysml", "Ledger"),
            AddPartDef("Bookshop/Ledger.sysml", "Ledger", "Ledger", "Keeps the books."),
        ]

        edited = await tool.edit(ties(), edits)

        assert edited == (
            *ties(),
            SysmlDocument(
                "Bookshop/Ledger.sysml",
                "package Ledger {\n"
                "    part def Ledger {\n"
                "        doc /* Keeps the books.*/\n"
                "    }\n"
                "}\n",
            ),
        )
        assert element(await tool.facts(edited), "Ledger::Ledger").kind == "part def"

    async def test_edits_are_applied_in_order_and_an_owner_may_be_one_an_earlier_edit_added(
        self, tool: SysmlTool
    ) -> None:
        edits = [
            AddPartDef("Bookshop/Checks.sysml", "Checks", "Helper", "Helps."),
            AddPart("Bookshop/Checks.sysml", "Checks::Helper", "billing", "Billing::Billing"),
            AddPart("Bookshop/Checks.sysml", "Checks::Helper", "payments", "Payments::Payments"),
        ]

        edited = await tool.edit(ties(), edits)

        assert edited == tuple(
            with_text(
                ties(),
                "Bookshop/Checks.sysml",
                "package Checks {\n"
                "    part def Checks {\n"
                "        doc /* Checks the shop. */\n"
                "    }\n"
                "    part def Helper {\n"
                "        doc /* Helps.*/\n"
                "        part billing : Billing::Billing;\n"
                "        part payments : Payments::Payments;\n"
                "    }\n"
                "}\n",
            )
        )

    async def test_edits_of_two_documents_change_both_and_the_documents_keep_their_order(
        self, tool: SysmlTool
    ) -> None:
        edits = [
            AddPart("Bookshop/Checks.sysml", "Checks::Checks", "billing", "Billing::Billing"),
            AddPart("Bookshop.sysml", "Bookshop::Bookshop", "ledger", "Checks::Checks"),
        ]

        edited = await tool.edit(ties(), edits)

        expected = with_text(
            ties("        part ledger : Checks::Checks;\n"),
            "Bookshop/Checks.sysml",
            "package Checks {\n"
            "    part def Checks {\n"
            "        doc /* Checks the shop. */\n"
            "        part billing : Billing::Billing;\n"
            "    }\n"
            "}\n",
        )
        assert edited == tuple(expected)

    async def test_an_edit_gives_an_owner_with_no_body_one_and_a_one_line_owner_a_line_for_it(
        self, tool: SysmlTool
    ) -> None:
        checks = (
            "package Checks {\n"
            "    part def Checks {\n"
            "        doc /* Checks the shop. */\n"
            "    }\n"
            "    part def Plain;\n"
            "    part def Inline { doc /* Checks. */ }\n"
            "}\n"
        )
        documents = with_text(ties(), "Bookshop/Checks.sysml", checks)
        edits = [
            AddPart("Bookshop/Checks.sysml", "Checks::Plain", "billing", "Billing::Billing"),
            AddPart("Bookshop/Checks.sysml", "Checks::Inline", "billing", "Billing::Billing"),
        ]

        edited = await tool.edit(documents, edits)

        assert edited == tuple(
            with_text(
                ties(),
                "Bookshop/Checks.sysml",
                "package Checks {\n"
                "    part def Checks {\n"
                "        doc /* Checks the shop. */\n"
                "    }\n"
                "    part def Plain {\n"
                "        part billing : Billing::Billing;\n"
                "    }\n"
                "    part def Inline { doc /* Checks. */\n"
                "        part billing : Billing::Billing;\n"
                "    }\n"
                "}\n",
            )
        )

    async def test_no_edits_give_the_documents_unchanged(self, tool: SysmlTool) -> None:
        assert await tool.edit(ties(), ()) == tuple(ties())

    async def test_an_edit_of_an_owner_no_document_declares_is_refused_and_named(
        self, tool: SysmlTool
    ) -> None:
        edit = AddPart("Bookshop.sysml", "Bookshop::Nowhere", "ledger", "Checks::Checks")

        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(ties(), [edit])

        (problem,) = raised.value.problems
        assert problem.path == "Bookshop.sysml"
        assert "AddPart" in problem.message
        assert "Bookshop::Nowhere" in problem.message

    async def test_an_edit_whose_result_is_invalid_is_refused_and_named(
        self, tool: SysmlTool
    ) -> None:
        edit = AddPart("Bookshop.sysml", "Bookshop::Bookshop", "ledger", "Nowhere::Nowhere")

        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(ties(), [edit])

        (problem,) = raised.value.problems
        assert problem.path == "Bookshop.sysml"
        assert "AddPart" in problem.message
        assert "Nowhere::Nowhere" in problem.message

    async def test_an_edit_that_repeats_a_name_is_refused_and_named(self, tool: SysmlTool) -> None:
        edit = AddPart("Bookshop.sysml", "Bookshop::Bookshop", "payments", "Checks::Checks")

        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(ties(), [edit])

        (problem,) = raised.value.problems
        assert "AddPart" in problem.message
        assert "payments" in problem.message

    async def test_the_edit_a_batch_is_refused_at_is_the_one_named(self, tool: SysmlTool) -> None:
        edits = [
            AddPart("Bookshop.sysml", "Bookshop::Bookshop", "ledger", "Checks::Checks"),
            AddPart("Bookshop.sysml", "Bookshop::Bookshop", "archive", "Nowhere::Nowhere"),
            AddPart("Bookshop.sysml", "Bookshop::Bookshop", "vault", "Checks::Checks"),
        ]

        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(ties(), edits)

        (problem,) = raised.value.problems
        assert "archive" in problem.message
        assert "ledger" not in problem.message
        assert "vault" not in problem.message

    async def test_an_edit_of_a_model_with_errors_is_refused_with_its_problems(
        self, tool: SysmlTool
    ) -> None:
        broken = with_text(
            ties(),
            "Bookshop/Checks.sysml",
            TIE_CHECKS.replace(
                "        doc /* Checks the shop. */\n", "        part x : Nowhere::Nowhere;\n"
            ),
        )
        problems = await tool.check(broken)
        assert problems

        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(
                broken,
                [AddPart("Bookshop.sysml", "Bookshop::Bookshop", "ledger", "Checks::Checks")],
            )

        assert raised.value.problems == problems

    async def test_an_edit_adds_a_perform_with_the_ports_it_binds(self, tool: SysmlTool) -> None:
        edit = AddPerform(
            "Bookshop/Billing.sysml",
            "Billing::Billing",
            "issueInvoice",
            "IssueInvoice",
            (("invoices", "Billing::invoices"),),
        )

        edited = await tool.edit(
            with_text(ties(), "Bookshop/Billing.sysml", ACTING_BILLING), [edit]
        )

        assert edited == tuple(
            with_text(
                ties(),
                "Bookshop/Billing.sysml",
                ACTING_BILLING.replace(
                    "        port invoices : InvoicePort;\n",
                    f"        port invoices : InvoicePort;\n{ISSUING}",
                    1,
                ),
            )
        )
        assert await tool.check(edited) == ()

    async def test_an_edit_adds_a_perform_that_binds_no_port_as_one_line(
        self, tool: SysmlTool
    ) -> None:
        edit = AddPerform(
            "Bookshop/Billing.sysml", "Billing::Billing", "issueInvoice", "IssueInvoice", ()
        )

        edited = await tool.edit(
            with_text(ties(), "Bookshop/Billing.sysml", ACTING_BILLING), [edit]
        )

        (billing,) = [d for d in edited if d.path == "Bookshop/Billing.sysml"]
        assert "        perform action issueInvoice : IssueInvoice;\n" in billing.text
        assert await tool.check(edited) == ()

    async def test_an_edit_that_performs_an_action_no_document_declares_is_refused_and_named(
        self, tool: SysmlTool
    ) -> None:
        edit = AddPerform(
            "Bookshop/Billing.sysml", "Billing::Billing", "issueInvoice", "Nowhere", ()
        )

        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(with_text(ties(), "Bookshop/Billing.sysml", ACTING_BILLING), [edit])

        (problem,) = raised.value.problems
        assert problem.path == "Bookshop/Billing.sysml"
        assert "AddPerform" in problem.message
        assert "Nowhere" in problem.message

    async def test_an_edit_adds_a_requirement_usage_and_a_satisfy_that_names_it(
        self, tool: SysmlTool
    ) -> None:
        edits = [
            AddRequirement(
                "Bookshop/Requirements.sysml",
                "BookshopRequirements",
                "paidTwice",
                "BookshopRequirements::OrderIsPaid",
            ),
            AddSatisfy(
                "Bookshop/Requirements.sysml",
                "BookshopRequirements",
                "paidTwice",
                "Bookshop::Bookshop::payments",
            ),
        ]

        edited = await tool.edit(step_5(), edits)

        assert edited == tuple(
            step_5(
                "    requirement paidTwice : BookshopRequirements::OrderIsPaid;\n"
                "    satisfy paidTwice by Bookshop::Bookshop::payments;\n"
            )
        )
        facts = await tool.facts(edited)
        paid = element(facts, "BookshopRequirements::paidTwice")
        assert paid.kind == "requirement"
        assert ("BookshopRequirements::paidTwice", "BookshopRequirements::OrderIsPaid") in (
            facts.references
        )
        assert (
            Satisfaction(
                "BookshopRequirements::OrderIsPaid", "Payments::Payments", "BookshopRequirements"
            )
            in facts.satisfactions
        )

    @pytest.mark.parametrize(
        ("case", "before", "after"),
        [
            (
                "NoObjective",
                "        subject payments : Payments::Payments;\n"
                "    }\n    verification def OneLine",
                "        subject payments : Payments::Payments;\n"
                "        objective {\n"
                "            verify BookshopRequirements::orderIsPaid;\n"
                "        }\n"
                "    }\n    verification def OneLine",
            ),
            (
                "OneLine",
                "objective { verify BookshopRequirements::noDoubleCharge; }",
                "objective { verify BookshopRequirements::noDoubleCharge;\n"
                "            verify BookshopRequirements::orderIsPaid;\n"
                "        }",
            ),
            (
                "Empty",
                "objective { }",
                "objective {\n            verify BookshopRequirements::orderIsPaid;\n        }",
            ),
            (
                "Aimed",
                "objective { doc /* the aim */ }",
                "objective { doc /* the aim */\n"
                "            verify BookshopRequirements::orderIsPaid;\n"
                "        }",
            ),
            (
                "Bare",
                "verification def Bare;",
                "verification def Bare {\n"
                "        objective {\n"
                "            verify BookshopRequirements::orderIsPaid;\n"
                "        }\n"
                "    }",
            ),
        ],
    )
    async def test_an_edit_adds_a_verify_to_the_objective_of_a_case_whatever_its_shape(
        self, tool: SysmlTool, case: str, before: str, after: str
    ) -> None:
        path = "Bookshop/PaymentsVerification.sysml"
        documents = with_text(step_5(), path, VERIFYING)
        edit = AddVerify(path, f"PaymentsVerification::{case}", "BookshopRequirements::orderIsPaid")

        edited = await tool.edit(documents, [edit])

        assert edited == tuple(with_text(documents, path, VERIFYING.replace(before, after, 1)))
        verified = next(
            c for c in (await tool.facts(edited)).cases if c.qualified_name.endswith(f"::{case}")
        )
        assert "BookshopRequirements::OrderIsPaid" in verified.verifies

    async def test_two_verifies_of_one_case_share_the_objective_the_first_made(
        self, tool: SysmlTool
    ) -> None:
        path = "Bookshop/PaymentsVerification.sysml"
        documents = with_text(step_5(), path, VERIFYING)
        case = "PaymentsVerification::NoObjective"
        edits = [
            AddVerify(path, case, "BookshopRequirements::orderIsPaid"),
            AddVerify(path, case, "BookshopRequirements::noDoubleCharge"),
        ]

        edited = await tool.edit(documents, edits)

        (verification,) = [d for d in edited if d.path == path]
        assert (
            "        objective {\n"
            "            verify BookshopRequirements::orderIsPaid;\n"
            "            verify BookshopRequirements::noDoubleCharge;\n"
            "        }\n"
        ) in verification.text
        assert verification.text.count("objective {") == VERIFYING.count("objective {") + 1

    @pytest.mark.parametrize(
        ("what", "edit"),
        [
            (
                "a requirement usage typed by a definition no document declares",
                AddRequirement(
                    "Bookshop/Requirements.sysml",
                    "BookshopRequirements",
                    "paidTwice",
                    "BookshopRequirements::Nowhere",
                ),
            ),
            (
                "a satisfy whose by names no feature",
                AddSatisfy(
                    "Bookshop/Requirements.sysml",
                    "BookshopRequirements",
                    "orderIsPaid",
                    "Bookshop::Bookshop::nowhere",
                ),
            ),
            (
                "a satisfy of a requirement no document declares",
                AddSatisfy(
                    "Bookshop/Requirements.sysml",
                    "BookshopRequirements",
                    "nothing",
                    "Bookshop::Bookshop::payments",
                ),
            ),
            (
                "a verify of a requirement no document declares",
                AddVerify(
                    "Bookshop/PaymentsVerification.sysml",
                    "PaymentsVerification::ChargeTwiceIsRefused",
                    "BookshopRequirements::nothing",
                ),
            ),
        ],
    )
    async def test_an_edit_the_requirements_forms_cannot_resolve_is_refused_and_named(
        self, tool: SysmlTool, what: str, edit: ModelEdit
    ) -> None:
        with pytest.raises(SysmlInvalid) as raised:
            await tool.edit(step_5(), [edit])

        (problem,) = raised.value.problems
        assert problem.path == edit.document, what
        assert type(edit).__name__ in problem.message, what
        assert "nowhere" in problem.message.lower() or "nothing" in problem.message.lower(), what

    @pytest.mark.parametrize(
        ("case", "where", "name", "first"),
        [
            (
                "two usages of one kind in a definition",
                ("Bookshop/Payments.sysml", 6),
                "Payments::Payments::charges",
                "line 5",
            ),
            (
                "two definitions in a package",
                ("Bookshop/Payments.sysml", 11),
                "Payments::Ledger",
                "line 10",
            ),
            (
                "a port and an attribute",
                ("Bookshop/Payments.sysml", 6),
                "Payments::Payments::charges",
                "line 5",
            ),
            (
                "a port and a part",
                ("Bookshop/Payments.sysml", 6),
                "Payments::Payments::charges",
                "line 5",
            ),
            (
                "two attributes, neither given an id",
                ("Bookshop/Payments.sysml", 7),
                "Payments::Payments::size",
                "line 6",
            ),
            (
                "a package in two files",
                ("Bookshop/Refunds.sysml", 1),
                "Payments",
                "Bookshop/Payments.sysml:1",
            ),
            (
                "an alias of a member's name",
                ("Bookshop/Payments.sysml", 10),
                "Payments::ChargePort",
                "line 7",
            ),
            (
                "two aliases of one name",
                ("Bookshop/Payments.sysml", 11),
                "Payments::Pay",
                "line 10",
            ),
        ],
    )
    async def test_a_name_declared_twice_in_one_namespace_is_a_problem_at_the_repeat(
        self, tool: SysmlTool, case: str, where: tuple[str, int], name: str, first: str
    ) -> None:
        problems = await tool.check(REPEATED_NAMES[case])

        first_file = first.rsplit(":", 1)[0] if ":" in first else None  # "line 5": the same file
        assert problems == (
            SysmlProblem(
                *where,
                f"{name} is declared more than once in its namespace (first at {first}): "
                "give them different names, or declare it once.",
                first_path=first_file,
            ),
        )

    async def test_a_name_first_declared_in_another_file_names_that_file_as_a_place_of_its_own(
        self, tool: SysmlTool
    ) -> None:
        across = await tool.check(REPEATED_NAMES["a package in two files"])
        within = await tool.check(REPEATED_NAMES["two definitions in a package"])

        assert [(p.path, p.first_path) for p in across] == [
            ("Bookshop/Refunds.sysml", "Bookshop/Payments.sysml")
        ]
        assert [p.first_path for p in within] == [None]

    async def test_a_problem_names_its_document_as_the_caller_did(self, tool: SysmlTool) -> None:
        given = "./Bookshop/Payments.sysml"
        repeated = [
            replace(d, path=given) if d.path == "Bookshop/Payments.sysml" else d
            for d in REPEATED_NAMES["two usages of one kind in a definition"]
        ]
        unresolved = with_text(
            repeated,
            given,
            PAYMENTS.replace("port charges : ChargePort;", "port charges : ChargePrt;"),
        )

        assert [(p.path, p.line) for p in await tool.check(repeated)] == [(given, 6)]
        assert [(p.path, p.line) for p in await tool.check(unresolved)] == [(given, 5)]

    async def test_an_unnamed_element_at_one_place_of_two_tops_is_a_problem_never_an_error(
        self, tool: SysmlTool
    ) -> None:
        """OpenSysML parses the model and cannot convert it: the element's id is its place
        among the top's members, the same in both documents (2026-11-30, a real run)."""
        problems = await tool.check(UNNAMED_AT_ONE_PLACE)

        assert [(p.path, p.line, p.first_path) for p in problems] == [
            ("Shop/Billing.sysml", 1, "Shop.sysml")
        ]
        assert "Shop/Billing.sysml:1:1" in problems[0].message
        assert "Shop.sysml:1:1" in problems[0].message
        assert problems[0].message.endswith(f". {UNNAMED_AT_THE_TOP}")

    async def test_every_call_that_reads_the_model_refuses_one_it_cannot_convert_as_invalid(
        self, tool: SysmlTool
    ) -> None:
        problems = await tool.check(UNNAMED_AT_ONE_PLACE)
        edit = AddPart("Shop.sysml", "Shop::Shop", "billing", "Billing::Billing")
        calls: dict[str, Callable[[], Awaitable[object]]] = {
            "facts": lambda: tool.facts(UNNAMED_AT_ONE_PLACE),
            "add_ids": lambda: tool.add_ids(UNNAMED_AT_ONE_PLACE, project_id=PROJECT, new_id=Ids()),
            "edit": lambda: tool.edit(UNNAMED_AT_ONE_PLACE, (edit,)),
            "render": lambda: tool.render(UNNAMED_AT_ONE_PLACE, "Shop::Overview"),
        }

        for name, call in calls.items():
            with pytest.raises(SysmlInvalid) as raised:
                await call()
            assert raised.value.problems == problems, name

    async def test_facts_list_each_unnamed_member_at_a_documents_top(self, tool: SysmlTool) -> None:
        text = (
            _TOP_IMPORT
            + "doc /* The shop. */\n"
            + "package Shop {\n"
            + "    metadata def Tag { attribute note : ScalarValues::String; }\n"
            + "    part def Shop;\n"
            + "}\n"
            + '@Shop::Tag about Shop::Shop { note = "kept"; }\n'
        )

        facts = await tool.facts((SysmlDocument("Shop.sysml", text),))

        assert facts.top_members == (
            TopMember("Shop.sysml", 1, "import"),
            TopMember("Shop.sysml", 2, "doc"),
            TopMember("Shop.sysml", 7, "metadata"),
        )

    async def test_facts_list_no_member_inside_a_package_as_at_the_top(
        self, tool: SysmlTool
    ) -> None:
        text = "package Shop {\n    " + _TOP_IMPORT + "    doc /* The shop. */\n}\n"

        facts = await tool.facts((SysmlDocument("Shop.sysml", text),))

        assert facts.top_members == ()

    async def test_unnamed_elements_at_different_places_of_two_tops_are_no_problem(
        self, tool: SysmlTool
    ) -> None:
        second = SysmlDocument(
            "Shop/Billing.sysml", "package Billing {\n    part def Billing;\n}\n" + _TOP_IMPORT
        )

        assert await tool.check((UNNAMED_AT_ONE_PLACE[0], second)) == ()

    @pytest.mark.parametrize("case", sorted(DISTINCT_NAMES))
    async def test_a_name_declared_once_in_each_namespace_is_no_problem(
        self, tool: SysmlTool, case: str
    ) -> None:
        assert await tool.check(DISTINCT_NAMES[case]) == ()
        await tool.add_ids(DISTINCT_NAMES[case], project_id=PROJECT, new_id=Ids())

    @pytest.mark.parametrize("case", sorted(REPEATED_NAMES.keys() | DISTINCT_NAMES.keys()))
    async def test_a_model_check_passes_is_one_add_ids_accepts(
        self, tool: SysmlTool, case: str
    ) -> None:
        documents = REPEATED_NAMES.get(case) or DISTINCT_NAMES[case]
        problems = await tool.check(documents)

        if problems:
            with pytest.raises(SysmlInvalid) as raised:
                await tool.add_ids(documents, project_id=PROJECT, new_id=Ids())
            assert raised.value.problems == problems
        else:
            identified = await tool.add_ids(documents, project_id=PROJECT, new_id=Ids())
            assert await tool.check(identified) == ()

    async def test_the_model_for_ties_is_valid_and_ties_nothing_but_its_references(
        self, tool: SysmlTool
    ) -> None:
        assert await tool.check(ties()) == ()

        facts = await tool.facts(ties())

        assert (facts.joinings, facts.dependencies, facts.not_connected) == ((), (), ())
        assert facts.references == TIE_REFERENCES

    async def test_facts_say_what_a_connection_joins(self, tool: SysmlTool) -> None:
        facts = await tool.facts(ties(INVOICING))

        assert facts.joinings == (
            Joining(
                "Bookshop::Bookshop::invoicing",
                "connection",
                "Bookshop.sysml",
                "Bookshop::Bookshop",
                ("Payments::Payments", "Billing::Billing"),
                None,
                ("Payments::Payments::invoices", "Billing::Billing::invoices"),
            ),
        )

    async def test_a_joining_names_the_definition_it_is_written_in(self, tool: SysmlTool) -> None:
        branch = (
            "    part def Branch {\n"
            "        doc /* A branch of the shop. */\n"
            "        part payments : Payments::Payments;\n"
            "        part billing : Billing::Billing;\n"
            "        connection invoicing connect billing.invoices to payments.invoices;\n"
            "    }\n"
        )

        facts = await tool.facts(ties(INVOICING, branch))

        assert [(j.qualified_name, j.owner, j.ends) for j in facts.joinings] == [
            (
                "Bookshop::Bookshop::invoicing",
                "Bookshop::Bookshop",
                ("Payments::Payments", "Billing::Billing"),
            ),
            (
                "Bookshop::Branch::invoicing",
                "Bookshop::Branch",
                ("Billing::Billing", "Payments::Payments"),
            ),
        ]

    async def test_facts_say_what_an_interface_usage_joins(self, tool: SysmlTool) -> None:
        interface_def = (
            "    interface def Invoicing {\n"
            "        end port payer : ~Billing::InvoicePort;\n"
            "        end port payee : Billing::InvoicePort;\n"
            "    }\n"
        )
        usage = (
            "        interface invoicing : Invoicing"
            " connect payments.invoices to billing.invoices;\n"
        )

        facts = await tool.facts(ties(usage, interface_def))

        assert facts.joinings == (
            Joining(
                "Bookshop::Bookshop::invoicing",
                "interface",
                "Bookshop.sysml",
                "Bookshop::Bookshop",
                ("Payments::Payments", "Billing::Billing"),
                None,
                ("Payments::Payments::invoices", "Billing::Billing::invoices"),
            ),
        )

    async def test_an_end_through_a_longer_chain_is_its_part_usage(self, tool: SysmlTool) -> None:
        longer = "        connection asking connect payments.api.requests to billing.invoices;\n"

        facts = await tool.facts(ties(longer))

        assert [j.ends for j in facts.joinings] == [("Payments::Payments", "Billing::Billing")]

    async def test_an_end_on_a_part_usage_itself_is_that_part_usage(self, tool: SysmlTool) -> None:
        whole = "        connection paying connect checks to payments;\n"

        facts = await tool.facts(ties(whole))

        assert [j.ends for j in facts.joinings] == [("Checks::Checks", "Payments::Payments")]

    async def test_an_end_on_the_definitions_own_port_joins_nothing(self, tool: SysmlTool) -> None:
        outward = "        connection outward connect payments.invoices to outside;\n"

        facts = await tool.facts(ties(outward))

        assert [j.ends for j in facts.joinings] == [("Payments::Payments", None)]

    @pytest.mark.parametrize("lone", ["connection lone;", "interface lone : Invoicing;"])
    async def test_a_joining_written_without_ends_is_a_problem(
        self, tool: SysmlTool, lone: str
    ) -> None:
        interface_def = (
            "    interface def Invoicing {\n"
            "        end port payer : ~Billing::InvoicePort;\n"
            "        end port payee : Billing::InvoicePort;\n"
            "    }\n"
        )

        problems = await tool.check(ties(f"        {lone}\n", interface_def))

        assert [(p.path, p.line) for p in problems] == [("Bookshop.sysml", 8)]

    async def test_a_bind_is_no_joining(self, tool: SysmlTool) -> None:
        bound = "        bind payments.invoices = outside;\n"

        assert await tool.check(ties(bound)) == ()
        assert (await tool.facts(ties(bound))).joinings == ()

    async def test_a_port_typed_by_the_conjugate_of_a_port_definition_is_conjugated(
        self, tool: SysmlTool
    ) -> None:
        billing = (
            "package Billing {\n"
            "    port def InvoicePort;\n"
            "    part def Clerk {\n"
            "        port offered : InvoicePort;\n"
            "        port asked : ~Billing::InvoicePort;\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts([SysmlDocument("Billing.sysml", billing)])

        assert facts.ports == (
            PortTyping("Billing::Clerk::asked", "Billing::InvoicePort", conjugated=True),
            PortTyping("Billing::Clerk::offered", "Billing::InvoicePort", conjugated=False),
        )

    async def test_a_port_typed_by_a_librarys_port_definition_has_no_typing(
        self, tool: SysmlTool
    ) -> None:
        library = "library package Wires {\n    port def Wire;\n}\n"
        shop = (
            "package Shop {\n"
            "    part def Shop {\n"
            "        port plug : Wires::Wire;\n"
            "        port socket : ~Wires::Wire;\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts(
            [SysmlDocument("Wires.sysml", library), SysmlDocument("Shop.sysml", shop)]
        )

        assert facts.ports == ()

    async def test_a_perform_gives_its_performer_its_action_and_the_ports_it_binds(
        self, tool: SysmlTool
    ) -> None:
        payments = (
            "package Payments {\n"
            "    port def ChargePort;\n"
            "    action def Charge {\n"
            "        in port gateway : ChargePort;\n"
            "        in port other : ChargePort;\n"
            "    }\n"
            "    part def Checkout {\n"
            "        port gateway : ChargePort;\n"
            "        perform action charge : Charge {\n"
            "            in port gateway = Checkout::gateway;\n"
            "        }\n"
            "        perform action chargeAgain : Charge;\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts([SysmlDocument("Payments.sysml", payments)])

        assert facts.performs == (
            Perform(
                "Payments::Checkout",
                "Payments::Checkout::charge",
                "Payments::Charge",
                (("gateway", "Payments::Checkout::gateway"),),
            ),
            Perform(
                "Payments::Checkout", "Payments::Checkout::chargeAgain", "Payments::Charge", ()
            ),
        )

    async def test_the_toys_four_performs_give_the_ports_they_bind(self, tool: SysmlTool) -> None:
        toy = (
            "package Billing {\n"
            "    port def InvoicePort;\n"
            "    action def IssueInvoice { in port invoices : InvoicePort; }\n"
            "    part def Billing {\n"
            "        port invoices : InvoicePort;\n"
            "        perform action issueInvoice : IssueInvoice {\n"
            "            in port invoices = Billing::invoices;\n"
            "        }\n"
            "    }\n"
            "}\n"
            "package Gateway {\n"
            "    port def ChargePort;\n"
            "    action def HandleCharge { in port charges : ChargePort; }\n"
            "    part def Gateway {\n"
            "        port charges : ChargePort;\n"
            "        perform action handleCharge : HandleCharge {\n"
            "            in port charges = Gateway::charges;\n"
            "        }\n"
            "    }\n"
            "}\n"
            "package Payments {\n"
            "    port def PaymentRequestsPort;\n"
            "    action def ChargeOrder {\n"
            "        in port paymentRequests : PaymentRequestsPort;\n"
            "        in port gateway : ~Gateway::ChargePort;\n"
            "        in port invoices : ~Billing::InvoicePort;\n"
            "    }\n"
            "    action def Refund {\n"
            "        in port paymentRequests : PaymentRequestsPort;\n"
            "        in port gateway : ~Gateway::ChargePort;\n"
            "    }\n"
            "    part def Checkout {\n"
            "        port paymentRequests : PaymentRequestsPort;\n"
            "        port gateway : ~Gateway::ChargePort;\n"
            "        port invoices : ~Billing::InvoicePort;\n"
            "        perform action chargeOrder : ChargeOrder {\n"
            "            in port paymentRequests = Checkout::paymentRequests;\n"
            "            in port gateway = Checkout::gateway;\n"
            "            in port invoices = Checkout::invoices;\n"
            "        }\n"
            "        perform action refund : Refund {\n"
            "            in port paymentRequests = Checkout::paymentRequests;\n"
            "            in port gateway = Checkout::gateway;\n"
            "        }\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts([SysmlDocument("Toy.sysml", toy)])

        assert facts.performs == (
            Perform(
                "Billing::Billing",
                "Billing::Billing::issueInvoice",
                "Billing::IssueInvoice",
                (("invoices", "Billing::Billing::invoices"),),
            ),
            Perform(
                "Gateway::Gateway",
                "Gateway::Gateway::handleCharge",
                "Gateway::HandleCharge",
                (("charges", "Gateway::Gateway::charges"),),
            ),
            Perform(
                "Payments::Checkout",
                "Payments::Checkout::chargeOrder",
                "Payments::ChargeOrder",
                (
                    ("gateway", "Payments::Checkout::gateway"),
                    ("invoices", "Payments::Checkout::invoices"),
                    ("paymentRequests", "Payments::Checkout::paymentRequests"),
                ),
            ),
            Perform(
                "Payments::Checkout",
                "Payments::Checkout::refund",
                "Payments::Refund",
                (
                    ("gateway", "Payments::Checkout::gateway"),
                    ("paymentRequests", "Payments::Checkout::paymentRequests"),
                ),
            ),
        )

    async def test_a_perform_with_no_type_has_no_action(self, tool: SysmlTool) -> None:
        facts = await tool.facts(
            [SysmlDocument("P.sysml", _performing("        perform action a;"))]
        )

        assert facts.performs == (Perform("P::Owner", "P::Owner::a", None, ()),)

    async def test_a_port_with_no_value_is_no_binding(self, tool: SysmlTool) -> None:
        text = _performing("        perform action a : Act { in port x; }")

        facts = await tool.facts([SysmlDocument("P.sysml", text)])

        assert facts.performs == (Perform("P::Owner", "P::Owner::a", "P::Act", ()),)

    async def test_a_value_that_names_no_feature_gives_none(self, tool: SysmlTool) -> None:
        text = _performing("        perform action a : Act { in port x = 5; }")

        facts = await tool.facts([SysmlDocument("P.sysml", text)])

        assert facts.performs == (Perform("P::Owner", "P::Owner::a", "P::Act", (("x", None),)),)

    async def test_a_bind_gives_the_port_usage_each_side_names_and_its_owner(
        self, tool: SysmlTool
    ) -> None:
        payments = (
            "package Payments {\n"
            "    port def PaymentRequestsPort;\n"
            "    part def Checkout {\n"
            "        port paymentRequests : PaymentRequestsPort;\n"
            "    }\n"
            "    part def Payments {\n"
            "        part checkout : Checkout;\n"
            "        port paymentRequests : PaymentRequestsPort;\n"
            "        bind checkout.paymentRequests = paymentRequests;\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts([SysmlDocument("Payments.sysml", payments)])

        assert facts.binds == (
            Bind(
                "Payments::Payments",
                "Payments.sysml",
                ("Payments::Checkout::paymentRequests", "Payments::Payments::paymentRequests"),
            ),
        )
        assert facts.joinings == ()

    async def test_a_bind_to_a_feature_that_is_no_port_has_no_port_on_that_side(
        self, tool: SysmlTool
    ) -> None:
        payments = (
            "package Payments {\n"
            "    port def PaymentRequestsPort;\n"
            "    part def Checkout {\n"
            "        port paymentRequests : PaymentRequestsPort;\n"
            "    }\n"
            "    part def Payments {\n"
            "        part checkout : Checkout;\n"
            "        attribute total : ScalarValues::Real;\n"
            "        bind checkout.paymentRequests = total;\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts([SysmlDocument("Payments.sysml", payments)])

        assert facts.binds == (
            Bind(
                "Payments::Payments",
                "Payments.sysml",
                ("Payments::Checkout::paymentRequests", None),
            ),
        )

    async def test_a_connection_gives_the_port_usage_each_end_reaches(
        self, tool: SysmlTool
    ) -> None:
        payments = (
            "package Payments {\n"
            "    port def ChargePort;\n"
            "    part def Checkout {\n"
            "        port gateway : ~ChargePort;\n"
            "    }\n"
            "    part def Gateway {\n"
            "        port charges : ChargePort;\n"
            "    }\n"
            "    part def Payments {\n"
            "        part checkout : Checkout;\n"
            "        part gateway : Gateway;\n"
            "        connection charging connect checkout.gateway to gateway.charges;\n"
            "    }\n"
            "}\n"
        )

        facts = await tool.facts([SysmlDocument("Payments.sysml", payments)])

        assert [j.ports for j in facts.joinings] == [
            ("Payments::Checkout::gateway", "Payments::Gateway::charges")
        ]

    async def test_an_end_on_the_definitions_own_port_reaches_that_port(
        self, tool: SysmlTool
    ) -> None:
        outward = "        connection outward connect payments.invoices to outside;\n"

        facts = await tool.facts(ties(outward))

        assert [j.ports for j in facts.joinings] == [
            ("Payments::Payments::invoices", "Bookshop::Bookshop::outside")
        ]

    async def test_an_end_through_a_chain_of_three_features_reaches_the_last(
        self, tool: SysmlTool
    ) -> None:
        longer = "        connection asking connect payments.api.requests to billing.invoices;\n"

        facts = await tool.facts(ties(longer))

        assert [j.ports for j in facts.joinings] == [
            ("Payments::Api::requests", "Billing::Billing::invoices")
        ]

    async def test_an_end_on_a_part_usage_itself_reaches_no_port(self, tool: SysmlTool) -> None:
        whole = "        connection paying connect checks to payments;\n"

        facts = await tool.facts(ties(whole))

        assert [j.ports for j in facts.joinings] == [(None, None)]

    async def test_facts_read_the_reason_of_not_in_graph_inside_a_connection(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            "        connection invoicing connect payments.invoices to billing.invoices {\n"
            '            @Mage::NotInGraph { reason = "wired by the framework"; }\n'
            "        }\n"
        )

        facts = await tool.facts(ties(stated))

        assert [j.not_in_graph for j in facts.joinings] == ["wired by the framework"]

    async def test_facts_list_a_dependency_with_its_two_sides(self, tool: SysmlTool) -> None:
        depending = "    dependency checksUsePayments from Checks::Checks to Payments::Payments;\n"

        facts = await tool.facts(ties(in_package=depending))

        assert facts.dependencies == (
            DependencyTie("Bookshop::checksUsePayments", "Checks::Checks", "Payments::Payments"),
        )

    async def test_a_dependency_between_a_definitions_usages_has_the_usages_as_its_sides(
        self, tool: SysmlTool
    ) -> None:
        depending = "        dependency paying from payments to billing;\n"

        facts = await tool.facts(ties(in_bookshop=depending))

        assert facts.dependencies == (
            DependencyTie(
                "Bookshop::Bookshop::paying",
                "Bookshop::Bookshop::payments",
                "Bookshop::Bookshop::billing",
            ),
        )
        assert {
            ("Bookshop::Bookshop::payments", "Payments::Payments"),
            ("Bookshop::Bookshop::billing", "Billing::Billing"),
        } <= set(facts.references)  # the usages' types, which say what each side stands for

    async def test_a_dependency_of_several_sides_ties_each_client_to_each_supplier(
        self, tool: SysmlTool
    ) -> None:
        depending = (
            "    dependency checking from Checks::Checks, Billing::Billing to Payments::Payments;\n"
        )

        facts = await tool.facts(ties(in_package=depending))

        assert facts.dependencies == (
            DependencyTie("Bookshop::checking", "Billing::Billing", "Payments::Payments"),
            DependencyTie("Bookshop::checking", "Checks::Checks", "Payments::Payments"),
        )

    async def test_facts_list_references_between_the_models_own_declarations(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(ties())

        assert {
            ("Payments::Paid", "Billing::Invoice"),
            ("Payments::Payments::invoices", "Billing::InvoicePort"),
            ("Bookshop::Bookshop::billing", "Billing::Billing"),
        } <= set(facts.references)

    async def test_a_reference_to_a_library_is_not_listed(self, tool: SysmlTool) -> None:
        noted = "        attribute note : ScalarValues::String;\n"

        facts = await tool.facts(ties(noted))

        assert facts.references == TIE_REFERENCES

    async def test_facts_read_not_connected_with_its_owner_and_reason(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            '        @Mage::NotConnected { one = "Checks"; other = "Billing"; '
            'reason = "the tests only read fixtures"; }\n'
        )

        facts = await tool.facts(ties(stated))

        assert facts.not_connected == (
            NotConnected("Bookshop::Bookshop", "Checks", "Billing", "the tests only read fixtures"),
        )

    async def test_a_value_not_connected_leaves_out_is_empty(self, tool: SysmlTool) -> None:
        stated = '        @Mage::NotConnected { one = "Checks"; reason = "only fixtures"; }\n'

        facts = await tool.facts(ties(stated))

        assert facts.not_connected == (
            NotConnected("Bookshop::Bookshop", "Checks", "", "only fixtures"),
        )

    async def test_a_model_with_both_statements_is_valid(self, tool: SysmlTool) -> None:
        both = (
            "        connection invoicing connect payments.invoices to billing.invoices {\n"
            '            @Mage::NotInGraph { reason = "wired by the framework"; }\n'
            "        }\n"
            '        @Mage::NotConnected { one = "Checks"; other = "Billing";'
            ' reason = "fixtures"; }\n'
        )

        assert await tool.check(ties(both)) == ()

    async def test_a_model_with_a_crossing_and_a_separation_beside_not_connected_is_valid(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            '        @Mage::Crossing { other = "Billing::Billing"; direction = "out";'
            ' through = "invoices"; definition = "Billing::InvoicePort"; reason = ""; }\n'
            '        @Mage::Separate { one = "A"; other = "B"; reason = "r"; }\n'
            '        @Mage::NotConnected { one = "Checks"; other = "Billing";'
            ' reason = "fixtures"; }\n'
        )

        assert await tool.check(ties(stated)) == ()

    async def test_a_specification_statement_about_a_part_is_read_with_its_file_and_module(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            '    @Mage::Specification about Payments::Payments { path = "Shop/Payments.tla";'
            ' module = "Payments"; config = "Shop/Payments.cfg"; }\n'
        )

        facts = await tool.facts(specified(stated))

        assert facts.specifications == (
            SpecificationMark(
                ("Payments::Payments",), "Bookshop/Specs.sysml", "Shop/Payments.tla", "Payments"
            ),
        )

    async def test_a_statement_in_a_definition_with_no_about_is_about_its_owner(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            "    verification def PaymentsSpecification {\n"
            '        @Mage::Specification { path = "Shop/Payments.tla"; module = "Payments";'
            ' config = "Shop/Payments.cfg"; }\n'
            "    }\n"
        )

        facts = await tool.facts(specified(stated))

        assert [m.about for m in facts.specifications] == [("Specs::PaymentsSpecification",)]

    async def test_a_property_about_two_action_definitions_names_both_in_the_order_written(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            "    @Mage::Property about Payments::Refund, Payments::Charge"
            ' { module = "Payments"; operator = "NoDoubleCharge"; unstated = "no file says it"; }\n'
        )

        facts = await tool.facts(specified(stated))

        assert facts.property_marks == (
            PropertyMark(
                "Specs",
                ("Payments::Refund", "Payments::Charge"),
                "Payments",
                "NoDoubleCharge",
                "no file says it",
            ),
        )

    async def test_a_property_in_a_requirement_definition_is_about_that_definition(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            "    requirement def Paid {\n"
            "        doc /* An order is paid once. */\n"
            '        @Mage::Property { module = "Payments"; operator = "PaidOnce";'
            ' unstated = "r"; }\n'
            "    }\n"
        )

        facts = await tool.facts(specified(stated))

        assert facts.property_marks == (
            PropertyMark("Specs::Paid", ("Specs::Paid",), "Payments", "PaidOnce", "r"),
        )

    async def test_a_property_leaves_out_its_unstated_reason_as_empty(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            '    @Mage::Property about Payments::Charge { module = "Payments";'
            ' operator = "Settled"; }\n'
        )

        facts = await tool.facts(specified(stated))

        assert [m.unstated for m in facts.property_marks] == [""]

    async def test_a_boundary_call_left_out_is_read_about_its_step_with_its_reason(
        self, tool: SysmlTool
    ) -> None:
        stated = (
            "    @Mage::NotSpecified about Payments::Charge::askInvoice"
            ' { reason = "a boundary"; }\n'
        )

        facts = await tool.facts(specified(stated))

        assert facts.not_specified == (
            NotSpecified(("Payments::Charge::askInvoice",), "a boundary"),
        )

    async def test_a_model_with_no_specification_statement_has_none_of_the_three(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(specified(""))

        assert (facts.specifications, facts.property_marks, facts.not_specified) == ((), (), ())

    async def test_a_statement_about_a_name_nothing_declares_is_a_problem(
        self, tool: SysmlTool
    ) -> None:
        stated = '    @Mage::NotSpecified about Payments::Missing { reason = "r"; }\n'

        problems = await tool.check(specified(stated))

        assert [(p.path, p.line) for p in problems] == [("Bookshop/Specs.sysml", 2)]
        assert "Missing" in problems[0].message

    async def test_a_connection_with_its_ends_written_out_joins_as_connect_does(
        self, tool: SysmlTool
    ) -> None:
        written_out = (
            "        connection invoicing {\n"
            "            end payer ::> payments.invoices;\n"
            "            end payee ::> billing.invoices;\n"
            "        }\n"
        )

        facts = await tool.facts(ties(written_out))

        assert facts.joinings == (await tool.facts(ties(INVOICING))).joinings

    async def test_facts_read_planned_metadata_with_target_and_reason_in_source_order(
        self, tool: SysmlTool
    ) -> None:
        billing_doc = SysmlDocument(
            "Bookshop/Billing.sysml",
            "package Billing {\n"
            "    part def Billing {\n"
            "        doc /* Plans billing. */\n"
            '        @Mage::Planned { target = "services/billing/api.py"; '
            'reason = "Create billing API"; }\n'
            '        @Mage::Planned { target = "services/billing/store.py"; '
            'reason = "Create billing store"; }\n'
            "    }\n"
            "    requirement def InvoiceIssued {\n"
            "        doc /* Issued once. */\n"
            '        @Mage::Source { path = "docs/requirements.md"; '
            'quote = "Issued once."; }\n'
            '        @Mage::Planned { target = "services/billing/api.py"; '
            'reason = "Implement check"; }\n'
            "    }\n"
            "    verification def BillingEmptyPlanned {\n"
            "        doc /* Empty reason test. */\n"
            '        @Mage::Planned { target = "tests/test_billing.py"; }\n'
            "    }\n"
            "}\n",
        )
        docs = [*DOCUMENTS, billing_doc]

        assert await tool.check(docs) == ()
        facts = await tool.facts(docs)

        billing_el = element(facts, "Billing::Billing")
        assert billing_el.planned == (
            Planned("services/billing/api.py", "Create billing API"),
            Planned("services/billing/store.py", "Create billing store"),
        )
        req_el = element(facts, "Billing::InvoiceIssued")
        assert req_el.planned == (Planned("services/billing/api.py", "Implement check"),)
        ver_el = element(facts, "Billing::BillingEmptyPlanned")
        assert ver_el.planned == (Planned("tests/test_billing.py", ""),)

    @pytest.mark.parametrize(
        "annotation",
        [
            "connection invoicing connect payments.invoices to billing.invoices"
            ' { @Mage::NotInGraph { why = "x"; } }',
            '@Mage::NotConnected { first = "Checks"; other = "Billing"; reason = "r"; }',
            '@Mage::Realization { a = "x"; b = "y"; }',
            '@Mage::Planned { foo = "x"; }',
            '@Mage::Crossing { way = "x"; }',
            '@Mage::Separate { way = "x"; }',
        ],
    )
    async def test_a_feature_its_metadata_definition_does_not_declare_is_a_problem(
        self, tool: SysmlTool, annotation: str
    ) -> None:
        problems = await tool.check(ties(f"        {annotation}\n"))

        assert problems
        assert {(p.path, p.line) for p in problems} == {("Bookshop.sysml", 8)}

    @pytest.mark.parametrize("body", ['{ reason = ""; }', "{ }"])
    async def test_not_in_graph_with_no_reason_reads_as_an_empty_one(
        self, tool: SysmlTool, body: str
    ) -> None:
        stated = (
            "        connection invoicing connect payments.invoices to billing.invoices {\n"
            f"            @Mage::NotInGraph {body}\n"
            "        }\n"
        )

        facts = await tool.facts(ties(stated))

        assert [j.not_in_graph for j in facts.joinings] == [""]

    async def test_a_joining_in_another_file_has_its_own_document_and_owner(
        self, tool: SysmlTool
    ) -> None:
        shelf = SysmlDocument(
            "Bookshop/Shelf.sysml",
            "package Shelf {\n"
            "    part def Shelf {\n"
            "        doc /* A shelf. */\n"
            "        part payments : Payments::Payments;\n"
            "        part billing : Billing::Billing;\n"
            "        connection invoicing connect payments.invoices to billing.invoices;\n"
            "    }\n"
            "}\n",
        )

        facts = await tool.facts([*ties(), shelf])

        assert facts.joinings == (
            Joining(
                "Shelf::Shelf::invoicing",
                "connection",
                "Bookshop/Shelf.sysml",
                "Shelf::Shelf",
                ("Payments::Payments", "Billing::Billing"),
                None,
                ("Payments::Payments::invoices", "Billing::Billing::invoices"),
            ),
        )

    @pytest.fixture
    def rendering_documents(self) -> tuple[SysmlDocument, ...]:
        return (
            SysmlDocument(
                "Assembly.sysml",
                "package Assembly {\n"
                "    port def Link;\n"
                "    part def Sender { port spare : Link; port output : Link; }\n"
                "    part def Receiver { port input : ~Link; }\n"
                "    part def System {\n"
                "        part sender : Sender;\n"
                "        part receiver : Receiver;\n"
                "        connection wire connect sender.output to receiver.input;\n"
                "    }\n"
                "}\n"
                "package Empty;\n",
            ),
            SysmlDocument(
                "Assembly/Views.sysml",
                "package AssemblyViews {\n"
                "    view tree { expose Assembly::**; render Views::asTreeDiagram; }\n"
                "    view inside {\n"
                "        expose Assembly::System; render Views::asInterconnectionDiagram;\n"
                "    }\n"
                "    view table { expose Assembly::System::*; render Views::asElementTable; }\n"
                "    view empty { expose Empty::*; render Views::asTreeDiagram; }\n"
                "    view unsupported {\n"
                "        expose Assembly::**; render Views::asTextualNotation;\n"
                "    }\n"
                "}\n",
            ),
        )

    async def test_render_tree_contains_the_packages_parts(
        self, tool: SysmlTool, rendering_documents: tuple[SysmlDocument, ...]
    ) -> None:
        rendered = await tool.render(rendering_documents, "AssemblyViews::tree")

        assert (rendered.name, rendered.kind) == ("AssemblyViews::tree", "tree")
        assert {(n.name, n.kind, n.qualified_name) for n in rendered.nodes if n.kind == "part"} == {
            ("sender", "part", "Assembly::System::sender"),
            ("receiver", "part", "Assembly::System::receiver"),
        }
        by_name = {n.qualified_name: n for n in rendered.nodes}
        sender = by_name["Assembly::System::sender"]
        assert sender.type == "Sender"
        assert sender.owner == by_name["Assembly::System"].id
        assert len({n.id for n in rendered.nodes}) == len(rendered.nodes)
        assert any(
            (e.source, e.target, e.kind) == (sender.owner, sender.id, "composition")
            for e in rendered.edges
        )
        assert rendered.columns == rendered.rows == ()
        assert all(n.qualified_name == n.name for n in rendered.nodes if "::" in n.name)
        assert rendered == await tool.render(rendering_documents, "AssemblyViews::tree")

    async def test_render_interconnection_has_parts_full_ports_and_one_connection(
        self, tool: SysmlTool, rendering_documents: tuple[SysmlDocument, ...]
    ) -> None:
        rendered = await tool.render(rendering_documents, "AssemblyViews::inside")

        assert (rendered.name, rendered.kind) == ("AssemblyViews::inside", "interconnection")
        by_name = {n.qualified_name: n for n in rendered.nodes}
        sender = by_name["Assembly::System::sender"]
        receiver = by_name["Assembly::System::receiver"]
        system = by_name["Assembly::System"]
        assert sender.owner == receiver.owner == system.id
        assert (sender.type, receiver.type) == ("Sender", "Receiver")
        assert {(p.name, p.qualified_name) for p in sender.ports} == {
            ("spare", "Assembly::Sender::spare"),
            ("output", "Assembly::Sender::output"),
        }
        assert [(p.name, p.qualified_name) for p in receiver.ports] == [
            ("input", "Assembly::Receiver::input")
        ]
        assert [(e.source, e.target, e.kind) for e in rendered.edges] == [
            (sender.id, receiver.id, "connection")
        ]
        assert rendered.edges[0].source_port is not None
        assert rendered.edges[0].target_port is not None
        assert rendered.columns == rendered.rows == ()
        assert rendered == await tool.render(rendering_documents, "AssemblyViews::inside")

    async def test_render_table_has_columns_and_one_row_per_exposed_element(
        self, tool: SysmlTool, rendering_documents: tuple[SysmlDocument, ...]
    ) -> None:
        rendered = await tool.render(rendering_documents, "AssemblyViews::table")

        assert (rendered.name, rendered.kind) == ("AssemblyViews::table", "table")
        assert rendered.nodes == rendered.edges == ()
        assert rendered.columns == ("Element", "Kind", "Type", "Declared in")
        assert set(rendered.rows) == {
            ("Assembly::System::sender", "part", "Sender", ""),
            ("Assembly::System::receiver", "part", "Receiver", ""),
            ("Assembly::System::wire", "connection", "", ""),
        }
        assert len(rendered.rows) == 3
        assert rendered == await tool.render(rendering_documents, "AssemblyViews::table")

    @pytest.mark.parametrize(
        "view", ["Assembly::Sender", "AssemblyViews::missing", "AssemblyViews::unsupported"]
    )
    async def test_render_refused_view_raises_a_domain_error_with_its_name_and_reason(
        self, tool: SysmlTool, rendering_documents: tuple[SysmlDocument, ...], view: str
    ) -> None:
        with pytest.raises(view_data.ViewNotRendered) as caught:
            await tool.render(rendering_documents, view)

        assert caught.value.view == view
        assert caught.value.reason.strip()

    async def test_render_an_expose_of_nothing_is_empty_with_a_notice(
        self, tool: SysmlTool, rendering_documents: tuple[SysmlDocument, ...]
    ) -> None:
        rendered = await tool.render(rendering_documents, "AssemblyViews::empty")

        assert (rendered.name, rendered.kind) == ("AssemblyViews::empty", "tree")
        assert rendered.nodes == rendered.edges == rendered.rows == ()
        assert rendered.notices
        assert any("Empty" in notice for notice in rendered.notices)

    @pytest.mark.parametrize("view", ["AssemblyViews::tree", "AssemblyViews::missing"])
    async def test_render_an_invalid_model_raises_before_looking_up_the_view(
        self, tool: SysmlTool, rendering_documents: tuple[SysmlDocument, ...], view: str
    ) -> None:
        broken = SysmlDocument("Broken.sysml", "package Broken { part missing : UndefinedPart; }\n")

        with pytest.raises(SysmlInvalid) as caught:
            await tool.render((*rendering_documents, broken), view)

        assert any(
            p.path == "Broken.sysml" and "UndefinedPart" in p.message for p in caught.value.problems
        )

    async def test_render_an_unresolved_expose_is_an_invalid_model(self, tool: SysmlTool) -> None:
        documents = (
            SysmlDocument(
                "Unresolved.sysml",
                "package Unresolved {\n"
                "    view missing { expose Missing::*; render Views::asTreeDiagram; }\n"
                "}\n",
            ),
        )

        with pytest.raises(SysmlInvalid) as caught:
            await tool.render(documents, "Unresolved::missing")

        assert any(
            p.path == "Unresolved.sysml" and p.line == 2 and "Missing" in p.message
            for p in caught.value.problems
        )

    async def test_the_views_the_generator_writes_are_valid_and_use_the_view_libraries(
        self, tool: SysmlTool
    ) -> None:
        assert await tool.check(step_6()) == ()

        facts = await tool.facts(step_6())

        assert facts.libraries == frozenset(
            {"ScalarValues", "StandardViewDefinitions", "SysML", "Views", "OpenSysMLRenderings"}
        )

    async def test_facts_read_each_generated_view_and_its_rendering_and_no_reference(
        self, tool: SysmlTool
    ) -> None:
        facts = await tool.facts(step_6())

        assert {
            e.qualified_name: e.kind for e in facts.elements if e.document == "Bookshop/Views.sysml"
        } == STEP_6_VIEW_KINDS
        assert [r for r in facts.references if r[0].startswith("BookshopViews")] == []

    async def test_the_generated_views_get_one_project_reference_and_no_id(
        self, tool: SysmlTool
    ) -> None:
        identified = await tool.add_ids(step_6(), project_id=PROJECT, new_id=Ids())

        (views,) = [d for d in identified if d.path == "Bookshop/Views.sysml"]
        reference = f'    @IdentityMetadata::ProjectRef {{ projectId = "{PROJECT}"; }}\n'
        assert views.text == STEP_6_VIEWS.removesuffix("}\n") + reference + "}\n"
        assert await tool.check(identified) == ()

    @pytest.mark.parametrize("view", sorted(STEP_6_RENDERINGS))
    async def test_each_generated_view_renders_its_kind_with_what_it_exposes(
        self, tool: SysmlTool, view: str
    ) -> None:
        rendered = await tool.render(step_6(), view)

        assert (rendered.name, rendered.kind) == (view, STEP_6_RENDERINGS[view])
        shown = {n.qualified_name for n in rendered.nodes} | {row[0] for row in rendered.rows}
        assert set(STEP_6_EXPOSED[view]) <= shown
        assert rendered == await tool.render(step_6(), view)

    async def test_the_generated_tree_shows_parts_only_and_who_owns_each(
        self, tool: SysmlTool
    ) -> None:
        rendered = await tool.render(step_6(), "BookshopViews::parts")

        assert {n.kind for n in rendered.nodes} <= {"part def", "part"}
        by_name = {n.qualified_name: n for n in rendered.nodes}
        system, payments = by_name["Bookshop::Bookshop"], by_name["Bookshop::Bookshop::payments"]
        assert (payments.owner, payments.type) == (system.id, "Payments::Payments")
        assert (system.id, payments.id, "composition") in {
            (e.source, e.target, e.kind) for e in rendered.edges
        }
