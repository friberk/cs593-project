"""The API's models: the contract the web client is generated from (component names included).

Each `*Out` model has a mapper from its domain type (`run_out`, `repository_out`, ...), so routes
stay thin. Times are ISO 8601 in UTC, written with `Z`.
"""

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal, cast

from mage_core.browse import DirectoryListing
from mage_core.events import RunEvent
from mage_core.index.excerpt import Excerpt
from mage_core.index.graph import CodeMap, GraphNode, NodeDetails
from mage_core.index.indexers import IndexState
from mage_core.runs import Run, RunError, RunStep
from mage_core.usecases import ModelView, ModelViewRendered, RepositoryView
from mage_core.viewstate import encode_code_map_view
from mage_infra.mcp.conformance_service import validate_relative_posix_path
from mage_modeling.specs.trace import Trace
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StrictInt,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

# Inline unions in the schema; `test_schemas` keeps them equal to the domain's enums and
# literals.
RunStatusOut = Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
StepStatusOut = Literal[
    "pending", "running", "succeeded", "failed", "cancelled", "interrupted", "skipped"
]
DeriveTarget = Literal[
    "system",
    "structure",
    "behavior",
    "verification",
    "requirements",
    "specification",
    "verdicts",
    "views",
]
DeriveScopeOut = Literal["full", "drifted"]


class StartDerive(BaseModel):
    """Optional parameters when starting a derivation (`POST /api/repositories/{id}/derive`)."""

    until: DeriveTarget = "views"
    include_views: bool = True
    no_resume: bool = False
    no_cache: bool = False
    scope: DeriveScopeOut = "full"
    parts: list[str] = Field(default_factory=list)


class CheckConformanceIn(BaseModel):
    """Optional path filters for `POST /api/repositories/{id}/conformance`."""

    paths: list[str] | None = None

    @field_validator("paths")
    @classmethod
    def _validate_paths(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return [validate_relative_posix_path(item) for item in value]


class Problem(BaseModel):
    """An error answer (RFC 9457), as `application/problem+json`. `type` is
    `urn:magetk:problem:<slug>`. The extensions are present only where the problem has them."""

    type: str
    title: str
    status: int
    detail: str
    instance: str | SkipJsonSchema[None] = None
    repository_id: str | SkipJsonSchema[None] = None
    """`repository-already-added`: the repository already added at the path."""
    run_id: str | SkipJsonSchema[None] = None
    """`run-already-active`: the run that is active."""
    current: str | SkipJsonSchema[None] = None
    """`index-superseded`: the version label that is current."""
    errors: list[dict[str, str]] | SkipJsonSchema[None] = None
    """`validation-error`: each invalid part of the request (`loc`, `msg`, `type`)."""


class RunErrorOut(BaseModel):
    type: str
    detail: str


class RunStepOut(BaseModel):
    name: str
    status: StepStatusOut
    done: int | None
    total: int | None
    started_at: datetime | None
    finished_at: datetime | None
    error: RunErrorOut | None


class RunOut(BaseModel):
    id: str
    repository_id: str
    kind: Literal["derive"]
    trigger: Literal["added", "manual"]
    """What started the run."""
    status: RunStatusOut
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: RunErrorOut | None
    steps: list[RunStepOut]
    until: DeriveTarget = "views"
    include_views: bool = True


class IndexErrorOut(BaseModel):
    """Why an index attempt failed. `detail` is one plain sentence."""

    type: Literal["worker-failed", "timed-out", "folder-missing", "internal-error"]
    detail: str


class IndexCountsOut(BaseModel):
    """What one index found, as graphify counted it."""

    files: int
    """Every file the walk kept."""
    code_files: int
    nodes: int
    relations: int
    relations_dropped: int
    """Relations whose two ends are not both nodes of the graph."""
    rationale_stripped: int
    failed_sources: int
    skipped_sources: int


class IndexDiagnosticsOut(BaseModel):
    """What graphify's walk left out or could not read, by path."""

    unclassified: list[str]
    sensitive: list[str]
    ignored: list[str]
    pruned_dirs: list[str]
    walk_errors: list[str]


class IndexOut(BaseModel):
    """A repository's index: whether an attempt runs (`indexing`), the last good index (also
    while indexing or after a failure; its fields are `null` before the first) and the latest
    attempt's failure (`failed`)."""

    status: Literal["indexing", "ready", "failed"]
    version_label: str | None
    """The version the code map is served for."""
    indexed_at: datetime | None
    counts: IndexCountsOut | None
    diagnostics: IndexDiagnosticsOut | None
    error: IndexErrorOut | None
    """Why the latest attempt failed; `null` unless `failed`."""


class RepositoryOut(BaseModel):
    id: str
    name: str
    path: str
    added_at: datetime
    updates: Literal["live", "limited"]
    """`limited` once the folder's watcher failed: changes are then seen only on a Rescan."""
    last_run: RunOut | None
    index: IndexOut | None
    """`null` while the repository has no index and none is being made."""


class AddRepositoryIn(BaseModel):
    path: str
    """The folder to read in place: absolute; a git repository, a folder inside one, or a
    folder without git."""


class CodeMapViewDocument(BaseModel):
    """A repository's saved code map view. The engine checks the integer `version`, that the
    document can be stored as compact UTF-8 JSON, and its size; every other key is the web
    client's own (ADR 0025).

    It is stored with `version` first, then the client's keys in the order sent. Parsing
    normalises it: NaN, Infinity and 1e400 become `null`, and of a repeated key the last value
    wins.
    """

    model_config = ConfigDict(extra="allow")

    version: Annotated[StrictInt, Field(ge=1)]
    """The client's format of the rest; a client ignores a version it does not know."""

    @model_validator(mode="after")
    def _can_be_stored(self) -> CodeMapViewDocument:
        """Refuses a document that cannot be stored (a lone surrogate, nesting too deep to write)
        as a validation error, before it reaches the use case."""
        try:
            encode_code_map_view(self.model_dump(mode="json"))
        except ValueError, RecursionError:
            raise ValueError("The view cannot be stored as UTF-8 JSON") from None
        return self


class DirectoryEntryOut(BaseModel):
    name: str
    path: str
    is_git_repository: bool


class PlaceOut(BaseModel):
    name: str
    path: str


class DirectoryListingOut(BaseModel):
    path: str
    parent: str | None
    """`None` only at the filesystem root."""
    is_git_repository: bool
    places: list[PlaceOut]
    entries: list[DirectoryEntryOut]


# The code map, by repository and version label. Inline unions: `test_schemas` keeps them equal
# to the domain's.
NodeKindOut = Literal["file", "class", "function", "symbol", "external"]


class GraphNodeOut(BaseModel):
    """A node of graphify's graph: its id and label are graphify's."""

    id: str
    label: str
    kind: NodeKindOut
    language: str | None
    file: str | None
    """Relative to the repository; `null` for an external."""
    line: int | None
    """The line it starts on (1-based); graphify stores no end line."""


class FileImportOut(BaseModel):
    """The import relations from one file's nodes to another file's, folded onto the files."""

    source: str
    target: str
    count: int


class CodeMapOut(BaseModel):
    """One version of a repository's code map: folders, files and the symbols in them."""

    version_label: str
    folders: list[str]
    """Every folder that holds a file of the graph, directly or below, sorted."""
    nodes: list[GraphNodeOut]
    """The files and the symbols inside them (every node but the externals), by id."""
    imports: list[FileImportOut]
    counts: dict[NodeKindOut, int]
    """Every node of the graph by kind, externals included; every kind has a count."""
    cycles: list[list[str]]
    """The files that import each other round."""
    levels: dict[str, int]
    """Each file's level over the file imports."""


class NodeRelationOut(BaseModel):
    """A relation seen from one end: `node` is the other end, `relation` graphify's name."""

    relation: str
    node: GraphNodeOut


class CodeNodeOut(BaseModel):
    """A node with what the inspector shows of it."""

    node: GraphNodeOut
    contains: list[GraphNodeOut]
    relations_out: list[NodeRelationOut]
    """Every other relation from it, by relation then id."""
    relations_in: list[NodeRelationOut]
    """Every relation to it, `contains` included."""


class ExcerptOut(BaseModel):
    """At most the lines asked for of a node's file, from the node's line."""

    file: str
    start_line: int
    text: str


class ModelFileOut(BaseModel):
    """One `.sysml` file of a published model."""

    path: str
    """Relative to the model's root, POSIX."""
    text: str


class ModelOut(BaseModel):
    """A repository's latest published model."""

    version_id: str
    run_id: str
    """The derivation run that published it."""
    pass_name: str
    """The pass of that run that published it (`system` or `structure`)."""
    code_version: str
    """The index version label the model was derived from."""
    derived_at: datetime
    stale: bool
    """The repository's index is no longer the one the model was derived from."""
    unassigned: list[str]
    """The glob patterns of the code the model leaves in no main part."""
    files: list[ModelFileOut]


class ModelViewItemOut(BaseModel):
    """One view of the published model."""

    qualified_name: str
    """What `getModelView` takes as `name`."""
    name: str
    """The last segment of the qualified name."""


class ViewPortOut(BaseModel):
    """A port drawn on a node of an interconnection view."""

    name: str
    qualified_name: str | None


class ViewNodeOut(BaseModel):
    """An element a view draws."""

    id: str
    """Unique in the view; an edge names its ends by it."""
    name: str
    kind: str
    type: str | None
    qualified_name: str | None
    """The model element the node draws, or none for a node that draws none."""
    owner: str | None
    """The id of the node that holds this one."""
    ports: list[ViewPortOut]
    realizations: list[str]
    """The glob patterns of the code that realizes the element it draws, from the model's
    `@Mage::Realization` metadata; empty for an element with none."""


class ViewEdgeOut(BaseModel):
    """A link a view draws, between two of its nodes."""

    source: str
    target: str
    kind: str
    label: str | None
    source_port: str | None
    target_port: str | None


class TraceNodeOut(BaseModel):
    """A node of the specifications' trace."""

    id: str
    """Unique in the trace, `<kind>:<name>`; an edge names its ends by it."""
    kind: Literal["requirement", "model", "spec", "code", "relation"]
    """A requirement of the model, another element of the model, an element of a specification
    (module, variable, constant, action or property), a symbol or a file of the code, or a call
    of the code graph across a part's boundary."""
    label: str
    detail: str


class TraceEdgeOut(BaseModel):
    """What ties one node of the trace to another."""

    source: str
    relation: Literal[
        "holds",
        "model",
        "code",
        "files",
        "states",
        "reads",
        "writes",
        "answers",
        "states-not-specified",
        "crosses-symbol",
        "crosses-file",
        "crosses-stated",
        "free-choice",
    ]
    target: str


class TraceOut(BaseModel):
    """The part of the published trace reached by a walk: its nodes and the edges between them."""

    nodes: list[TraceNodeOut]
    edges: list[TraceEdgeOut]


class ModelViewOut(BaseModel):
    """A view of the published model, rendered as data: nodes and edges for a tree or an
    interconnection view, columns and rows for a table."""

    name: str
    """The view's qualified name."""
    kind: str
    nodes: list[ViewNodeOut]
    edges: list[ViewEdgeOut]
    columns: list[str]
    rows: list[list[str]]
    notices: list[str]
    """What the rendering says of itself, as that an expose selected nothing."""


# Events: one member per event type, discriminated by `type`. Repository events carry no run.


class RepositoryEventPayload(BaseModel):
    repository_id: str


class RunQueuedPayload(BaseModel):
    kind: Literal["derive"]


class RunStartedPayload(BaseModel):
    pass


class StepStartedPayload(BaseModel):
    step: str


class StepProgressPayload(BaseModel):
    step: str
    done: int
    total: int | None


class StepFinishedPayload(BaseModel):
    step: str
    status: Literal["succeeded", "failed"]
    error: RunErrorOut | None


class RunFinishedPayload(BaseModel):
    status: Literal["succeeded", "failed", "cancelled", "interrupted"]
    error: RunErrorOut | None


class IndexChangedPayload(BaseModel):
    repository_id: str
    attempt_id: str
    state: Literal["ready", "failed"]
    version_label: str | None
    """The version the attempt made; `None` when it failed."""
    error: IndexErrorOut | None
    """Why the attempt failed; `None` when its index is ready."""


class IndexProgressPayload(BaseModel):
    repository_id: str
    attempt_id: str
    phase: Literal["walk", "extract", "build", "analyse", "write"]
    """The phase the index attempt has just begun."""


class RepositoryModelChangedPayload(BaseModel):
    repository_id: str
    version_id: str
    """The model version that was published."""


class _RepositoryEvent(BaseModel):
    id: int
    run_id: None
    repository_id: str
    at: datetime
    payload: RepositoryEventPayload


class _RunEvent(BaseModel):
    id: int
    run_id: str
    repository_id: str
    at: datetime


class RepositoryAddedEvent(_RepositoryEvent):
    type: Literal["repository.added"]


class RepositoryRemovedEvent(_RepositoryEvent):
    type: Literal["repository.removed"]


class RepositoryIndexChangedEvent(BaseModel):
    """An index attempt ended: its version's index is ready, or the attempt failed."""

    id: int
    type: Literal["repository.index_changed"]
    run_id: None
    repository_id: str
    at: datetime
    payload: IndexChangedPayload


class RepositoryIndexProgressEvent(BaseModel):
    """An index attempt began one of its phases."""

    id: int
    type: Literal["repository.index_progress"]
    run_id: None
    repository_id: str
    at: datetime
    payload: IndexProgressPayload


class RepositoryModelChangedEvent(BaseModel):
    """A new version of the repository's model was published. A run that changed nothing
    announces none."""

    id: int
    type: Literal["repository.model_changed"]
    run_id: None
    repository_id: str
    at: datetime
    payload: RepositoryModelChangedPayload


class RunQueuedEvent(_RunEvent):
    type: Literal["run.queued"]
    payload: RunQueuedPayload


class RunStartedEvent(_RunEvent):
    type: Literal["run.started"]
    payload: RunStartedPayload


class StepStartedEvent(_RunEvent):
    type: Literal["step.started"]
    payload: StepStartedPayload


class StepProgressEvent(_RunEvent):
    type: Literal["step.progress"]
    payload: StepProgressPayload


class StepFinishedEvent(_RunEvent):
    type: Literal["step.finished"]
    payload: StepFinishedPayload


class RunFinishedEvent(_RunEvent):
    type: Literal["run.finished"]
    payload: RunFinishedPayload


class RunEventOut(
    RootModel[
        Annotated[
            RepositoryAddedEvent
            | RepositoryRemovedEvent
            | RepositoryIndexChangedEvent
            | RepositoryIndexProgressEvent
            | RepositoryModelChangedEvent
            | RunQueuedEvent
            | RunStartedEvent
            | StepStartedEvent
            | StepProgressEvent
            | StepFinishedEvent
            | RunFinishedEvent,
            Field(discriminator="type"),
        ]
    ]
):
    """One recorded event, as the stream's `data`. The SSE `id` is its `id`, and the SSE `event`
    its `type`."""


def run_error_out(error: RunError | None) -> RunErrorOut | None:
    return None if error is None else RunErrorOut(type=error.type, detail=error.detail)


def _step_out(step: RunStep) -> RunStepOut:
    return RunStepOut(
        name=step.name,
        status=step.status.value,
        done=step.done,
        total=step.total,
        started_at=step.started_at,
        finished_at=step.finished_at,
        error=run_error_out(step.error),
    )


def run_out(run: Run) -> RunOut:
    return RunOut(
        id=run.id,
        repository_id=run.repository_id,
        kind=run.kind,
        trigger=run.trigger,
        status=run.status.value,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        error=run_error_out(run.error),
        steps=[_step_out(step) for step in run.steps],
        until=cast(DeriveTarget, run.request.until),
        include_views=run.request.include_views,
    )


def index_out(state: IndexState) -> IndexOut | None:
    if state.status == "none":
        return None
    index, failure = state.index, state.failure
    return IndexOut(
        status=state.status,
        version_label=None if index is None else index.version_label,
        indexed_at=None if index is None else index.indexed_at,
        counts=None if index is None else IndexCountsOut(**asdict(index.counts)),
        diagnostics=(
            None
            if index is None
            else IndexDiagnosticsOut(
                **{key: list(paths) for key, paths in asdict(index.diagnostics).items()}
            )
        ),
        error=None if failure is None else IndexErrorOut(type=failure.type, detail=failure.detail),
    )


def repository_out(view: RepositoryView) -> RepositoryOut:
    repository = view.repository
    return RepositoryOut(
        id=repository.id,
        name=repository.name,
        path=repository.path,
        added_at=repository.added_at,
        updates=view.updates,
        last_run=None if view.last_run is None else run_out(view.last_run),
        index=index_out(view.index),
    )


def listing_out(listing: DirectoryListing) -> DirectoryListingOut:
    return DirectoryListingOut(
        path=listing.path,
        parent=listing.parent,
        is_git_repository=listing.is_git_repository,
        places=[PlaceOut(name=place.name, path=place.path) for place in listing.places],
        entries=[
            DirectoryEntryOut(
                name=entry.name, path=entry.path, is_git_repository=entry.is_git_repository
            )
            for entry in listing.entries
        ],
    )


def event_out(event: RunEvent) -> RunEventOut:
    """Raises `pydantic.ValidationError` for an event whose payload breaks its schema."""
    return RunEventOut.model_validate(
        {
            "id": event.id,
            "run_id": event.run_id,
            "repository_id": event.repository_id,
            "type": event.type.value,
            "payload": event.payload,
            "at": event.at,
        }
    )


def graph_node_out(node: GraphNode) -> GraphNodeOut:
    return GraphNodeOut(
        id=node.id,
        label=node.label,
        kind=node.kind,
        language=node.language,
        file=node.file,
        line=node.line,
    )


def code_map_out(code_map: CodeMap) -> CodeMapOut:
    return CodeMapOut(
        version_label=code_map.version_label,
        folders=list(code_map.folders),
        nodes=[graph_node_out(node) for node in code_map.nodes],
        imports=[
            FileImportOut(source=i.source, target=i.target, count=i.count) for i in code_map.imports
        ],
        counts=dict(code_map.counts),
        cycles=[list(cycle) for cycle in code_map.cycles],
        levels=dict(code_map.levels),
    )


def code_node_out(details: NodeDetails) -> CodeNodeOut:
    return CodeNodeOut(
        node=graph_node_out(details.node),
        contains=[graph_node_out(node) for node in details.contains],
        relations_out=[
            NodeRelationOut(relation=relation, node=graph_node_out(node))
            for relation, node in details.relations_out
        ],
        relations_in=[
            NodeRelationOut(relation=relation, node=graph_node_out(node))
            for relation, node in details.relations_in
        ],
    )


def excerpt_out(excerpt: Excerpt) -> ExcerptOut:
    return ExcerptOut(file=excerpt.file, start_line=excerpt.start_line, text=excerpt.text)


def model_view_items_out(names: Sequence[str]) -> list[ModelViewItemOut]:
    return [ModelViewItemOut(qualified_name=name, name=name.rsplit("::", 1)[-1]) for name in names]


def model_view_out(rendered: ModelViewRendered) -> ModelViewOut:
    view = rendered.view
    return ModelViewOut(
        name=view.name,
        kind=view.kind,
        nodes=[
            ViewNodeOut(
                id=node.id,
                name=node.name,
                kind=node.kind,
                type=node.type,
                qualified_name=node.qualified_name,
                owner=node.owner,
                ports=[
                    ViewPortOut(name=port.name, qualified_name=port.qualified_name)
                    for port in node.ports
                ],
                realizations=list(rendered.realizations.get(node.qualified_name or "", ())),
            )
            for node in view.nodes
        ],
        edges=[
            ViewEdgeOut(
                source=edge.source,
                target=edge.target,
                kind=edge.kind,
                label=edge.label,
                source_port=edge.source_port,
                target_port=edge.target_port,
            )
            for edge in view.edges
        ],
        columns=list(view.columns),
        rows=[list(row) for row in view.rows],
        notices=list(view.notices),
    )


def trace_out(trace: Trace) -> TraceOut:
    return TraceOut(
        nodes=[
            TraceNodeOut(id=node.id, kind=node.kind, label=node.label, detail=node.detail)
            for node in trace.nodes
        ],
        edges=[
            TraceEdgeOut(source=edge.source, relation=edge.relation, target=edge.target)
            for edge in trace.edges
        ],
    )


def model_out(view: ModelView) -> ModelOut:
    version = view.version
    return ModelOut(
        version_id=version.id,
        run_id=version.run_id,
        pass_name=version.pass_name,
        code_version=version.code_version,
        derived_at=version.published_at,
        stale=view.stale,
        unassigned=list(view.unassigned),
        files=[
            ModelFileOut(path=document.path, text=document.text)
            for document in sorted(view.documents, key=lambda document: document.path)
        ],
    )
