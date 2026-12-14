"""Object-rooted, `$ref`-free Pydantic output schemas for the bidirectional `mage` MCP tools.

Every model inherits from `OutputModel` (`extra="ignore"`), never `extra="forbid"`, so long-lived
`mage mcp` bridges stay forward-compatible across engine upgrades. All schemas remain non-recursive
so `mage_infra.agents.schemas.inlined()` produces a flat, object-rooted JSON Schema.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

QueryStatus = Literal[
    "ok",
    "not_found",
    "no_model",
    "not_yet_published",
    "unavailable",
    "source_changed",
    "source_unavailable",
    "ambiguous_candidates",
    "index_superseded",
    "cursor_expired",
]

ModelGraphStatus = Literal["ok", "stale", "no_model", "unavailable"]
SourceStatus = Literal[
    "ok",
    "not_requested",
    "source_changed",
    "source_unavailable",
    "unavailable",
]
SourceMatch = Literal["exact", "ambiguous", "document", "source_changed", "source_unavailable"]
TotalRelation = Literal["eq", "gte", "unknown"]


class OutputModel(BaseModel):
    """Shared base for MCP structured outputs; ignores unknown future fields."""

    model_config = ConfigDict(extra="ignore")


class SnapshotInfo(OutputModel):
    """Three-snapshot provenance pinned to a single query response."""

    repository: str
    index_version: str | None = None
    model_version: str | None = None
    model_pass: str | None = None
    model_run_id: str | None = None
    code_version: str | None = None
    stale: bool | None = None


class CoverageInfo(OutputModel):
    """Completeness, cap, and pagination metadata for a structured MCP response."""

    total_relation: TotalRelation = "eq"
    truncated: bool = False
    omitted_count: int = 0
    ambiguous_edges_hidden: int = 0
    depth_capped: bool = False
    next_cursor: str | None = None


class CandidateItem(OutputModel):
    """A code-graph or SysML model candidate returned by `search` or disambiguation."""

    domain: Literal["code", "model"]
    kind: str
    id: str
    label: str
    path: str | None = None
    line: int | None = None
    qualified_name: str | None = None


class ToolOutput(OutputModel):
    """Common response envelope shared by all four structured MCP query tools."""

    status: QueryStatus
    message: str | None = None
    snapshot: SnapshotInfo
    coverage: CoverageInfo = Field(default_factory=CoverageInfo)
    untrusted_repo_text: bool = False
    candidates: list[CandidateItem] = Field(default_factory=list)


class SearchOutput(ToolOutput):
    """Structured output for the `search` tool."""

    items: list[CandidateItem] = Field(default_factory=list)


class CodeLocation(OutputModel):
    """Resolved file, line, kind, and language of a code target."""

    path: str | None = None
    line: int | None = None
    kind: str
    language: str | None = None


class SourceLine(OutputModel):
    """A single 1-indexed line of repository source text."""

    line: int
    text: str


class SourceExcerpt(OutputModel):
    """Verified source-file excerpt for `inspect_code`."""

    status: SourceStatus
    lines: list[SourceLine] = Field(default_factory=list)


class CallNeighbor(OutputModel):
    """A caller or callee neighbor with graphify provenance."""

    id: str
    label: str
    kind: str
    path: str | None = None
    line: int | None = None
    relation: str
    confidence: str | None = None
    confidence_score: float | None = None
    source_location: str | None = None


class LiveCallGraph(OutputModel):
    """Callers and callees read from a pinned live code-graph snapshot."""

    snapshot_index_version: str | None = None
    callers: list[CallNeighbor] = Field(default_factory=list)
    callees: list[CallNeighbor] = Field(default_factory=list)


class SymbolTieItem(OutputModel):
    """An explicit code <-> model tie (`@Mage::WayIn`, `@Mage::Source`, `@Mage::Exit`, etc.)."""

    tie_kind: str
    element: str
    document: str | None = None
    path: str | None = None
    symbol: str | None = None
    line: int | None = None
    quote: str | None = None
    match: SourceMatch | None = None
    reason: str | None = None


class ModelElementRef(OutputModel):
    """Compact reference to a SysML model element."""

    qualified_name: str
    kind: str
    document: str | None = None
    doc: str | None = None
    realizations: list[str] = Field(default_factory=list)


class SpecificationRef(OutputModel):
    """Reference to a TLA+ specification module linked to model elements."""

    module: str
    path: str
    about: list[str] = Field(default_factory=list)
    document: str | None = None


class VerdictItem(OutputModel):
    """Published TLC verdict for one property in one scenario/config."""

    part: str
    module: str
    config: str
    scenario: str
    property: str
    result: Literal["holds", "violated", "unchecked"]
    states: int = 0
    assumptions: list[str] = Field(default_factory=list)


class CodeModelTies(OutputModel):
    """Model ties attached to a code target, computed against the model's frozen graph."""

    snapshot_model_version: str | None = None
    model_graph_status: ModelGraphStatus
    direct_symbol_ties: list[SymbolTieItem] = Field(default_factory=list)
    file_realization_owners: list[ModelElementRef] = Field(default_factory=list)
    actions: list[ModelElementRef] = Field(default_factory=list)
    requirements: list[ModelElementRef] = Field(default_factory=list)
    verification_cases: list[ModelElementRef] = Field(default_factory=list)
    specifications: list[SpecificationRef] = Field(default_factory=list)
    verdicts: list[VerdictItem] = Field(default_factory=list)


class InspectCodeOutput(ToolOutput):
    """Structured output for the `inspect_code` tool."""

    target: str | None = None
    location: CodeLocation | None = None
    source: SourceExcerpt | None = None
    live_call_graph: LiveCallGraph | None = None
    model_ties: CodeModelTies | None = None


class ModelPortItem(OutputModel):
    """A port usage or directed feature on a SysML model element."""

    name: str
    qualified_name: str | None = None
    definition: str | None = None
    conjugated: bool = False
    direction: Literal["in", "out", "inout"] | None = None


class ModelRelationItem(OutputModel):
    """A structural or behavioral relation involving the inspected model element."""

    relation: str
    source: str
    target: str
    detail: str | None = None


class RealizingFileItem(OutputModel):
    """A repository file realizing a SysML model element."""

    path: str
    pattern: str | None = None
    in_frozen_graph: bool = True


class RealizingFilesInfo(OutputModel):
    """Realizing files resolved at the model's frozen code version."""

    status: ModelGraphStatus
    files: list[RealizingFileItem] = Field(default_factory=list)


class ModelCrossingItem(OutputModel):
    """A boundary crossing or connection backing a model element."""

    kind: Literal["crosses-symbol", "crosses-file", "crosses-stated", "connection", "not_connected"]
    other: str
    direction: str | None = None
    port: str | None = None
    joining: str | None = None
    reason: str | None = None
    source_location: str | None = None


class ModelFindingItem(OutputModel):
    """A model finding attached to the inspected element."""

    category: str
    summary: str
    detail: str | None = None


class FileExcerpt(OutputModel):
    """Verified excerpt of one repository file linked to a model element."""

    path: str
    status: SourceStatus
    start_line: int | None = None
    lines: list[SourceLine] = Field(default_factory=list)


class ModelSourceExcerpts(OutputModel):
    """Source excerpts grouped under `inspect_model`."""

    status: SourceStatus
    excerpts: list[FileExcerpt] = Field(default_factory=list)


class InspectModelOutput(ToolOutput):
    """Structured output for the `inspect_model` tool."""

    element: str | None = None
    kind: str | None = None
    usage_or_def: Literal["usage", "definition", "other"] | None = None
    document: str | None = None
    ports: list[ModelPortItem] = Field(default_factory=list)
    relations: list[ModelRelationItem] = Field(default_factory=list)
    realizing_files: RealizingFilesInfo | None = None
    symbol_ties: list[SymbolTieItem] = Field(default_factory=list)
    crossings: list[ModelCrossingItem] = Field(default_factory=list)
    specifications: list[SpecificationRef] = Field(default_factory=list)
    verdicts: list[VerdictItem] = Field(default_factory=list)
    findings: list[ModelFindingItem] = Field(default_factory=list)
    source: ModelSourceExcerpts | None = None


class TraceNodeItem(OutputModel):
    """A node visited during a traceability or call-graph trace."""

    id: str
    kind: str
    label: str
    detail: str | None = None
    path: str | None = None
    line: int | None = None
    owning_parts: list[str] = Field(default_factory=list)


class TraceEdgeItem(OutputModel):
    """An edge traversed during a traceability or call-graph trace."""

    source: str
    target: str
    relation: str
    direction: str | None = None
    confidence: str | None = None
    confidence_score: float | None = None
    source_location: str | None = None
    owning_parts: list[str] = Field(default_factory=list)


class TraceOutput(ToolOutput):
    """Structured output for the `trace` tool."""

    mode: Literal["traceability", "callers", "callees"]
    direction: Literal["up", "down", "both"]
    start: str | None = None
    nodes: list[TraceNodeItem] = Field(default_factory=list)
    edges: list[TraceEdgeItem] = Field(default_factory=list)


class ConformanceLedgerItem(OutputModel):
    """Explicit verification status of one conformance check family."""

    check: Literal["realizations", "ways_in", "exits", "crossings", "ties", "observations"]
    status: Literal["verified", "violated", "skipped"]
    reason: str | None = None


class ConformanceFindingItem(OutputModel):
    """One boundary or tie drift finding enriched with impacted model elements."""

    code: str
    part: str | None = None
    path: str
    message: str
    affected_requirements: list[str] = Field(default_factory=list)
    affected_cases: list[str] = Field(default_factory=list)
    affected_specs: list[str] = Field(default_factory=list)


class ConformanceReportOutput(OutputModel):
    """Structured output for the `check_conformance` tool."""

    model_version_id: str
    code_version: str
    stale: bool
    summary_status: Literal["clean", "violated", "incomplete"]
    changed_files: list[str] = Field(default_factory=list)
    ledger: list[ConformanceLedgerItem] = Field(default_factory=list)
    findings: list[ConformanceFindingItem] = Field(default_factory=list)
    drifted_parts: list[str] = Field(default_factory=list)
    untrusted_repo_text: bool = True


class ModelProblemPayload(OutputModel):
    """One SysML parse or structural/form problem reported by `validate_model`."""

    code: str
    path: str
    line: int
    message: str


class ModelValidationReportOutput(OutputModel):
    """Structured output for the `validate_model` tool."""

    valid: bool
    problems: list[ModelProblemPayload] = Field(default_factory=list)


class SpecProblemPayload(OutputModel):
    """One SANY problem reported by `check_spec`."""

    path: str
    line: int
    message: str


class TraceStepPayload(OutputModel):
    """One state of a counterexample trace returned by `check_spec`."""

    action: str
    state: dict[str, str] = Field(default_factory=dict)


class SpecVerdictPayload(OutputModel):
    """Outcome of checking one TLA+ property under a configuration."""

    property: str
    config: str
    result: Literal["hold", "violated", "unchecked"]
    states: int
    reason: str | None = None
    trace: list[TraceStepPayload] = Field(default_factory=list)


class SpecCheckReportOutput(OutputModel):
    """Structured output for the `check_spec` tool."""

    sany_valid: bool
    sany_problems: list[SpecProblemPayload] = Field(default_factory=list)
    verdicts: list[SpecVerdictPayload] = Field(default_factory=list)
    timed_out: bool


class DraftScopePayload(OutputModel):
    """Planned and impacted repository target scope for a design draft."""

    added_targets: list[str] = Field(default_factory=list)
    modified_targets: list[str] = Field(default_factory=list)
    removed_targets: list[str] = Field(default_factory=list)
    touched_parts: list[str] = Field(default_factory=list)


class DraftSpecReportItem(OutputModel):
    """SANY and TLC verification report for one `.tla`/`.cfg` pair inside a draft."""

    module: str
    config: str
    sany_valid: bool
    sany_problems: list[SpecProblemPayload] = Field(default_factory=list)
    verdicts: list[SpecVerdictPayload] = Field(default_factory=list)
    timed_out: bool


class DraftOpenOutput(OutputModel):
    """Structured output for `draft_open`."""

    draft_id: str
    workspace_path: str
    base_version_id: str | None = None
    branch_name: str | None = None
    status: str


class DraftCheckOutput(OutputModel):
    """Structured output for `draft_check`."""

    draft_id: str
    valid: bool
    tree_sha256: str
    problems: list[ModelProblemPayload] = Field(default_factory=list)
    spec_reports: list[DraftSpecReportItem] = Field(default_factory=list)
    tlc_violated: int = 0
    tlc_unchecked: int = 0
    planned_scope: DraftScopePayload = Field(default_factory=DraftScopePayload)


class ElementDeltaPayload(OutputModel):
    """Added, modified, and removed qualified names for one SysML element category."""

    added: list[str] = Field(default_factory=list)
    modified: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)


class TlaPropertyDeltaPayload(OutputModel):
    """Added, modified, and removed TLA+ properties across `.tla` and `.cfg` files."""

    added: list[str] = Field(default_factory=list)
    modified: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)


class PlannedItemPayload(OutputModel):
    """One `@Mage::Planned` entry attached to a draft model element."""

    qualified_name: str
    kind: str
    document: str
    target: str
    reason: str


class PlannedDeltaPayload(OutputModel):
    """Added, modified, removed, and currently active `@Mage::Planned` entries."""

    added: list[PlannedItemPayload] = Field(default_factory=list)
    modified: list[PlannedItemPayload] = Field(default_factory=list)
    removed: list[PlannedItemPayload] = Field(default_factory=list)
    current: list[PlannedItemPayload] = Field(default_factory=list)


class DraftDiffOutput(OutputModel):
    """Structured output for `draft_diff`."""

    draft_id: str
    parts: ElementDeltaPayload = Field(default_factory=ElementDeltaPayload)
    ports: ElementDeltaPayload = Field(default_factory=ElementDeltaPayload)
    connections: ElementDeltaPayload = Field(default_factory=ElementDeltaPayload)
    actions: ElementDeltaPayload = Field(default_factory=ElementDeltaPayload)
    requirements: ElementDeltaPayload = Field(default_factory=ElementDeltaPayload)
    verification_cases: ElementDeltaPayload = Field(default_factory=ElementDeltaPayload)
    tla_properties: TlaPropertyDeltaPayload = Field(default_factory=TlaPropertyDeltaPayload)
    planned: PlannedDeltaPayload = Field(default_factory=PlannedDeltaPayload)
    planned_scope: DraftScopePayload = Field(default_factory=DraftScopePayload)


class DraftApproveOutput(OutputModel):
    """Structured output for `draft_approve`."""

    draft_id: str
    status: str
    approved_tree_sha: str
    approved_at: str
    approved_by: str
    note: str | None = None


class DraftReconcileOutput(OutputModel):
    """Structured output for `draft_reconcile`."""

    draft_id: str
    status: str
    model_version_id: str | None = None
    code_version: str | None = None
    planned_unimplemented: list[str] = Field(default_factory=list)
    merged_paths: list[str] = Field(default_factory=list)
