"""The OpenSysML `SysmlTool`: one `sysml-grpc` helper process for the tool's life, through the
`opensysml` client (spec sections 6, 9.4 and 9.5).

Every client call blocks, so each method is one synchronous function run through
`asyncio.to_thread`; the client's connection is safe to share between threads.

**Reading the facts is MAGE's own code** over OpenSysML's experimental API JSON (`api-json`, with
the library stubs so that a library element is named): the standard query (`Model.query`) cannot
read a metadata usage's values or an element's document, so it is not used. Every reader works
over one `_Index` of the objects (by id and by owner, with `get`, `owner_of`, `owned`, `typed`,
`in_library` and `place`), built once for a call, so that each lookup means one thing. What is
read:
- an element is a JSON object with a `qualifiedName` and a `sysx:sourceLine` (so declared in a
  document, never a library stub) that is no `MetadataUsage`; one inside a `LibraryPackage` is no
  element of the model;
- its document is the `sysx:sourceDocument` of its top-level element (the one whose owner has no
  qualified name), which OpenSysML writes when it parses several documents;
- its doc is the `body` of its first owned `Documentation`, stripped;
- its patterns are the `LiteralString` values of the features of its owned `MetadataUsage`s
  typed by `Mage::Realization` or `Mage::Unassigned`;
- its id is its `elementId` when `sysx:declaredId` says it was declared
  (`@IdentityMetadata::ElementId`), and a package's project is its `sysx:projectId`;
- the libraries are the root packages of the library stubs (`isLibraryElement`) that no document
  declares;
- a port usage typed by one of the model's own port definitions gives a `PortTyping`: one for each
  of its own `FeatureTyping`s to a `PortDefinition` of the model, and one, conjugated, for each
  `ConjugatedPortTyping` (the definition is its `portDefinition`, not the `~` conjugate). A typing
  to a library's port definition gives none, and a port usage that a `perform` redefines
  (`in port x = y;`) has no typing of its own in the JSON, so it has no `PortTyping`;
- a bind is a `BindingConnectorAsUsage` written in a named element with two `connectorEnd`s: its
  `Bind` has the owner, the document and, for each end, the port usage the end's chain ends on
  (read as a joining's end is, below), `None` for an end that reaches no port usage of the model;
- a directed feature is a feature with a `direction` (`in`, `out`, `inout`) that a definition of
  the model owns through a `FeatureMembership`, outside a library package, with a name: its kind
  is `item`, `attribute` or `port` for those usages and `other` for any other (a bare
  `in x : T` of an action definition is a `ReferenceUsage`, so an action's port parameters are
  the features of kind `port`); its type is the first one it names, a library's too, and it is
  conjugated when it has a `ConjugatedPortTyping` (`~P`). A case's subject and actors are no
  directed feature;
- an import is a `NamespaceImport` (`X::*`, wildcard) or a `MembershipImport` (`X::Y`; with
  `isRecursive`, `X::**`, wildcard) written in a named namespace outside a library package, with
  its `visibility`: `imported` is the qualified name as OpenSysML resolves it, which can differ
  from the name as written for an alias or a re-export, and `library` says whether that element is
  a library package or inside one or a library stub (`isLibraryElement`: a member of a standard
  library such as `ScalarValues::Real` has no owner chain to a library package, so
  `import ScalarValues::Real;` says `library=True`, as the fake does);
- a step is an object an `ActionDefinition` of the model owns (not a case definition, though
  SysML makes one a kind of action definition): an `AcceptActionUsage`, `SendActionUsage`,
  `DecisionNode`, `MergeNode`, `ForkNode`, `JoinNode` or `ActionUsage` is its own kind, any other
  `*ActionUsage` (a `PerformActionUsage`) is `other`; it is named by its own name or the last
  segment of its `sysx:positionalName`. An accept's `via` is the `referent` of its
  `receiverArgument`, and its payload the type of its `payloadParameter`; a send's `via` is the
  `referent` of its `sysx:receiver`, only when `sysx:isVia` says it was written `via`; an accept's
  `payload_name` is the `declaredName` of its `payloadParameter` (None when unnamed), and a
  send's `sends` is `new <qualified type>` for a `ConstructorExpression` (its `function`), else
  the expression as written (`sysx:sourceText`, on one line: `takeOutcome.ok`, `ok`). A
  succession is a `SuccessionAsUsage` or a `TransitionUsage` such an action definition owns, each
  end named as a step is, guarded when a transition has a `guardExpression`; an end the tool
  names no step of gives no fact. A guard is kept as written (`text`, `sysx:sourceText`, which is
  an OpenSysML 0.12.1 extension), `negated` for an `OperatorExpression` `not`, and `reads` is
  `(step, feature)` for a `FeatureChainExpression` of an accept's payload parameter of the same
  action (`takeOutcome.ok`) or `("", name)` for a `FeatureReferenceExpression` of an attribute
  the action owns (`ok`), `None` for any other guard (a comparison, a parenthesised or longer
  chain). Steps and successions come out sorted by name, never in source order;
- an action attribute is an `AttributeUsage` with no direction that an exact `ActionDefinition`
  of the model owns directly (a directed attribute is a parameter, and is in `directed`); its
  type is the first one it names, a library's too, or `None`;
- a perform is a `PerformActionUsage` a definition of the model owns (outside a library package):
  its `action` is the first of its types that is an `ActionDefinition` (a library's too), and its
  bindings are, for each port usage it owns that is given a value (`in port x = Checkout::x;`),
  the port's declared name and the qualified name of the feature the value's `referent` names,
  `None` where the value is no reference to a feature; a port with no value is no binding;
- a joining is a `ConnectionUsage` or `InterfaceUsage` with two ends, written in a definition or
  another named element: its `ownedEndFeature`s (`connect a to b`), or else its owned features
  marked `isEnd` (`end a ::> payments.invoices;` in its body); a `bind`, a
  `BindingConnectorAsUsage`, is none. Each end's `ownedReferenceSubsetting` refers to a feature,
  or to a `Feature` whose `chainingFeature`s are its chain (`payments.api.requests`); the end
  goes through the first of them when that is a `PartUsage` the joining's owner owns, and the
  end's fact is that part usage's type. Its `not_in_graph` is the `reason` of its first owned
  `MetadataUsage` typed by `Mage::NotInGraph`. Its `ports` are the port usages the two ends
  reach: the last feature of the end's chain (or its one feature), when that is a `PortUsage`
  declared in a document and outside a library package, else `None`;
- a metadata usage's values are read by the name of the feature each redefines (`one`, `other`,
  `reason`): a `@Mage::NotConnected`'s owner is the element that owns it;
- an element's kind is its `@type` (`ActionDefinition` an `action def`, `RequirementUsage` a
  `requirement`, `ViewUsage` a `view`, and so on), and `other` for a type MAGE names no kind of (a
  flow's `PayloadFeature` child among them);
  its sources are the `path` and `quote` of its owned `MetadataUsage`s typed by `Mage::Source`;
- a case is a `VerificationCaseDefinition` or a `UseCaseDefinition`: its subject is the type of
  the member of its own `SubjectMembership`, its actors those of its own `ActorMembership`s, its
  steps the types of the `ActionUsage`s it owns, and what it verifies is read from each
  `RequirementVerificationMembership` of the requirement its own `ObjectiveMembership` holds; its
  `objective` is the first `Documentation` of that requirement, stripped (`""` for an objective
  with no doc, `None` for a case with no objective), its `untyped` members are the names of
  its own actors and action usages that name no type (an unnamed one by its `sysx:positionalName`),
  and its `not_in_graph` is read as a joining's is;
- the requirement a `verify` or a `satisfy` names is the type of the requirement usage its
  `ownedReferenceSubsetting` refers to, or else its own type (`requirement x : R`);
- a satisfaction is a `SatisfyRequirementUsage` that is not `isNegated`; what satisfies it is
  OpenSysML's `subject` (the feature its `by` names), or else its owner, read when that is a
  `PartUsage` (by its type) or a `PartDefinition` (then `by_definition` is true);
  `@Mage::NotVerifying` and
  `@Mage::NotAUseCase`, `@Mage::Crossing` and `@Mage::Separate` are read as
  `@Mage::NotConnected` is (the port a crossing goes through is the attribute `through`);
- `@Mage::Specification`, `@Mage::Property` and `@Mage::NotSpecified` are read the same way, and
  each is about the qualified names of its `annotatedElement`s (`about A, B`, in the order
  written) or, with none, the element that owns it; a `Property`'s owner is that element too;
- a dependency gives one tie per `client` and `supplier`;
- a reference is a `Subclassification` (`specific` to `general`), a `FeatureTyping`
  (`typedFeature` to `type`) or a `ConjugatedPortTyping` (to its `portDefinition`), from the
  nearest element with a qualified name, between two elements of the model;
- an unnamed joining or dependency is named by its `sysx:positionalName`.

**A name declared more than once in one namespace is a problem of `check`**, also MAGE's own code
over the API JSON: OpenSysML's edit names an element by its qualified name, so `add_ids` could not
tell the declarations apart. Its `name-conflict` warning is not used: it misses declarations of
two kinds and fires on valid models. Only the first declaration of a name carries a
`qualifiedName`; each is read by its `declaredName` (or the `name` a redefinition gives it, or an
alias membership's `memberName`) and its owner. A top-level name in two documents makes the whole
model unconvertible, so then each document is read alone. A short name is not read: OpenSysML's
edit tells `part def <A> First` from `part def A` apart.

**Ids are added one edit per file, with that file first in the list parsed**: OpenSysML's edit
finds no owner outside the first document. **Edits** (`edit`) are written the same way, one
document at a time in the order the edits first name them, each document's edits in one editor
and one `apply()`, which validates the result: when the tool refuses, the edits are tried again
one more at a time to name the first it refuses. No client error leaves the adapter: each is a
`SysmlInvalid` with one problem that names the edit.
"""

import asyncio
import json
import re
import threading
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

import opensysml
from mage_core import sysml as view_data
from mage_core.errors import ToolFailed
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
    SentField,
    Separation,
    Source,
    SpecificationMark,
    Step,
    Succession,
    SuccessionGuard,
    SysmlDocument,
    SysmlInvalid,
    SysmlProblem,
    TopMember,
    WayInTie,
    repeated_name,
)
from opensysml.conversion import ExperimentalFeatureWarning

type _Json = dict[str, Any]

_KINDS: dict[str, ElementKind] = {
    "Package": "package",
    "PartDefinition": "part def",
    "PartUsage": "part",
    "PortDefinition": "port def",
    "PortUsage": "port",
    "ItemDefinition": "item def",
    "AttributeDefinition": "attribute def",
    "EnumerationDefinition": "enum def",
    "InterfaceDefinition": "interface def",
    "InterfaceUsage": "interface",
    "ConnectionUsage": "connection",
    "Dependency": "dependency",
    "ActionDefinition": "action def",
    "RequirementDefinition": "requirement def",
    "RequirementUsage": "requirement",
    "VerificationCaseDefinition": "verification def",
    "UseCaseDefinition": "use case def",
    "ConcernDefinition": "concern def",
    "ViewpointDefinition": "viewpoint def",
    "ViewDefinition": "view def",
    "ViewUsage": "view",
    "AttributeUsage": "attribute",
    "ItemUsage": "item",
    "ActionUsage": "action",
    "AcceptActionUsage": "accept",
    "SendActionUsage": "send",
    "PerformActionUsage": "perform",
    "SuccessionAsUsage": "succession",
    "TransitionUsage": "transition",
    "DecisionNode": "decision",
    "StateDefinition": "state def",
    "StateUsage": "state",
    "FlowUsage": "flow",
    "SuccessionFlowUsage": "flow",
    "FlowConnectionUsage": "flow",
    "ReferenceUsage": "reference",
}
_IDENTIFIED_USAGES = frozenset({"PartUsage", "PortUsage", "InterfaceUsage", "ConnectionUsage"})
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
_MARKS = (_SPECIFICATION, _PROPERTY, _NOT_SPECIFIED)
_JOININGS: dict[str, Literal["connection", "interface"]] = {
    "ConnectionUsage": "connection",
    "InterfaceUsage": "interface",
}
_CASES: dict[str, Literal["verification", "use case"]] = {
    "VerificationCaseDefinition": "verification",
    "UseCaseDefinition": "use case",
}
_REFERRING = {
    "Subclassification": ("specific", "general"),
    "FeatureTyping": ("typedFeature", "type"),
    "ConjugatedPortTyping": ("typedFeature", "portDefinition"),
}
"""The references a declaration makes, as (its side, the referred side) of the relationship: a
conjugated port type refers to the port definition itself, not to its `~` conjugate."""

_api_json_lock = threading.Lock()
"""`warnings.catch_warnings` changes the process's filters, so the conversions that use it take
turns."""


@dataclass(frozen=True)
class _Element:
    type: str
    qualified_name: str
    document: str
    library: bool
    doc: str | None
    element_id: str | None
    project_id: str | None
    realizations: tuple[str, ...]
    unassigned: tuple[str, ...]
    sources: tuple[Source, ...]
    planned: tuple[Planned, ...]

    @property
    def identified(self) -> bool:
        """Whether MAGE gives it an `ElementId`: a definition, or a main usage."""
        return self.type.endswith("Definition") or self.type in _IDENTIFIED_USAGES


@dataclass(frozen=True)
class _Read:
    elements: tuple[_Element, ...]
    libraries: frozenset[str]
    joinings: tuple[Joining, ...]
    dependencies: tuple[DependencyTie, ...]
    references: tuple[tuple[str, str], ...]
    not_connected: tuple[NotConnected, ...]
    cases: tuple[Case, ...]
    satisfactions: tuple[Satisfaction, ...]
    not_verifying: tuple[NotVerifying, ...]
    not_use_cases: tuple[NotAUseCase, ...]
    imports: tuple[Import, ...]
    crossing_answers: tuple[CrossingAnswer, ...]
    separations: tuple[Separation, ...]
    specifications: tuple[SpecificationMark, ...]
    property_marks: tuple[PropertyMark, ...]
    not_specified: tuple[NotSpecified, ...]
    no_requirements: tuple[NoRequirements, ...]
    way_ins: tuple[WayInTie, ...] = ()
    not_ways_in: tuple[NotAWayIn, ...] = ()
    exit_ties: tuple[ExitTie, ...] = ()
    exits_not_modelled: tuple[ExitLeftOut, ...] = ()


def _integer(text: str | None) -> int | None:
    """A metadata value read as an integer; None when there is none."""
    return int(text) if text is not None and text.lstrip("-").isdigit() else None


def _ref(value: object) -> str | None:
    return cast(str, cast(_Json, value)["@id"]) if isinstance(value, dict) else None


class _Index:
    """The API JSON's objects, indexed once for every reader of the facts: by id, and by owner.
    The lookups the readers share are here, so that each means one thing."""

    def __init__(self, objects: list[_Json], names: Sequence[str]) -> None:
        self.objects = objects
        self._names = names  # the documents' paths, in the order they were given
        self._by_id = {cast(str, o["@id"]): o for o in objects}
        self._owned: dict[str, list[_Json]] = {}
        for o in objects:
            owner = _ref(o.get("owner"))
            if owner is not None:
                self._owned.setdefault(owner, []).append(o)

    def get(self, reference: object) -> _Json | None:
        """What a reference (`{"@id": ...}`) refers to; None for no reference."""
        return self._by_id.get(_ref(reference) or "")

    def first(self, o: _Json, key: str) -> _Json | None:
        """What `key` of `o` refers to, the first of a list of references."""
        value: object = o.get(key)
        if isinstance(value, list):
            value = cast(list[object], value)[0] if value else None
        return self.get(value)

    def owner_of(self, o: _Json) -> _Json | None:
        return self.get(o.get("owner"))

    def owned(self, o: _Json) -> list[_Json]:
        """The objects whose `owner` is `o`, in the order the tool wrote them."""
        return self._owned.get(o["@id"], [])

    def typed(self, usage: _Json) -> str | None:
        """The qualified name of the first of its types that the tool wrote (None when it has
        none, or the type has no qualified name)."""
        types = [self.get(t) for t in cast(list[object], usage.get("type") or [])]
        return next((cast(str, t.get("qualifiedName")) for t in types if t), None)

    def in_library(self, o: _Json) -> bool:
        """Whether `o` is a library package or inside one, or is itself a library stub
        (`isLibraryElement`): an imported member such as `ScalarValues::Real` has no owner chain
        to a `LibraryPackage`."""
        if o.get("isLibraryElement"):
            return True
        while o["@type"] != "LibraryPackage":
            above = self.owner_of(o)
            if above is None:
                return False
            o = above
        return True

    def place(self, o: _Json) -> tuple[str, bool]:
        """Its document, and whether it is inside a library package. The document is that of its
        top-level element, found through every owner, an unnamed usage's too."""
        top, library = o, o["@type"] == "LibraryPackage"
        while "sysx:sourceDocument" not in top and (above := self.owner_of(top)):
            top, library = above, library or above["@type"] == "LibraryPackage"
        document = top.get("sysx:sourceDocument") or (
            self._names[0] if len(self._names) == 1 else None
        )
        if document is None:
            raise RuntimeError(f"OpenSysML named no document for {_name(o)}")
        return cast(str, document), library


def _imports(index: _Index) -> tuple[Import, ...]:
    """Each `import` the documents write (never one inside a library package), with what it
    imports, resolved. A `NamespaceImport` is `X::*`; a `MembershipImport` is `X::Y`, or, with
    `isRecursive`, `X::**`."""
    found: list[Import] = []
    for o in index.objects:
        if o["@type"] not in ("NamespaceImport", "MembershipImport") or "sysx:sourceLine" not in o:
            continue
        document, inside_library = index.place(o)
        owner = index.get(o.get("owningNamespace"))
        if inside_library or owner is None or "qualifiedName" not in owner:
            continue
        if o["@type"] == "NamespaceImport":
            imported = index.get(o.get("importedNamespace"))
        else:
            membership = index.get(o.get("importedMembership"))
            imported = index.get(membership.get("memberElement")) if membership else None
        if imported is None or "qualifiedName" not in imported:
            continue
        found.append(
            Import(
                owner=cast(str, owner["qualifiedName"]),
                document=document,
                imported=cast(str, imported["qualifiedName"]),
                wildcard=o["@type"] == "NamespaceImport" or bool(o.get("isRecursive")),
                visibility=cast(Literal["public", "private", "protected"], o["visibility"]),
                library=index.in_library(imported),
            )
        )
    return tuple(
        sorted(found, key=lambda i: (i.document, i.owner, i.imported, i.wildcard, i.visibility))
    )


_TOP_KINDS: dict[str, Literal["import", "doc", "comment", "metadata"]] = {
    "NamespaceImport": "import",
    "MembershipImport": "import",
    "Documentation": "doc",
    "Comment": "comment",
    "MetadataUsage": "metadata",
}


def _top_members(index: _Index, names: Sequence[str]) -> tuple[TopMember, ...]:
    """Each element with no name that a document declares at its top, outside every package: a
    member of a document's root namespace (a `Namespace` with no qualified name), in the
    documents given (a library stub's is none of them)."""
    found: list[TopMember] = []
    for o in index.objects:
        if o["@type"] != "Namespace" or "qualifiedName" in o:
            continue
        for reference in cast(list[object], o.get("ownedMember") or []):
            member = index.get(reference)
            if member is None or member["@type"] not in _TOP_KINDS:
                continue
            if "sysx:sourceLine" not in member:
                continue
            # OpenSysML names no document when it was given one alone
            document = member.get("sysx:sourceDocument") or (names[0] if len(names) == 1 else None)
            if document in names:
                found.append(
                    TopMember(
                        cast(str, document),
                        cast(int, member["sysx:sourceLine"]),
                        _TOP_KINDS[member["@type"]],
                    )
                )
    order = {name: i for i, name in enumerate(names)}
    return tuple(sorted(found, key=lambda m: (order[m.document], m.line)))


def _api_json(model: Any) -> list[_Json]:
    # The API JSON is experimental, as the spec says, and the client warns so on every
    # conversion: the warning is the notice MAGE has read, not a fault.
    with _api_json_lock, warnings.catch_warnings():
        warnings.simplefilter("ignore", ExperimentalFeatureWarning)
        conversion = model.convert("api-json", include_library_stubs=True)
    return cast(list[_Json], json.loads(conversion.content))


def _reached_port(end: object, index: _Index) -> str | None:
    """The port usage of the model an end of a connector reaches: the last feature of its chain
    (or its one feature), when that is a `PortUsage` declared in a document and not inside a
    library package."""
    written = index.get(end)
    subsetting = index.get(written.get("ownedReferenceSubsetting")) if written else None
    feature = index.get(subsetting.get("referencedFeature")) if subsetting else None
    if feature is None:
        return None
    chain = cast(list[object], feature.get("chainingFeature") or [])
    last = index.get(chain[-1]) if chain else feature
    if (
        last is None
        or last["@type"] != "PortUsage"
        or "qualifiedName" not in last
        or "sysx:sourceLine" not in last
        or index.in_library(last)
    ):
        return None
    return cast(str, last["qualifiedName"])


def _port_facts(index: _Index) -> tuple[tuple[PortTyping, ...], tuple[Bind, ...]]:
    """The port usages of the model typed by one of its own port definitions, and its binds.

    - A `PortUsage` declared in a document, outside a library package, gives a `PortTyping` for
      each of its own `FeatureTyping`s to a `PortDefinition` of the model (its `type`), and for
      each `ConjugatedPortTyping` (its `portDefinition`, conjugated).
    - A `BindingConnectorAsUsage` written in a named element gives a `Bind`: its owner, its
      document and the port usage each of its two `connectorEnd`s reaches, as a joining's end
      is read."""

    def own_port_definition(o: _Json | None) -> str | None:
        if (
            o is None
            or o["@type"] != "PortDefinition"
            or "sysx:sourceLine" not in o
            or index.in_library(o)
        ):
            return None
        return cast(str, o["qualifiedName"])

    ports: set[PortTyping] = set()
    binds: list[Bind] = []
    for o in index.objects:
        if "sysx:sourceLine" not in o or index.in_library(o):
            continue
        if o["@type"] == "PortUsage" and "qualifiedName" in o:
            for typing in index.owned(o):
                if _ref(typing.get("typedFeature")) != o["@id"]:
                    continue
                if typing["@type"] == "FeatureTyping":
                    definition = own_port_definition(index.get(typing.get("type")))
                    conjugated = False
                elif typing["@type"] == "ConjugatedPortTyping":
                    definition = own_port_definition(index.get(typing.get("portDefinition")))
                    conjugated = True
                else:
                    continue
                if definition is not None:
                    ports.add(PortTyping(cast(str, o["qualifiedName"]), definition, conjugated))
        elif o["@type"] == "BindingConnectorAsUsage":
            owner = index.owner_of(o)
            ends = cast(list[object], o.get("connectorEnd") or [])
            if owner is None or "qualifiedName" not in owner or len(ends) != 2:
                continue
            binds.append(
                Bind(
                    cast(str, owner["qualifiedName"]),
                    index.place(o)[0],
                    (_reached_port(ends[0], index), _reached_port(ends[1], index)),
                )
            )
    return (
        tuple(sorted(ports, key=lambda p: p.port)),
        tuple(sorted(binds, key=_bind_order)),
    )


def _bind_order(bind: Bind) -> tuple[str, str, str, str]:
    one, other = bind.ports
    return bind.owner, bind.document, one or "", other or ""


def _errors(model: Any) -> tuple[SysmlProblem, ...]:
    # OpenSysML names each document as it was given, in a diagnostic as in the API JSON
    return tuple(
        SysmlProblem(str(d.file), d.start_line, d.message)
        for d in model.diagnostics
        if d.severity == "error"
    )


_DIRECTED_KINDS: dict[str, Literal["item", "attribute", "port"]] = {
    "ItemUsage": "item",
    "AttributeUsage": "attribute",
    "PortUsage": "port",
}


def _directed(index: _Index) -> tuple[DirectedFeature, ...]:
    """Each feature a definition of the model owns that is declared `in`, `out` or `inout`
    (the API JSON's `direction`, of a feature the definition owns through a `FeatureMembership`:
    a case's subject and actors are `in` by their kind and are no such feature). Its type is the
    first one it names, a library's too; a port typed `~P` is conjugated, which its own
    `ConjugatedPortTyping` says."""
    found: list[DirectedFeature] = []
    for o in index.objects:
        direction = o.get("direction")
        owner = index.owner_of(o)
        if (
            direction not in ("in", "out", "inout")
            or "sysx:sourceLine" not in o
            or owner is None
            or not owner["@type"].endswith("Definition")
            or "qualifiedName" not in owner
            or (index.get(o.get("owningMembership")) or {}).get("@type") != "FeatureMembership"
            or index.in_library(o)
        ):
            continue
        name = o.get("declaredName") or o.get("name")
        if not name:
            continue
        types = [index.get(t) for t in cast(list[object], o.get("type") or [])]
        typings = [index.get(t) for t in cast(list[object], o.get("ownedTyping") or [])]
        found.append(
            DirectedFeature(
                owner=cast(str, owner["qualifiedName"]),
                name=cast(str, name),
                direction=direction,
                kind=_DIRECTED_KINDS.get(o["@type"], "other"),
                type=next(
                    (cast(str, t["qualifiedName"]) for t in types if t and "qualifiedName" in t),
                    None,
                ),
                conjugated=any(
                    t is not None and t["@type"] == "ConjugatedPortTyping" for t in typings
                ),
            )
        )
    return tuple(sorted(found, key=lambda d: (d.owner, d.name, d.direction)))


@dataclass(frozen=True)
class _Declaration:
    name: str
    namespace: tuple[str, str] | None  # (its document, its owner's id); None: the top level
    qualified_name: str
    document: str
    line: int


def _declarations(index: _Index) -> list[_Declaration]:
    """The named declarations of the documents, but those inside a library package. OpenSysML
    writes a `qualifiedName` only on the first declaration of a name in its namespace, so a
    declaration is read by its name and its owner: its `declaredName`, the `name` a redefinition
    gives it (`part :>> engine;`), or an alias's `memberName` (`alias First for Q::Z;`, a
    `Membership`)."""

    def name_of(o: _Json) -> str:
        alias = o.get("sysx:declaredKeyword") == "alias"
        return cast(
            str,
            (o.get("memberName") if alias else None)
            or o.get("declaredName")
            or o.get("name")
            or "",
        )

    def qualified(o: _Json) -> str:
        if "qualifiedName" in o:
            return cast(str, o["qualifiedName"])
        owner = index.owner_of(o)
        above = qualified(owner) if owner is not None else ""
        return f"{above}::{name_of(o)}" if above else name_of(o)

    found: list[_Declaration] = []
    for o in index.objects:
        if not name_of(o) or "sysx:sourceLine" not in o:
            continue
        above: list[_Json] = []
        while (owner := index.owner_of(above[-1] if above else o)) is not None:
            above.append(owner)
        if any(a["@type"] == "LibraryPackage" for a in above):
            continue
        document = index.place(o)[0]
        # a document's own namespace has no owner: its members are the model's top level
        top_level = not above or index.owner_of(above[0]) is None
        found.append(
            _Declaration(
                name=name_of(o),
                namespace=None if top_level else (document, cast(str, above[0]["@id"])),
                qualified_name=qualified(o),
                document=document,
                line=cast(int, o["sysx:sourceLine"]),
            )
        )
    return found


def _repeats(
    declarations: Sequence[_Declaration], names: Sequence[str]
) -> tuple[SysmlProblem, ...]:
    """A problem at each declaration after the first of its name in its namespace."""
    order = {name: i for i, name in enumerate(names)}
    first: dict[tuple[tuple[str, str] | None, str], _Declaration] = {}
    found: list[SysmlProblem] = []
    for d in sorted(declarations, key=lambda d: (order[d.document], d.line)):
        earlier = first.setdefault((d.namespace, d.name), d)
        if earlier is not d:
            found.append(
                repeated_name(
                    d.qualified_name,
                    path=d.document,
                    line=d.line,
                    first_path=earlier.document,
                    first_line=earlier.line,
                )
            )
    return tuple(found)


_PLACE = re.compile(r"(\S+?):(\d+):\d+")
"""A place in a conversion error's message, `<document>:<line>:<column>`."""


def _unconverted(
    error: opensysml.ConversionError, names: Sequence[str], tops: frozenset[TopMember] = frozenset()
) -> tuple[SysmlProblem, ...]:
    """The problems of a model OpenSysML parses and cannot convert, in the tool's own words: one
    at each of its diagnostics that names a document; else one at the first document its message
    names, with the next document it names as a second place (an element of one document whose
    id lands on another's); else one at the first document."""
    message = str(cast(object, error.message))
    words = f"{UNCONVERTED}: {message}"
    diagnostics = [d for d in cast(list[Any], error.diagnostics) if str(d.file) in names]
    if diagnostics:
        return tuple(
            SysmlProblem(str(d.file), int(d.start_line), f"{words} ({d.message})")
            for d in diagnostics
        )
    places = [(path, int(line)) for path, line in _PLACE.findall(message) if path in names]
    if not places:
        return (SysmlProblem(names[0], 1, words),) if names else ()
    (path, line), *others = places
    second = next((other for other, _ in others if other != path), None)
    if any((top.document, top.line) == (path, line) for top in tops):
        words = f"{words}. {UNNAMED_AT_THE_TOP}"
    return (SysmlProblem(path, line, words, first_path=second),)


def _about(metadata: _Json, index: _Index, owner: _Json) -> tuple[str, ...]:
    """The qualified names a metadata usage names after `about`, in the order written; with none
    (it is written inside an element), the element that owns it."""
    named = (
        (index.get(a) or {}).get("qualifiedName")
        for a in cast(list[object], metadata.get("annotatedElement") or [])
    )
    return tuple(cast(str, n) for n in named if n is not None) or (
        cast(str, owner["qualifiedName"]),
    )


type _StepKind = Literal["accept", "send", "decide", "merge", "fork", "join", "action", "other"]
_STEP_KINDS: dict[str, _StepKind] = {
    "AcceptActionUsage": "accept",
    "SendActionUsage": "send",
    "DecisionNode": "decide",
    "MergeNode": "merge",
    "ForkNode": "fork",
    "JoinNode": "join",
    "ActionUsage": "action",
}
_SUCCESSIONS = frozenset({"SuccessionAsUsage", "TransitionUsage"})


def _short(o: _Json | None) -> str | None:
    """A step's name: its own, or the last segment of OpenSysML's positional name."""
    if o is None:
        return None
    named = o.get("declaredName") or o.get("name")
    positional = cast(str | None, o.get("sysx:positionalName"))
    return cast(str | None, named) or (positional.rsplit("::", 1)[-1] if positional else None)


def _written(o: _Json) -> str | None:
    """An expression's source text, on one line."""
    text = cast(str | None, o.get("sysx:sourceText"))
    return " ".join(text.split()) if text else None


def _guard(transition: _Json, index: _Index) -> SuccessionGuard | None:
    """The guard of a transition: what it reads, whether `not` negates it, and its text. It reads
    `(step, feature)` when it is a feature of what an accept of the action takes in
    (`takeOutcome.ok`), and `("", name)` when it is an attribute of the action itself (`ok`);
    any other guard reads nothing."""
    guard = index.first(transition, "guardExpression")
    if guard is None:
        return None
    action = _ref(transition.get("owner"))
    expression, negated = guard, False
    if guard["@type"] == "OperatorExpression" and guard.get("operator") == "not":
        argument = index.first(guard, "argument")
        if argument is not None:
            expression, negated = argument, True
    reads: tuple[str, str] | None = None
    if expression["@type"] == "FeatureReferenceExpression":
        referent = index.first(expression, "referent")
        if (
            referent is not None
            and referent["@type"] == "AttributeUsage"
            and _ref(referent.get("owner")) == action
        ):
            reads = ("", cast(str, referent["declaredName"]))
    elif expression["@type"] == "FeatureChainExpression":
        argument = index.first(expression, "argument")
        step = index.first(argument, "referent") if argument is not None else None
        taken = index.first(step, "payloadParameter") if step is not None else None
        if (
            step is not None
            and step["@type"] == "AcceptActionUsage"
            and _ref(step.get("owner")) == action
            and taken is not None
            and index.first(expression, "targetFeature") is taken
        ):
            reads = (cast(str, _short(step)), cast(str, taken["declaredName"]))
    return SuccessionGuard(reads, negated, _written(guard) or "")


def _sent(send: _Json, index: _Index) -> str | None:
    """What a send sends: `new <Type qualified>` for an instance expression, else the expression
    as written (`takeOutcome.ok`, `ok`)."""
    payload = index.first(send, "sysx:payload")
    if payload is None:
        return None
    made = index.first(payload, "function") if payload["@type"] == "ConstructorExpression" else None
    if made is not None and "qualifiedName" in made:
        return f"new {made['qualifiedName']}"
    return _written(payload)


def _constructor_args(source: str) -> list[str]:
    """The top-level comma-separated argument texts inside the outermost `(...)` of a `new T(...)`
    expression, respecting nested delimiters, string/quoted literals and comments."""
    open_at = source.find("(")
    if open_at == -1:
        return []
    args: list[str] = []
    start = open_at + 1
    depth = 0
    quote: str | None = None
    i = start
    end = len(source)
    while i < end:
        ch = source[i]
        if quote is not None:
            if ch == "\\" and i + 1 < end:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            continue
        if ch == "/" and i + 1 < end and source[i + 1] == "/":
            nl = source.find("\n", i + 2)
            i = end if nl == -1 else nl + 1
            continue
        if ch == "/" and i + 1 < end and source[i + 1] == "*":
            close = source.find("*/", i + 2)
            i = end if close == -1 else close + 2
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0 and ch == ")":
                piece = source[start:i].strip()
                if piece or args:
                    args.append(piece)
                return args
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            args.append(source[start:i].strip())
            start = i + 1
        i += 1
    return args


def _assigned_name(raw: str) -> str | None:
    """The field name on the left of a top-level `=` in one argument text (`name = expr`), or
    `None` when the argument is positional."""
    depth = 0
    quote: str | None = None
    i = 0
    end = len(raw)
    while i < end:
        ch = raw[i]
        if quote is not None:
            if ch == "\\" and i + 1 < end:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "=" and depth == 0:
            prev = raw[i - 1] if i > 0 else ""
            nxt = raw[i + 1] if i + 1 < end else ""
            if prev not in ("=", "!", "<", ">") and nxt != "=":
                name = raw[:i].strip().strip("'")
                return name or None
        i += 1
    return None


def _literal_value(arg: _Json, index: _Index) -> str | None:
    """The literal value of a Boolean (`"true"` / `"false"`) or enumeration member (qualified name)
    expression as OpenSysML reads it, or `None` for any other expression."""
    if arg["@type"] == "LiteralBoolean":
        return "true" if arg.get("value") else "false"
    if arg["@type"] == "FeatureReferenceExpression":
        referent = index.first(arg, "referent")
        if (
            referent is not None
            and referent["@type"] == "EnumerationUsage"
            and "qualifiedName" in referent
        ):
            return cast(str, referent["qualifiedName"])
    return None


def _positional_names(made: _Json | None, index: _Index) -> list[str]:
    """The declared feature names of a constructed type, in source member order."""
    if made is None:
        return []
    features = [
        o
        for o in index.owned(made)
        if o["@type"] in ("AttributeUsage", "ItemUsage", "ReferenceUsage", "Feature")
        and o.get("declaredName")
    ]
    features.sort(key=lambda o: cast(int, o.get("sysx:memberIndex", 0)))
    return [cast(str, o["declaredName"]) for o in features]


def _sent_fields(send: _Json, index: _Index) -> tuple[SentField, ...]:
    """The fields assigned in a `send new T(...)`, each with its Boolean or enumeration literal
    from OpenSysML's own AST (`None` for any other value), sorted by field name."""
    payload = index.first(send, "sysx:payload")
    if payload is None or payload["@type"] != "ConstructorExpression":
        return ()
    args = [index.get(a) for a in cast(list[object], payload.get("argument") or [])]
    if not args:
        return ()
    raw_args = _constructor_args(cast(str, payload.get("sysx:sourceText") or ""))
    positional = _positional_names(index.first(payload, "function"), index)
    found: list[SentField] = []
    for i, arg in enumerate(args):
        if arg is None:
            continue
        name = _assigned_name(raw_args[i]) if i < len(raw_args) else None
        if name is None:
            if i >= len(positional):
                continue
            name = positional[i]
        found.append(SentField(name, _literal_value(arg, index)))
    return tuple(sorted(found, key=lambda f: (f.name, f.literal or "")))


def _attributes(index: _Index) -> tuple[ActionAttribute, ...]:
    """The attributes each action definition of the model owns itself, sorted. A directed one is
    a parameter of the action, not one of its attributes."""
    found: list[ActionAttribute] = []
    for o in index.objects:
        action = index.owner_of(o)
        if (
            o["@type"] == "AttributeUsage"
            and "sysx:sourceLine" in o
            and o.get("direction") is None
            and action is not None
            and action["@type"] == "ActionDefinition"
            and "sysx:sourceLine" in action
            and (name := o.get("declaredName")) is not None
        ):
            kind = index.first(o, "type")
            found.append(
                ActionAttribute(
                    cast(str, action["qualifiedName"]),
                    cast(str, name),
                    cast(str | None, kind.get("qualifiedName")) if kind else None,
                )
            )
    return tuple(sorted(found, key=lambda a: (a.action, a.name)))


def _steps(index: _Index) -> tuple[tuple[Step, ...], tuple[Succession, ...]]:
    """The steps and successions each action definition of the model owns itself, sorted: a step
    is an action usage or a control node it owns (another kind of action usage is `other`), and a
    succession a `SuccessionAsUsage` or a `TransitionUsage` (`first d if g then b;`, guarded when
    it has a guard), each end named by its step's name. An end the tool names no step of is no
    fact."""

    def via(o: _Json) -> str | None:
        accept = o["@type"] == "AcceptActionUsage"
        receiver = index.first(o, "receiverArgument" if accept else "sysx:receiver")
        if receiver is None or (o["@type"] == "SendActionUsage" and not o.get("sysx:isVia")):
            return None
        referent = index.first(receiver, "referent")
        return cast(str | None, referent.get("qualifiedName")) if referent else None

    def accepted(o: _Json) -> _Json | None:
        return index.first(o, "payloadParameter") if o["@type"] == "AcceptActionUsage" else None

    def payload(o: _Json) -> str | None:
        parameter = accepted(o)
        payload_type = index.first(parameter, "type") if parameter else None
        return cast(str | None, payload_type.get("qualifiedName")) if payload_type else None

    def payload_name(o: _Json) -> str | None:
        parameter = accepted(o)
        return cast(str | None, parameter.get("declaredName")) if parameter else None

    steps: list[Step] = []
    successions: list[Succession] = []
    for action in index.objects:
        if (
            action["@type"] != "ActionDefinition"
            or "sysx:sourceLine" not in action
            or index.in_library(action)
        ):
            continue
        name = cast(str, action["qualifiedName"])
        for o in index.owned(action):
            kind = _STEP_KINDS.get(o["@type"]) or (
                "other" if o["@type"].endswith("ActionUsage") else None
            )
            if kind is not None and (step := _short(o)) is not None:
                sent = _sent(o, index) if kind == "send" else None
                fields = _sent_fields(o, index) if kind == "send" else ()
                steps.append(
                    Step(name, step, kind, via(o), payload(o), payload_name(o), sent, fields)
                )
            elif o["@type"] in _SUCCESSIONS:
                transition = o["@type"] == "TransitionUsage"
                source = _short(index.first(o, "source" if transition else "sourceFeature"))
                target = _short(index.first(o, "target" if transition else "targetFeature"))
                if source is not None and target is not None:
                    guarded = transition and bool(o.get("guardExpression"))
                    guard = _guard(o, index) if guarded else None
                    successions.append(Succession(name, source, target, guarded, guard))
    return (
        tuple(sorted(steps, key=lambda s: (s.action, s.name))),
        tuple(sorted(successions, key=lambda s: (s.action, s.source, s.target, s.guarded))),
    )


def _read(index: _Index) -> _Read:
    place, typed = index.place, index.typed

    def named_owner_of(o: _Json) -> _Json | None:
        found = index.owner_of(o)
        return found if found is not None and "qualifiedName" in found else None

    def values(usage: _Json) -> list[str]:
        literals = (index.get(f.get("value")) for f in index.owned(usage))
        return [
            cast(str, lit["value"]) for lit in literals if lit and lit["@type"] == "LiteralString"
        ]

    def named_values(usage: _Json) -> dict[str, str]:
        """A metadata usage's string and integer values, by the name of the feature each one
        redefines (an integer as its digits)."""
        found: dict[str, str] = {}
        for feature in index.owned(usage):
            literal = index.get(feature.get("value"))
            redefined = index.get(feature.get("redefines"))
            if not literal or not redefined:
                continue
            if literal["@type"] == "LiteralString":
                value = cast(str, literal["value"])
            elif literal["@type"] == "LiteralInteger":
                value = str(literal["value"])
            else:
                continue
            found.setdefault(cast(str, redefined.get("declaredName")), value)
        return found

    elements: list[_Element] = []
    for o in index.objects:
        if "qualifiedName" not in o or "sysx:sourceLine" not in o or o["@type"] == "MetadataUsage":
            continue
        document, library = place(o)
        members = index.owned(o)
        docs = [cast(str, m["body"]).strip() for m in members if m["@type"] == "Documentation"]
        metadata = [m for m in members if m["@type"] == "MetadataUsage"]
        elements.append(
            _Element(
                type=o["@type"],
                qualified_name=o["qualifiedName"],
                document=document,
                library=library,
                doc=docs[0] if docs else None,
                element_id=o["elementId"] if o.get("sysx:declaredId") else None,
                project_id=o.get("sysx:projectId"),
                realizations=tuple(
                    v for m in metadata if typed(m) == _REALIZATION for v in values(m)
                ),
                unassigned=tuple(v for m in metadata if typed(m) == _UNASSIGNED for v in values(m)),
                sources=tuple(
                    Source(given.get("path", ""), given.get("quote", ""))
                    for m in metadata
                    if typed(m) == _SOURCE
                    for given in (named_values(m),)
                ),
                planned=tuple(
                    Planned(given.get("target", ""), given.get("reason", ""))
                    for m in metadata
                    if typed(m) == _PLANNED
                    for given in (named_values(m),)
                ),
            )
        )
    declared = {e.qualified_name for e in elements if "::" not in e.qualified_name}
    used = {
        cast(str, o["qualifiedName"]).split("::", 1)[0].strip("'")
        for o in index.objects
        if o.get("isLibraryElement") and o.get("qualifiedName")
    }

    def end_type(end: object, owner: _Json) -> str | None:
        """The type of the part usage an end goes through, when the end's chain of features (or
        its one feature) starts at a part usage of `owner`."""
        written = index.get(end)
        subsetting = index.get(written.get("ownedReferenceSubsetting")) if written else None
        feature = index.get(subsetting.get("referencedFeature")) if subsetting else None
        if feature is None:
            return None
        chain = cast(list[object], feature.get("chainingFeature") or [])
        first = index.get(chain[0]) if chain else feature
        if (
            first is None
            or first["@type"] != "PartUsage"
            or _ref(first.get("owner")) != owner["@id"]
        ):
            return None
        return typed(first)

    def nearest_named(o: _Json | None) -> str | None:
        while o is not None and "qualifiedName" not in o:
            o = index.get(o.get("owner"))
        return cast(str, o["qualifiedName"]) if o is not None else None

    def held(o: _Json, membership: str, member: str) -> list[_Json]:
        """What `o`'s own memberships of the type `membership` hold as `member`."""
        found: list[_Json] = []
        for m in index.owned(o):
            item = index.get(m.get(member))
            if m["@type"] == membership and item is not None:
                found.append(item)
        return found

    def requirement_of(usage: _Json) -> str | None:
        """The definition of the requirement a `satisfy` or a `verify` names: the type of the
        requirement usage it refers to, or else its own type (`requirement x : R`)."""
        subsetting = index.get(usage.get("ownedReferenceSubsetting"))
        named = index.get(subsetting.get("referencedFeature")) if subsetting else usage
        return typed(named) if named is not None else None

    def satisfaction(o: _Json) -> Satisfaction | None:
        """A `satisfy` as its requirement's definition and its satisfier's: the `by` feature
        (OpenSysML's `subject`), or else the element it is written in, read when it is a typed
        part usage or a part definition."""
        owner = index.get(o.get("owner"))
        satisfier = index.get(o.get("subject")) if "subject" in o else owner
        requirement = requirement_of(o)
        by_definition = satisfier is not None and satisfier["@type"] == "PartDefinition"
        if satisfier is not None and satisfier["@type"] == "PartUsage":
            by = typed(satisfier)
        elif satisfier is not None and by_definition:
            by = cast(str, satisfier["qualifiedName"])
        else:
            by = None
        written_in = nearest_named(owner)
        if requirement is None or by is None or written_in is None:
            return None
        return Satisfaction(requirement, by, written_in, by_definition)

    def read_case(o: _Json, kind: Literal["verification", "use case"]) -> Case:
        """A case definition with what its own subject, actors, objective and action usages
        name; an inherited member is not read."""
        objectives = held(o, "ObjectiveMembership", "ownedObjectiveRequirement")
        verified = [
            requirement_of(v)
            for objective in objectives
            for v in held(objective, "RequirementVerificationMembership", "ownedRequirement")
        ]
        objective_docs = [
            cast(str, d["body"]).strip()
            for objective in objectives
            for d in index.owned(objective)
            if d["@type"] == "Documentation"
        ]
        subjects = [typed(s) for s in held(o, "SubjectMembership", "ownedSubjectParameter")]
        actors = [typed(a) for a in held(o, "ActorMembership", "ownedActorParameter")]
        action_usages = [s for s in index.owned(o) if s["@type"] == "ActionUsage"]
        steps = [typed(s) for s in action_usages]
        loose = [
            *(a for a in held(o, "ActorMembership", "ownedActorParameter") if typed(a) is None),
            *(s for s in action_usages if typed(s) is None),
        ]
        unseen = [
            named_values(m).get("reason", "")
            for m in index.owned(o)
            if m["@type"] == "MetadataUsage" and typed(m) == _NOT_IN_GRAPH
        ]
        return Case(
            cast(str, o["qualifiedName"]),
            kind,
            place(o)[0],
            subject=subjects[0] if subjects else None,
            actors=tuple(sorted(a for a in actors if a is not None)),
            verifies=tuple(sorted(v for v in verified if v is not None)),
            steps=tuple(sorted(s for s in steps if s is not None)),
            objective=(objective_docs[0] if objective_docs else "") if objectives else None,
            untyped=tuple(sorted(_member_name(m) for m in loose)),
            not_in_graph=unseen[0] if unseen else None,
        )

    joinings: list[Joining] = []
    dependencies: list[DependencyTie] = []
    references: set[tuple[str, str]] = set()
    not_connected: list[NotConnected] = []
    cases: list[Case] = []
    satisfactions: list[Satisfaction] = []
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
    own = {e.qualified_name for e in elements if not e.library}
    for o in index.objects:
        kind = _JOININGS.get(o["@type"])
        if kind is not None and "sysx:sourceLine" in o:
            owner = index.get(o.get("owner"))
            # `connect a to b` gives `ownedEndFeature`s; ends written out in the body
            # (`end a ::> payments.invoices;`) are owned features marked `isEnd`
            ends = cast(list[object], o.get("ownedEndFeature") or []) or [
                f
                for f in cast(list[object], o.get("ownedFeature") or [])
                if (index.get(f) or {}).get("isEnd")
            ]
            if owner is None or "qualifiedName" not in owner or len(ends) != 2:
                continue  # in an unnamed usage, or not of two ends: nothing to tell
            document, library = place(o)
            if library:
                continue
            reasons = [
                named_values(m).get("reason", "")
                for m in index.owned(o)
                if m["@type"] == "MetadataUsage" and typed(m) == _NOT_IN_GRAPH
            ]
            joinings.append(
                Joining(
                    _name(o),
                    kind,
                    document,
                    cast(str, owner["qualifiedName"]),
                    (end_type(ends[0], owner), end_type(ends[1], owner)),
                    reasons[0] if reasons else None,
                    (_reached_port(ends[0], index), _reached_port(ends[1], index)),
                )
            )
        elif o["@type"] == "Dependency" and "sysx:sourceLine" in o and not place(o)[1]:
            clients, suppliers = (
                [
                    cast(str | None, (index.get(r) or {}).get("qualifiedName"))
                    for r in cast(list[object], o.get(side) or [])
                ]
                for side in ("client", "supplier")
            )
            dependencies.extend(
                DependencyTie(_name(o), client, supplier)
                for client in clients
                if client is not None
                for supplier in suppliers
                if supplier is not None
            )
        elif o["@type"] == "MetadataUsage" and typed(o) == _NOT_CONNECTED:
            owner = named_owner_of(o)
            if owner is None or place(owner)[1]:
                continue
            given = named_values(o)
            not_connected.append(
                NotConnected(
                    cast(str, owner["qualifiedName"]),
                    given.get("one", ""),
                    given.get("other", ""),
                    given.get("reason", ""),
                )
            )
        elif o["@type"] == "MetadataUsage" and typed(o) in (
            _NOT_VERIFYING,
            _NOT_A_USE_CASE,
            _NO_REQUIREMENTS,
        ):
            owner = named_owner_of(o)
            if owner is None or place(owner)[1]:
                continue
            given = named_values(o)
            if typed(o) == _NOT_VERIFYING:
                not_verifying.append(
                    NotVerifying(
                        cast(str, owner["qualifiedName"]),
                        given.get("path", ""),
                        given.get("reason", ""),
                    )
                )
            elif typed(o) == _NO_REQUIREMENTS:
                no_requirements.append(
                    NoRequirements(
                        cast(str, owner["qualifiedName"]),
                        given.get("path", ""),
                        given.get("reason", ""),
                    )
                )
            else:
                not_use_cases.append(
                    NotAUseCase(
                        cast(str, owner["qualifiedName"]),
                        given.get("way", ""),
                        given.get("reason", ""),
                    )
                )
        elif o["@type"] == "MetadataUsage" and typed(o) in (
            _WAY_IN,
            _NOT_A_WAY_IN,
            _EXIT,
            _EXIT_NOT_MODELLED,
        ):
            owner = named_owner_of(o)
            if owner is None or place(owner)[1]:
                continue
            given = named_values(o)
            name = cast(str, owner["qualifiedName"])
            match typed(o):
                case "Mage::WayIn":
                    way_ins.append(WayInTie(name, given.get("path", ""), given.get("symbol", "")))
                case "Mage::NotAWayIn":
                    not_ways_in.append(
                        NotAWayIn(
                            name,
                            given.get("path", ""),
                            given.get("symbol", ""),
                            given.get("reason", ""),
                        )
                    )
                case "Mage::Exit":
                    exit_ties.append(
                        ExitTie(
                            name,
                            _integer(given.get("line")),
                            given.get("step", ""),
                            given.get("symbol", ""),
                        )
                    )
                case _:
                    exits_left.append(
                        ExitLeftOut(
                            name,
                            _integer(given.get("line")),
                            given.get("reason", ""),
                            given.get("symbol", ""),
                        )
                    )
        elif o["@type"] == "MetadataUsage" and typed(o) in (_CROSSING, _SEPARATE):
            owner = named_owner_of(o)
            if owner is None or place(owner)[1]:
                continue
            given = named_values(o)
            if typed(o) == _CROSSING:
                crossing_answers.append(
                    CrossingAnswer(
                        cast(str, owner["qualifiedName"]),
                        given.get("other", ""),
                        given.get("direction", ""),
                        given.get("through", ""),
                        given.get("definition", ""),
                        given.get("reason", ""),
                    )
                )
            else:
                separations.append(
                    Separation(
                        cast(str, owner["qualifiedName"]),
                        given.get("one", ""),
                        given.get("other", ""),
                        given.get("reason", ""),
                    )
                )
        elif o["@type"] == "MetadataUsage" and typed(o) in _MARKS:
            owner = named_owner_of(o)
            if owner is None:
                continue
            given = named_values(o)
            about = _about(o, index, owner)
            if typed(o) == _SPECIFICATION:
                specifications.append(
                    SpecificationMark(
                        about, place(o)[0], given.get("path", ""), given.get("module", "")
                    )
                )
            elif typed(o) == _PROPERTY:
                property_marks.append(
                    PropertyMark(
                        cast(str, owner["qualifiedName"]),
                        about,
                        given.get("module", ""),
                        given.get("operator", ""),
                        given.get("unstated", ""),
                    )
                )
            else:
                not_specified.append(NotSpecified(about, given.get("reason", "")))
        elif (case_kind := _CASES.get(o["@type"])) is not None and o.get("qualifiedName") in own:
            cases.append(read_case(o, case_kind))
        elif (
            o["@type"] == "SatisfyRequirementUsage"
            and "sysx:sourceLine" in o
            and not o.get("isNegated")  # `not satisfy`
            and not place(o)[1]
            and (satisfied := satisfaction(o)) is not None
        ):
            satisfactions.append(satisfied)
        elif (relation := _REFERRING.get(o["@type"])) is not None:
            referring = nearest_named(index.get(o.get(relation[0])))
            referred = (index.get(o.get(relation[1])) or {}).get("qualifiedName")
            if referring in own and referred in own and referring != referred:
                references.add((referring, cast(str, referred)))
    return _Read(
        tuple(elements),
        frozenset(used - declared),
        joinings=tuple(sorted(joinings, key=lambda j: j.qualified_name)),
        dependencies=tuple(
            sorted(dependencies, key=lambda d: (d.qualified_name, d.client, d.supplier))
        ),
        references=tuple(sorted(references)),
        not_connected=tuple(
            sorted(not_connected, key=lambda n: (n.owner, n.one, n.other, n.reason))
        ),
        cases=tuple(sorted(cases, key=lambda c: c.qualified_name)),
        satisfactions=tuple(sorted(satisfactions, key=lambda s: (s.requirement, s.by, s.owner))),
        not_verifying=tuple(sorted(not_verifying, key=lambda n: (n.owner, n.path, n.reason))),
        not_use_cases=tuple(sorted(not_use_cases, key=lambda n: (n.owner, n.way, n.reason))),
        imports=_imports(index),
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
        no_requirements=tuple(sorted(no_requirements, key=lambda n: (n.owner, n.path, n.reason))),
        way_ins=tuple(sorted(way_ins, key=lambda w: (w.owner, w.path, w.symbol))),
        not_ways_in=tuple(sorted(not_ways_in, key=lambda n: (n.owner, n.path, n.symbol, n.reason))),
        exit_ties=tuple(sorted(exit_ties, key=lambda e: (e.owner, e.line or 0, e.step))),
        exits_not_modelled=tuple(
            sorted(exits_left, key=lambda e: (e.owner, e.line or 0, e.reason))
        ),
    )


def _member_name(o: _Json) -> str:
    """The name a member was written with (`buyer`), or OpenSysML's positional name for an unnamed
    one (`@3`)."""
    return cast(str, o.get("declaredName") or o.get("name") or o["sysx:positionalName"])


def _name(o: _Json) -> str:
    """Its qualified name, or OpenSysML's positional name for an unnamed element
    (`Shop::Shop::@3`)."""
    return cast(str, o.get("qualifiedName") or o["sysx:positionalName"])


def _performs(index: _Index) -> tuple[Perform, ...]:
    """The `perform`s the model's definitions write, outside any library package: each with the
    action definition that types it and, for each of its ports given a value
    (`in port x = Checkout::x;`), the port's name and the feature the value names, or None where
    the value is no reference to a feature. A port with no value is no binding."""

    def action_of(perform: _Json) -> str | None:
        refs = cast(list[object], perform.get("type") or [])
        types = (index.get(t) for t in refs)
        return next(
            (
                cast(str, t["qualifiedName"])
                for t in types
                if t is not None and t["@type"] == "ActionDefinition"
            ),
            None,
        )

    def binding(port: _Json) -> tuple[str, str | None]:
        value = index.get(port.get("value"))
        referent = index.get(value.get("referent")) if value is not None else None
        return (
            cast(str, port.get("declaredName") or port.get("name")),
            cast(str | None, referent.get("qualifiedName")) if referent is not None else None,
        )

    found: list[Perform] = []
    for o in index.objects:
        owner = index.owner_of(o)
        if (
            o["@type"] != "PerformActionUsage"
            or "sysx:sourceLine" not in o
            or owner is None
            or not owner["@type"].endswith("Definition")
            or index.in_library(o)
        ):
            continue
        ports = [
            feature
            for f in cast(list[object], o.get("ownedFeature") or [])
            if (feature := index.get(f)) is not None and feature["@type"] == "PortUsage"
        ]
        found.append(
            Perform(
                cast(str, owner["qualifiedName"]),
                _name(o),
                action_of(o),
                tuple(sorted(binding(p) for p in ports if "value" in p)),
            )
        )
    return tuple(sorted(found, key=lambda p: (p.performer, p.name)))


TOOL = "OpenSysML"
"""The tool a failure of the helper names (`ToolFailed.tool`)."""


async def _in_the_tool[T](call: Callable[[], T]) -> T:
    """`call` in a worker thread. An error of the client's that reaches here is no refusal of the
    model (those are problems, read where they arise) but the helper failing: its connection
    lost, a request it could not serve. It is `ToolFailed`, named by its class and words."""
    try:
        return await asyncio.to_thread(call)
    except opensysml.OpenSysMLError as error:
        raise ToolFailed(TOOL, f"{type(error).__name__}: {error}") from error


class OpenSysmlTool:
    """`SysmlTool` over one `opensysml` connection, which starts its own `sysml-grpc` child."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    @classmethod
    async def start(cls) -> OpenSysmlTool:
        connection = await asyncio.to_thread(
            opensysml.connect  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        )
        return cls(connection)

    async def check(self, documents: Sequence[SysmlDocument]) -> tuple[SysmlProblem, ...]:
        return await _in_the_tool(lambda: self._check(documents)[2])

    async def facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
        return await _in_the_tool(lambda: self._facts(documents))

    async def add_ids(
        self, documents: Sequence[SysmlDocument], *, project_id: str, new_id: Callable[[], str]
    ) -> tuple[SysmlDocument, ...]:
        return await _in_the_tool(lambda: self._add_ids(documents, project_id, new_id))

    async def edit(
        self, documents: Sequence[SysmlDocument], edits: Sequence[ModelEdit]
    ) -> tuple[SysmlDocument, ...]:
        return await _in_the_tool(lambda: self._edit(documents, edits))

    async def close(self) -> None:
        await asyncio.to_thread(self._close)

    def _parse(self, documents: Sequence[SysmlDocument]) -> Any:
        return self._connection.parse_sources([(d.path, d.text) for d in documents])

    def _check(
        self, documents: Sequence[SysmlDocument]
    ) -> tuple[Any, list[_Json], tuple[SysmlProblem, ...]]:
        """The parsed model, its API JSON (empty when it has problems) and its problems: its
        errors, or else its repeated names."""
        model = self._parse(documents)
        names = [d.path for d in documents]
        errors = _errors(model)
        if errors:
            return model, [], errors
        try:
            objects = _api_json(model)
        except opensysml.ConversionError as error:
            # A model OpenSysML parses and cannot convert is a fault of its text, never of the
            # tool: its problems are the repeated names when two documents declare one top-level
            # name (read alone, each document still names its declarations), else the tool's own
            # words (`_unconverted`), with the members each document has at its top.
            alone = [self._alone(d) for d in documents]
            repeats = _repeats([d for declarations, _ in alone for d in declarations], names)
            tops = frozenset(top for _, members in alone for top in members)
            return model, [], repeats or _unconverted(error, names, tops)
        return model, objects, _repeats(_declarations(_Index(objects, names)), names)

    def _alone(self, document: SysmlDocument) -> tuple[list[_Declaration], tuple[TopMember, ...]]:
        """The declarations of `document` read alone, and the members at its top; none when even
        alone it cannot be converted (the whole model's conversion error names it then)."""
        try:
            objects = _api_json(self._parse([document]))
        except opensysml.ConversionError:
            return [], ()
        index = _Index(objects, [document.path])
        return _declarations(index), _top_members(index, [document.path])

    def _valid(self, documents: Sequence[SysmlDocument]) -> tuple[Any, list[_Json]]:
        model, objects, problems = self._check(documents)
        if problems:
            raise SysmlInvalid(problems)
        return model, objects

    def _facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
        index = _Index(self._valid(documents)[1], [d.path for d in documents])
        read = _read(index)
        ports, binds = _port_facts(index)
        steps, successions = _steps(index)
        return ModelFacts(
            elements=tuple(
                ModelElement(
                    qualified_name=e.qualified_name,
                    kind=_KINDS.get(e.type, "other"),
                    document=e.document,
                    doc=e.doc,
                    element_id=e.element_id,
                    realizations=e.realizations,
                    unassigned=e.unassigned,
                    sources=e.sources,
                    planned=e.planned,
                )
                for e in read.elements
                if not e.library
            ),
            libraries=read.libraries,
            joinings=read.joinings,
            dependencies=read.dependencies,
            references=read.references,
            ports=ports,
            binds=binds,
            not_connected=read.not_connected,
            cases=read.cases,
            directed=_directed(index),
            satisfactions=read.satisfactions,
            performs=_performs(index),
            not_verifying=read.not_verifying,
            steps=steps,
            successions=successions,
            attributes=_attributes(index),
            not_use_cases=read.not_use_cases,
            imports=read.imports,
            crossing_answers=read.crossing_answers,
            separations=read.separations,
            specifications=read.specifications,
            property_marks=read.property_marks,
            not_specified=read.not_specified,
            top_members=_top_members(index, [d.path for d in documents]),
            no_requirements=read.no_requirements,
            way_ins=read.way_ins,
            not_ways_in=read.not_ways_in,
            exit_ties=read.exit_ties,
            exits_not_modelled=read.exits_not_modelled,
        )

    def _add_ids(
        self, documents: Sequence[SysmlDocument], project_id: str, new_id: Callable[[], str]
    ) -> tuple[SysmlDocument, ...]:
        texts = {d.path: d.text for d in documents}
        for path in texts:
            first = [SysmlDocument(path, texts[path])]
            others = [SysmlDocument(p, t) for p, t in texts.items() if p != path]
            model, objects = self._valid(first + others)
            edit = model.edit()
            for e in _read(_Index(objects, list(texts))).elements:
                if e.document != path or e.library:
                    continue
                if e.type == "Package" and e.project_id is None:
                    edit.add_metadata(
                        e.qualified_name,
                        "IdentityMetadata::ProjectRef",
                        values={"projectId": f'"{project_id}"'},
                        shorthand=True,
                    )
                elif e.identified and e.element_id is None:
                    edit.add_metadata(
                        e.qualified_name,
                        "IdentityMetadata::ElementId",
                        values={"id": f'"{new_id()}"'},
                        shorthand=True,
                    )
            if len(edit):
                (texts[path],) = [d.content for d in edit.apply().documents if d.name == path]
        return tuple(SysmlDocument(path, text) for path, text in texts.items())

    def _edit(
        self, documents: Sequence[SysmlDocument], edits: Sequence[ModelEdit]
    ) -> tuple[SysmlDocument, ...]:
        self._valid(documents)
        texts = {d.path: d.text for d in documents}
        by_document: dict[str, list[ModelEdit]] = {}
        for edit in edits:
            by_document.setdefault(edit.document, []).append(edit)
        for path, group in by_document.items():
            texts[path] = self._edited(texts, path, group)
        return tuple(SysmlDocument(path, text) for path, text in texts.items())

    def _edited(self, texts: dict[str, str], path: str, group: list[ModelEdit]) -> str:
        """The text of the document `path` once `group` is written into it, or `SysmlInvalid`
        naming the first edit of `group` the tool refuses."""
        try:
            return self._written(texts, path, group)
        except opensysml.EditError as whole:
            refused, error = group[-1], whole
        for count in range(1, len(group)):
            try:
                self._written(texts, path, group[:count])
            except opensysml.EditError as shorter:
                refused, error = group[count - 1], shorter
                break
        raise SysmlInvalid((SysmlProblem(path, 1, f"{refused!r}: {error}"),)) from error

    def _written(self, texts: dict[str, str], path: str, group: list[ModelEdit]) -> str:
        """`group` applied to the document `path`, which is parsed first (an empty text when it
        is a new one) because the editor finds an owner only in the first document."""
        others = [SysmlDocument(p, t) for p, t in texts.items() if p != path]
        editor = self._parse([SysmlDocument(path, texts.get(path, "")), *others]).edit()
        for edit in group:
            match edit:
                case AddPart():
                    editor.add_part(edit.owner, edit.name, type=edit.type)
                case AddPartDef():
                    editor.add_part_def(edit.owner, edit.name, doc=edit.doc)
                case AddPackage():
                    editor.add_package("", edit.name)
                case AddPort():
                    editor.add_port(
                        edit.owner, edit.name, type=("~" if edit.conjugated else "") + edit.type
                    )
                case AddBind():
                    editor.add_connection(edit.owner, "binding", edit.inner, edit.outer)
                case AddConnection():
                    editor.add_connection(
                        edit.owner, "connection", edit.source, edit.target, name=edit.name
                    )
                case AddPerform():
                    editor.add_perform_action(edit.owner, edit.name, type=edit.action)
                    for port, bound in edit.ports:
                        editor.add_parameter(
                            f"{edit.owner}::{edit.name}", "in", port, kind="port", value=bound
                        )
                case AddRequirement():
                    editor.add_member(edit.owner, "requirement", edit.name, type=edit.definition)
                case AddSatisfy():
                    editor.add_satisfy(edit.owner, edit.requirement, by=edit.by)
                case AddVerify():
                    editor.add_verify(edit.case, edit.requirement)
        (text,) = [d.content for d in editor.apply().documents if d.name == path]
        return text

    def _close(self) -> None:
        # The client stops and reaps its child when the last connection closes, and closes the
        # child's stdin, but leaves its stdout and stderr pipes to the garbage collector. Once the
        # child has exited, its two readers reach the end of those pipes: they are waited for, and
        # then the pipes are closed, through the client's own objects: the connection's private
        # `_PrivateService` (opensysml 0.12.1), its `Popen`, its stdout reader's `_ended` event
        # and its `_stderr_reader` thread.
        service = self._connection._private
        self._connection.close()
        if service is None or service.process.poll() is None:
            return  # another connection of this process still holds the child
        service._ended.wait()  # set by the stdout reader at the end of the pipe
        service._stderr_reader.join()
        service.process.stdout.close()
        service.process.stderr.close()

    async def render(self, documents: Sequence[SysmlDocument], view: str) -> view_data.RenderedView:
        def render() -> view_data.RenderedView:
            model, objects = self._valid(documents)
            try:
                rendered = model.render_view(view, ports="full", show=["typings"])
            except (
                opensysml.ViewNotFoundError,
                opensysml.InvalidRequestError,
                opensysml.MissingCapabilityError,
            ) as error:
                raise view_data.ViewNotRendered(view, str(error)) from error
            index = _Index(objects, [d.path for d in documents])
            names: dict[tuple[str, int, int], str] = {}
            for obj in objects:
                if not obj.get("declaredName") or "sysx:sourceLine" not in obj:
                    continue
                owner = obj
                while "sysx:sourceDocument" not in owner:
                    parent = index.owner_of(owner)
                    if parent is None:
                        break
                    owner = parent
                document = str(owner.get("sysx:sourceDocument", documents[0].path))
                name = obj.get("qualifiedName")
                if isinstance(name, str):
                    names[
                        document,
                        cast(int, obj["sysx:sourceLine"]),
                        cast(int, obj["sysx:sourceColumn"]),
                    ] = name

            by_name = {cast(str, o["qualifiedName"]): o for o in objects if "qualifiedName" in o}

            def qualified(node: Any) -> str | None:
                # A generated conjugate may share its base definition's source span but carry
                # its own qualified name in the drawing. Prefer that explicit model name.
                if "::" in node.name and node.name in by_name:
                    return cast(str, node.name)
                if node.origin is None:
                    return None
                return names.get((node.origin.file, node.origin.start_line, node.origin.start_col))

            def port_name(node: Any, port: Any) -> str | None:
                name = qualified(node)
                obj = by_name.get(name or "", {})
                owners = [obj]
                owners.extend(index.get(t) or {} for t in cast(list[object], obj.get("type", [])))
                for owner in owners:
                    candidate = f"{owner.get('qualifiedName', '')}::{port.name}"
                    if candidate in by_name:
                        return candidate
                return None

            return view_data.RenderedView(
                name=rendered.view,
                kind=rendered.kind,
                nodes=tuple(
                    view_data.ViewNode(
                        id=n.id,
                        name=n.name,
                        kind=n.kind,
                        type=n.type or None,
                        qualified_name=qualified(n),
                        owner=n.parent or None,
                        ports=tuple(view_data.ViewPort(p.name, port_name(n, p)) for p in n.ports),
                    )
                    for n in rendered.nodes
                ),
                edges=tuple(
                    view_data.ViewEdge(
                        e.from_id,
                        e.to_id,
                        e.kind,
                        e.label or None,
                        e.from_port or None,
                        e.to_port or None,
                    )
                    for e in rendered.edges
                ),
                columns=tuple(rendered.columns),
                rows=tuple(tuple(row.cells) for row in rendered.rows),
                notices=tuple(rendered.notices),
            )

        return await _in_the_tool(render)
