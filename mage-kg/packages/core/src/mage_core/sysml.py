"""The SysML port: check a model, read its facts and add MAGE's ids (spec sections 9.4 and 9.5).

A model is a set of `.sysml` documents, one model per repository in several files. The port names
no SysML library: an adapter (OpenSysML, in `mage_infra`) is the judge of validity. No IO.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from mage_core.errors import DomainError


@dataclass(frozen=True)
class SysmlDocument:
    path: str  # relative to the model's root, POSIX, e.g. "Bookshop/Payments.sysml"
    text: str


@dataclass(frozen=True)
class SysmlProblem:
    path: str
    line: int
    message: str
    first_path: str | None = None
    """For a name repeated across files, the file of its first declaration, a second place the
    problem lies in; None for every other problem and for a repeat within one file."""


UNCONVERTED = "OpenSysML parses the model and cannot convert it"
"""The start of the problem of a model OpenSysML reads with no error and cannot convert (its
`api-json`, from which MAGE reads every fact), before the tool's own words: a fault of the
model's text, which its writer repairs, never a failure of the tool."""
UNNAMED_AT_THE_TOP = (
    "OpenSysML cannot tell two members with no name at the tops of two files apart: put each "
    "inside its file's package."
)
"""The sentence after the tool's words when the element it cannot convert is a member with no
name at a document's top (an import, a `doc`, a `comment` or a metadata usage)."""


def repeated_name(
    qualified_name: str, *, path: str, line: int, first_path: str, first_line: int
) -> SysmlProblem:
    """The problem of a declaration whose name an earlier one in its namespace already declares:
    MAGE's edits name an element by its qualified name, so they could not tell the two apart."""
    same_file = first_path == path
    first = f"line {first_line}" if same_file else f"{first_path}:{first_line}"
    return SysmlProblem(
        path,
        line,
        f"{qualified_name} is declared more than once in its namespace (first at {first}): "
        "give them different names, or declare it once.",
        first_path=None if same_file else first_path,
    )


ElementKind = Literal[
    "package",
    "part def",
    "part",
    "port def",
    "port",
    "item def",
    "attribute def",
    "enum def",
    "interface def",
    "interface",
    "connection",
    "dependency",
    "action def",
    "requirement def",
    "requirement",
    "verification def",
    "use case def",
    "concern def",
    "viewpoint def",
    "view def",
    "view",
    "attribute",
    "item",
    "action",
    "accept",
    "send",
    "perform",
    "succession",
    "transition",
    "decision",
    "state def",
    "state",
    "flow",
    "reference",
    "other",
]


@dataclass(frozen=True)
class Source:
    """A `@Mage::Source`: the file a stated requirement is quoted from, and the words quoted."""

    path: str
    quote: str


@dataclass(frozen=True)
class Planned:
    """A `@Mage::Planned`: the code or test file an unimplemented element plans to realize, and
    why."""

    target: str
    reason: str


@dataclass(frozen=True)
class DirectedFeature:
    """A directed feature (`in`, `out` or `inout`) a definition owns: of a port definition, an
    action definition, or any other."""

    owner: str  # the definition: a port def `Billing::InvoicePort`, an action def
    name: str
    direction: Literal["in", "out", "inout"]
    kind: Literal["item", "attribute", "port", "other"]
    type: str | None  # its type's qualified name, a library's too (`ScalarValues::Real`); None:
    # untyped
    conjugated: bool = False  # a port typed `~P`


@dataclass(frozen=True)
class ModelElement:
    qualified_name: str
    kind: ElementKind
    document: str
    doc: str | None
    element_id: str | None
    realizations: tuple[str, ...]
    unassigned: tuple[str, ...]  # glob patterns
    sources: tuple[Source, ...] = ()  # its `@Mage::Source` metadata, in source order
    planned: tuple[Planned, ...] = ()  # its `@Mage::Planned` metadata, in source order


@dataclass(frozen=True)
class Joining:
    """A connection or an interface usage."""

    qualified_name: str
    kind: Literal["connection", "interface"]
    document: str
    owner: str  # the qualified name of the definition it is written in
    ends: tuple[str | None, str | None]
    # for each end: the qualified name of the definition that types the part usage the end goes
    # through, when the end's first feature is a part usage of the definition the joining is
    # written in (`payments.invoices`, `payments.api.port` -> "Payments::Payments"); None
    # otherwise (the definition's own port)
    not_in_graph: str | None
    # the reason of a `Mage::NotInGraph` inside it, as written; None when none
    ports: tuple[str | None, str | None] = (None, None)
    # the port usage each end reaches (the last feature of its chain), by qualified name; None
    # where an end reaches no port usage of the model


@dataclass(frozen=True)
class PortTyping:
    """A port usage of the model and the model's own port definition that types it."""

    port: str  # the port usage
    definition: str  # the port definition that types it
    conjugated: bool  # typed `~P`


@dataclass(frozen=True)
class Bind:
    """A `bind`, with the port usage each side names."""

    owner: str  # the definition it is written in
    document: str
    ports: tuple[str | None, str | None]
    # each side's port usage, as written in order; None where a side is no port usage of the model


@dataclass(frozen=True)
class DependencyTie:
    """One client and one supplier of a `dependency`: one tie for each pair of them."""

    qualified_name: str
    client: str  # qualified names of the declarations it names
    supplier: str


@dataclass(frozen=True)
class Import:
    """An `import`, with what it imports, resolved."""

    owner: str  # the namespace it is written in
    document: str
    imported: str  # what it imports: `ScalarValues`, `Billing::Invoice`
    wildcard: bool  # `::*` or `::**`
    visibility: Literal["public", "private", "protected"]
    library: bool  # what it imports is a library's


@dataclass(frozen=True)
class NotConnected:
    """A `@Mage::NotConnected` statement; an attribute it leaves out is empty."""

    owner: str  # the definition it is written in
    one: str
    other: str
    reason: str


@dataclass(frozen=True)
class Case:
    """A `verification def` or a `use case def`, with what its own members name, each by the
    qualified name of a definition."""

    qualified_name: str
    kind: Literal["verification", "use case"]
    document: str
    subject: str | None  # the qualified name of the definition that types its subject
    actors: tuple[str, ...]  # the definitions that type its actors, sorted
    verifies: tuple[str, ...]  # the requirement definitions its objective verifies, sorted
    steps: tuple[str, ...]  # the action definitions that type its action usages, sorted
    objective: str | None = None
    # None: no objective; "": an objective with no `doc`; else its doc, stripped
    untyped: tuple[str, ...] = ()
    # the names of its own `actor`s and action usages that have no type, sorted
    not_in_graph: str | None = None
    # the reason of a `Mage::NotInGraph` it owns, as written ("" for none given); None when none


@dataclass(frozen=True)
class Satisfaction:
    """A `satisfy`, as the two definitions it relates."""

    requirement: str  # the requirement definition (of the usage satisfied, or itself)
    by: str  # the definition that types the satisfying part usage, or the part definition
    owner: str  # the declaration the `satisfy` is written in
    by_definition: bool = False
    # what satisfies it is a part definition (`by` names one, or the `satisfy` is written in one
    # with no `by`)


@dataclass(frozen=True)
class Perform:
    """A `perform` a definition writes, with the ports it binds."""

    performer: str  # the definition it is written in
    name: str  # its qualified name
    action: str | None  # the action definition that types it
    bindings: tuple[tuple[str, str | None], ...]
    # for each port it redefines with a value: the port's name and the feature the value names,
    # sorted


@dataclass(frozen=True)
class NotVerifying:
    """A `@Mage::NotVerifying` statement: a test file no case realizes, and why; an attribute it
    leaves out is empty."""

    owner: str  # the element it is written in
    path: str
    reason: str


@dataclass(frozen=True)
class NoRequirements:
    """A `@Mage::NoRequirements` statement: a document no requirement cites, and why; an attribute
    it leaves out is empty."""

    owner: str  # the element it is written in
    path: str
    reason: str


@dataclass(frozen=True)
class SentField:
    """One field assigned in a `send new T(field = value)` step."""

    name: str
    literal: str | None = None
    # `"true"` or `"false"` for a Boolean literal, the enumeration member's qualified name for an
    # enumeration literal, or `None` for any other expression


@dataclass(frozen=True)
class Step:
    """A step an action definition owns directly."""

    action: str  # the action definition
    name: str  # OpenSysML's positional name (`@4`) for an unnamed one
    kind: Literal["accept", "send", "decide", "merge", "fork", "join", "action", "other"]
    via: str | None  # the feature an accept's or a send's `via` names (the action's port parameter)
    payload: str | None  # an accept's payload type
    payload_name: str | None = None  # an accept's payload's name
    sends: str | None = None
    # a send's expression as a feature chain (`takeOutcome.ok`, `ok`), or `new <Type qualified>`
    sent_fields: tuple[SentField, ...] = ()
    # for a `send new T(...)`, each field assigned, sorted by name, with its Boolean or
    # enumeration literal when it is one (`None` otherwise)


@dataclass(frozen=True)
class SuccessionGuard:
    """The guard of a succession, as written and as far as it reads a value."""

    reads: tuple[str, str] | None
    # `(step, feature)` when the guard is a feature of an accepted payload (`takeOutcome.ok`) or a
    # local attribute (`("", "ok")`); None otherwise
    negated: bool
    text: str  # the guard as written


@dataclass(frozen=True)
class Succession:
    """A succession of an action definition: `first a then b;` and `first d if g then b;`."""

    action: str  # the action definition
    source: str  # by step name; `start` and `done` as such
    target: str
    guarded: bool
    guard: SuccessionGuard | None = None  # the guard of a guarded succession, where it is read


@dataclass(frozen=True)
class NotAUseCase:
    """A `@Mage::NotAUseCase` statement: a way in (an action definition) no use case has as a
    step, and why; an attribute it leaves out is empty."""

    owner: str  # the element it is written in
    way: str
    reason: str


@dataclass(frozen=True)
class CrossingAnswer:
    """A `@Mage::Crossing` statement: how a part answers one crossing of its boundary; an
    attribute it leaves out is empty."""

    owner: str  # the definition it is written in
    other: str  # the other side exactly as the evidence names it, or "code in no part"
    direction: str  # "out": the part uses the other; "in": the other uses the part
    port: str  # the port usage of the part's own definition that carries it (`through`)
    definition: str  # the port definition that types that port
    reason: str  # why nothing passes, or what a port waits for


@dataclass(frozen=True)
class Separation:
    """A `@Mage::Separate` statement: why two pieces are separate pieces; an attribute it leaves
    out is empty."""

    owner: str  # the definition it is written in
    one: str
    other: str
    reason: str


@dataclass(frozen=True)
class WayInTie:
    """A `@Mage::WayIn` statement: the action definition it is written in is the way into the
    code at `symbol` of `path`; an attribute it leaves out is empty."""

    owner: str  # the action definition
    path: str
    symbol: str


@dataclass(frozen=True)
class NotAWayIn:
    """A `@Mage::NotAWayIn` statement: why a function the graph shows as a way into the part's
    code is none the behavior models; an attribute it leaves out is empty."""

    owner: str  # the part definition
    path: str
    symbol: str
    reason: str


@dataclass(frozen=True)
class ExitTie:
    """A `@Mage::Exit` statement: the step of the action definition that answers the exit at
    `line` of one of its ways in (`symbol`); None when no line is given."""

    owner: str  # the action definition
    line: int | None
    step: str
    symbol: str = ""  # the way in whose exit it is; empty: the action's one way in


@dataclass(frozen=True)
class ExitLeftOut:
    """A `@Mage::ExitNotModelled` statement: an exit of the action's way in it does not model,
    and why."""

    owner: str  # the action definition
    line: int | None
    reason: str
    symbol: str = ""  # the way in whose exit it is; empty: the action's one way in


@dataclass(frozen=True)
class ActionAttribute:
    """An attribute an action definition owns."""

    action: str  # the action definition
    name: str
    type: str | None  # its type's qualified name, a library's too; None: untyped


@dataclass(frozen=True)
class SpecificationMark:
    """A `@Mage::Specification` statement: the TLA+ module that specifies a part, the file it is
    in and the one configuration it was last judged under."""

    about: tuple[str, ...]  # the qualified names it names after `about`
    document: str  # the model file it is written in
    path: str
    module: str


@dataclass(frozen=True)
class PropertyMark:
    """A `@Mage::Property` statement: a property of a specification that no document states,
    kept in the model as a requirement; an attribute it leaves out is empty."""

    owner: str  # the element it is written in
    about: tuple[str, ...]
    module: str
    operator: str
    unstated: str


@dataclass(frozen=True)
class NotSpecified:
    """A `@Mage::NotSpecified` statement: a boundary call a specification leaves out, and why; an
    attribute it leaves out is empty."""

    about: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class TopMember:
    """An element with no name at the top of a document, outside every package: an import, a
    `doc`, a `comment` or a metadata usage. OpenSysML names it by its place among the top's
    members, so two documents with one at the same place cannot be converted."""

    document: str
    line: int
    kind: Literal["import", "doc", "comment", "metadata"]


@dataclass(frozen=True)
class ModelFacts:
    elements: tuple[ModelElement, ...]
    libraries: frozenset[str]  # root packages referenced that no document declares
    joinings: tuple[Joining, ...] = ()
    dependencies: tuple[DependencyTie, ...] = ()
    imports: tuple[Import, ...] = ()
    references: tuple[tuple[str, str], ...] = ()
    # (referring declaration, referred declaration), by qualified name, for a specialization, a
    # usage's type and a conjugated port type (the referred one is the port definition itself);
    # only where the referred declaration is one of the model's own, and the two differ
    ports: tuple[PortTyping, ...] = ()
    binds: tuple[Bind, ...] = ()
    not_connected: tuple[NotConnected, ...] = ()
    cases: tuple[Case, ...] = ()
    directed: tuple[DirectedFeature, ...] = ()
    satisfactions: tuple[Satisfaction, ...] = ()
    performs: tuple[Perform, ...] = ()
    not_verifying: tuple[NotVerifying, ...] = ()
    steps: tuple[Step, ...] = ()
    successions: tuple[Succession, ...] = ()
    attributes: tuple[ActionAttribute, ...] = ()
    not_use_cases: tuple[NotAUseCase, ...] = ()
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


@dataclass(eq=False)
class SysmlInvalid(DomainError):
    """The model has errors, so its facts cannot be read."""

    problems: tuple[SysmlProblem, ...]


@dataclass(frozen=True)
class ViewPort:
    name: str
    qualified_name: str | None


@dataclass(frozen=True)
class ViewNode:
    id: str
    name: str
    kind: str
    type: str | None
    qualified_name: str | None
    owner: str | None
    ports: tuple[ViewPort, ...]


@dataclass(frozen=True)
class ViewEdge:
    source: str
    target: str
    kind: str
    label: str | None
    source_port: str | None
    target_port: str | None


@dataclass(frozen=True)
class RenderedView:
    name: str
    kind: str
    nodes: tuple[ViewNode, ...]
    edges: tuple[ViewEdge, ...]
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    notices: tuple[str, ...]


@dataclass(eq=False)
class ViewNotRendered(DomainError):
    view: str
    reason: str


# The edits code can ask the tool for. Each names the `document` its owner is in; every name is
# a qualified name, and features are SysML feature chains.


@dataclass(frozen=True)
class AddPart:
    """A part usage `name : type` in the definition `owner`."""

    document: str
    owner: str
    name: str
    type: str


@dataclass(frozen=True)
class AddPartDef:
    """A part definition `name`, with its `doc`, in the package `owner`."""

    document: str
    owner: str
    name: str
    doc: str


@dataclass(frozen=True)
class AddPackage:
    """A package `name` at the top of `document`."""

    document: str
    name: str


@dataclass(frozen=True)
class AddPort:
    """A port usage `name : type` (`~type` when conjugated) in the definition `owner`."""

    document: str
    owner: str
    name: str
    type: str
    conjugated: bool


@dataclass(frozen=True)
class AddBind:
    """A `bind inner = outer;` in the definition `owner`."""

    document: str
    owner: str
    inner: str
    outer: str


@dataclass(frozen=True)
class AddConnection:
    """A connection `name` from `source` to `target` in the definition `owner`."""

    document: str
    owner: str
    name: str
    source: str
    target: str


@dataclass(frozen=True)
class AddPerform:
    """A `perform name : action` in the definition `owner`, each of `ports` (the action's port,
    the feature it binds to) redefined with a value."""

    document: str
    owner: str
    name: str
    action: str
    ports: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class AddRequirement:
    """A requirement usage `name : definition` in `owner`."""

    document: str
    owner: str
    name: str
    definition: str


@dataclass(frozen=True)
class AddSatisfy:
    """A `satisfy requirement by by;` in `owner`."""

    document: str
    owner: str
    requirement: str
    by: str


@dataclass(frozen=True)
class AddVerify:
    """A `verify requirement;` in the objective of the verification case `case`."""

    document: str
    case: str
    requirement: str


type ModelEdit = (
    AddPart
    | AddPartDef
    | AddPackage
    | AddPort
    | AddBind
    | AddConnection
    | AddPerform
    | AddRequirement
    | AddSatisfy
    | AddVerify
)


class SysmlTool(Protocol):
    async def check(self, documents: Sequence[SysmlDocument]) -> tuple[SysmlProblem, ...]:
        """The model's errors, each with its document and line; `()` for a valid model.

        A name declared more than once in one namespace outside a library package is an error
        (`repeated_name`, at each declaration after the first), whatever the declarations' kinds
        and an alias's name among them: `add_ids` names an element by its qualified name, so it
        could not tell them apart."""
        ...

    async def facts(self, documents: Sequence[SysmlDocument]) -> ModelFacts:
        """The model's named elements and the libraries it uses. Raises `SysmlInvalid` for a
        model with errors.

        An element of a `library package` (MAGE's own `Mage` among them) is no element of the
        model. `doc` is the element's first documentation, stripped; `realizations` and
        `unassigned` are the `path` values of its `@Mage::Realization` and `@Mage::Unassigned`
        metadata, in source order; `element_id` is its `@IdentityMetadata::ElementId`.

        What the model ties: each connection and interface usage written with two ends, by
        `connect a to b` or as `end` features in its body (a `bind` is none), each client and
        supplier of a `dependency`, each reference between two of the model's own declarations,
        and each `@Mage::NotConnected`, all sorted. An unnamed joining or dependency is named by
        its position (`Bookshop::Bookshop::@5`) where the tool can read one.

        What the model states of requirements and cases (steps 5 and 6): an element's `sources`
        are the `path` and `quote` of its `@Mage::Source` metadata, in source order; its
        `planned` are the `target` and `reason` of its `@Mage::Planned` metadata, in source
        order; `cases`
        are the `verification def`s and `use case def`s, each with the types of its own
        `subject`, `actor`s and action usages, and the requirement definitions its own
        `objective` verifies (`verify r;` gives the type of the requirement usage `r`, and
        `verify requirement v : R;` gives `R`); `satisfactions` are the `satisfy` statements,
        each with the definition of the requirement it names (the same way), the part
        definition that satisfies it (the type of the part usage its `by` names, or, with no
        `by`, the part definition or the type of the part usage it is written in) and the
        declaration it is written in; `not_verifying`, `not_use_cases` and `no_requirements` are
        the `@Mage::NotVerifying`, `@Mage::NotAUseCase` and `@Mage::NoRequirements` statements,
        with the element each is
        written in; `crossing_answers` and `separations` are the `@Mage::Crossing` and
        `@Mage::Separate` statements, with the definition or usage each is written in (the
        port a crossing goes through is its attribute `through`, read as `port`). A value a
        metadata usage leaves out is empty. All are sorted.

        What the model states of structure and behavior: `ports` are the port usages typed by one of
        the model's own port definitions (`PortTyping`, conjugated when typed `~P`; a typing to a
        library's port definition gives none, and a port a `perform` redefines has no typing of its
        own); `binds` are the `bind`s written in a named element, each with the port usage each side
        reaches, `None` for a side that reaches no port usage of the model (a joining's `ports` are
        the same reach of its ends); `directed` are the `in`, `out` and `inout` features a
        definition owns, with the type each names, a library's too (a case's subject and actors are
        none, a feature with no name is skipped, and a bare `in x : T` of an action definition has
        kind `other`, so an action's port parameters are the features of kind `port`); `imports` are
        the `import`s written in a named namespace outside a library package (`imported` is the name
        as the tool resolves it, which can differ from the name as written for an alias or a
        re-export); `performs` are the `perform`s a definition writes, each with its action
        definition (a library's too) and, for each port it gives a value, the port's name and the
        qualified name of the feature the value names (`None` for a value that names no feature);
        `steps` and `successions` are what an action definition owns itself (not a case definition:
        a case's steps are in `Case.steps` only), sorted by name and never in source order: a step
        is named by its own name or its positional one, an accept has its `via` (the action's port
        parameter), its payload type and its payload's name, a send its `via` (only when written
        `via`), `sends` (`new <Type>` or the expression as written) and `sent_fields` (for
        `new <Type>(...)`, each assigned field with its Boolean or enumeration literal, `None`
        otherwise), and a guarded succession its
        `guard` (as written, `negated`, and what it `reads`: `(step, feature)` of an accepted
        payload or `("", name)` of the action's own attribute, `None` for any other guard);
        `attributes` are the attributes with no direction an action definition owns (a directed one
        is a parameter, in `directed`); a flow's payload feature has kind `other`; a case's
        `objective` is its objective's first doc, stripped (`""` for an objective with no doc,
        `None` for no objective), its `untyped` the names of its own actors and action usages with
        no type, and a satisfaction's `by_definition` tells a `satisfy` by a part definition from
        one by a part usage.

        `specifications`, `property_marks` and `not_specified` are the `@Mage::Specification`,
        `@Mage::Property` and `@Mage::NotSpecified` statements; each is `about` the qualified
        names it names after `about` (`@Mage::Property about A, B { … }`), in the order written,
        or, written inside an element with no `about`, that element. A name nothing declares is
        a problem of the model.

        **What each tool reads.** The real tool reads every field above. The fake reads these
        only: `elements`, `libraries`, `joinings`, `dependencies`, `references`, `ports`,
        `binds`, `not_connected`, `cases`, `directed`, `attributes`, `satisfactions`,
        `not_verifying`, `not_use_cases`, `no_requirements`, `imports`, `crossing_answers`,
        `separations`,
        `performs` and the three specification marks. `steps` and `successions` (guards, sends,
        sent fields and payload names among them) are the real tool's alone: the fake gives `()`, so
        a rule that reads them is tested with hand-built facts in a unit test and with the real
        tool in an integration test, never through the fake. An import of a member of a standard
        library (`import ScalarValues::Real;`) has `library` true in both.

        Limits, each a missing fact rather than a wrong one: an end through a part usage the
        joining's definition inherits from a general definition is `None`; a joining of more
        than two ends, and a joining or a `NotConnected` in an unnamed usage, give no fact. A
        case names only its own members: one that specializes another has the subject `None`
        when it declares none, and an inherited actor, step or objective, a member nested
        deeper, or one with no type, gives none. A `satisfy` gives no fact when it is negated
        (`not satisfy`), when what satisfies it is no part usage or part definition (a port,
        a chain of features, a view definition), or when its requirement usage has no
        definition; a statement in an unnamed usage gives none.
        """
        ...

    async def add_ids(
        self, documents: Sequence[SysmlDocument], *, project_id: str, new_id: Callable[[], str]
    ) -> tuple[SysmlDocument, ...]:
        """The documents, in the same order, with one `@IdentityMetadata::ProjectRef` per package
        and one `@IdentityMetadata::ElementId` (`new_id()`) per definition and per part, port,
        interface and connection usage that has a name and no id yet. Attributes, items and the
        elements of a library package get none. A second call changes nothing and calls no
        `new_id`. Raises `SysmlInvalid` for a model with errors."""
        ...

    async def edit(
        self, documents: Sequence[SysmlDocument], edits: Sequence[ModelEdit]
    ) -> tuple[SysmlDocument, ...]:
        """The documents, in the same order, with `edits` written into them: the edited ones
        changed, and a document the edits name that is not among them (an `AddPackage` of a new
        path) after the rest, in the order the edits first name them. The edits are applied in
        order, so an edit's owner may be one an earlier edit added; `()` returns the documents
        unchanged.

        Each form is written as the tool's editor writes it: a member is the owner's last, one
        line, four spaces deeper than the owner's header (an owner with no body gets one, and the
        member of a one-line owner goes on a line of its own); a part definition is
        `part def <name> {`, its `doc /* <doc>*/` (no space before the end of the comment) and
        `}`; a package is `package <name>;` after whatever text the document has, which a later
        member turns into a body; a bind is `binding bind <inner> = <outer>;` and a connection
        `connection <name> connect <source> to <target>;`; a `perform` is `perform action <name> :
        <action> {` with one `in port <port> = <bound>;` line for each port it binds (or one line,
        `perform action <name> : <action>;`, with none); a requirement `requirement <name> :
        <definition>;`; a `satisfy` `satisfy <requirement> by <by>;` (`by` names a part usage, by
        its qualified name); a `verify` a last member of the case's objective, which is made as
        the case's last member when the case has none.

        What neither tool checks, so the caller does (the real tool does not refuse them): a
        perform's port that is no port of its action, and a bind, a `satisfy` or a `verify`
        written twice (a named member written twice is refused). A name resolves from the owner's
        scope: inside `package X` a part definition `X::X` shadows the package, so a type or an
        action there is written by its bare name when it is declared in the same package, and
        `X::Other` is refused. The fake judges an edit with its own reader, which is leaner than
        the tool's (it accepted a port typed by a part definition), so a test of a refused edit
        runs on the real tool.

        Raises `SysmlInvalid` for a model with errors (its problems, as `check` gives them), and,
        with one problem at the edit's document that names the edit, when an edit is refused: an
        owner that is none of the document's, a name its owner already declares, or a result that
        is not valid (a type no document declares). Nothing is returned then."""
        ...

    async def close(self) -> None:
        """Release what the tool holds; nothing of it is left running or open."""
        ...

    async def render(self, documents: Sequence[SysmlDocument], view: str) -> RenderedView:
        """The named view usage as data, with no drawing or layout.

        Raises `SysmlInvalid` for a model with errors and `ViewNotRendered` for a missing
        view, a name that is not a view, or an unsupported rendering. An expose that selects
        nothing gives no nodes and a notice.
        """
        ...
