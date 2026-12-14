"""Structured bidirectional MCP query tools (`search`, `inspect_code`, `inspect_model`, `trace`,
`check_conformance`, `validate_model`, `check_spec`) and their argument schemas, projection
mappers, and pagination helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal, cast

from mage_core import usecases
from mage_core.index.graph import GraphNode, LoadedGraph
from mage_core.modelstore import PublishedModel
from mage_core.runfiles import FrozenIndex
from mage_core.sysml import ModelFacts
from mage_core.usecases import AppPorts
from mage_core.usecases.trace import TraceNotFound
from mage_modeling.findings import FindingStatus, ModelFindingsReport
from mage_modeling.patterns import PatternError, matched
from mage_modeling.queries import (
    CodeNeighbor,
    CodeProjection,
    DirectSymbolTie,
    LinkedSpecification,
    LinkedVerdict,
    ModelProjection,
    SourceFileStatus,
    inspect_code_projection,
    inspect_model_projection,
)
from mage_modeling.specs.names import short_name
from mage_modeling.specs.trace import trace_from_json
from pydantic import BaseModel, Field, field_validator, model_validator

from mage_infra.mcp import conformance_service, trace_queries
from mage_infra.mcp.conformance_service import (
    DEFAULT_SPEC_TIMEOUT_S,
    DraftDocument,
    DraftSpecFile,
    clamp_spec_timeout,
    validate_draft_documents,
    validate_draft_spec_inputs,
    validate_relative_posix_path,
)
from mage_infra.mcp.cursors import (
    CursorPayload,
    encode_cursor,
    paginate_items,
    params_hash,
    validate_cursor,
)
from mage_infra.mcp.model_snapshots import (
    FINDING_LABELS,
    NO_REPOSITORY,
    READ_ONLY_ANNOTATIONS,
    STRUCTURED_MAX_BYTES,
    STRUCTURED_MAX_ROWS,
    UNTRUSTED_PROVENANCE_NOTE,
    PinnedSnapshot,
    RepositoryArguments,
    compute_findings_report,
    excerpt_source_lines,
    frozen_loaded_graph,
    live_kept_and_digests,
    make_model_tool,
    model_source_paths,
    pin_snapshot,
    source_status,
    verify_files,
)
from mage_infra.mcp.schemas import (
    CallNeighbor,
    CandidateItem,
    CodeLocation,
    CodeModelTies,
    ConformanceReportOutput,
    CoverageInfo,
    FileExcerpt,
    InspectCodeOutput,
    InspectModelOutput,
    LiveCallGraph,
    ModelCrossingItem,
    ModelElementRef,
    ModelFindingItem,
    ModelGraphStatus,
    ModelPortItem,
    ModelRelationItem,
    ModelSourceExcerpts,
    ModelValidationReportOutput,
    RealizingFileItem,
    RealizingFilesInfo,
    SearchOutput,
    SnapshotInfo,
    SourceExcerpt,
    SourceLine,
    SourceStatus,
    SpecCheckReportOutput,
    SpecificationRef,
    SymbolTieItem,
    TraceEdgeItem,
    TraceNodeItem,
    TraceOutput,
    VerdictItem,
)
from mage_infra.mcp.tools import Arguments, Caller, StructuredResult, Tool


def _normalize_confidence_value(value: object) -> object:
    if isinstance(value, str):
        return value.strip().upper()
    return value


class SearchArguments(RepositoryArguments):
    text: str = Field(min_length=1, description="Query text to search in code and/or model.")
    domain: Literal["both", "code", "model"] = Field(
        default="both",
        description="Domain to search: `both`, `code`, or `model`.",
    )
    kinds: list[str] | None = Field(
        default=None,
        description="Optional filter of node or element kinds (for example `function`, `class`, "
        "`file`, `part def`, `requirement def`).",
    )
    limit: int = Field(
        default=25,
        ge=1,
        le=200,
        description="Maximum number of items per page (1 to 200).",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque pagination cursor returned by a previous `search` call.",
    )


class InspectCodeArguments(RepositoryArguments):
    target: str = Field(
        min_length=1,
        description="Code target: `<path>`, `<path>#<symbol>`, symbol name, or graph node id.",
    )
    depth: int = Field(
        default=1,
        ge=1,
        le=3,
        description="Call-neighbor traversal depth in the live graph (1 to 3).",
    )
    min_confidence: Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"] = Field(
        default="INFERRED",
        description="Minimum confidence threshold for live call-graph neighbors (`EXTRACTED`, "
        "`INFERRED`, `AMBIGUOUS`).",
    )
    include_source: bool = Field(
        default=False,
        description="When true, include verified repository source lines (checked against the "
        "index's per-file SHA-256).",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque pagination cursor returned by a previous `inspect_code` call.",
    )

    @field_validator("min_confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: object) -> object:
        return _normalize_confidence_value(value)


class InspectModelArguments(RepositoryArguments):
    element: str = Field(
        min_length=1,
        description="SysML qualified name, short name, conjugated port `~P`, requirement, or "
        "`spec:<Module>.<name>`.",
    )
    include_source: bool = Field(
        default=False,
        description="When true, include verified repository source excerpts for linked ties.",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque pagination cursor returned by a previous `inspect_model` call.",
    )


class TraceArguments(RepositoryArguments):
    start: str = Field(
        min_length=1,
        description="Start target: node id, SysML qualified name, `<path>#<symbol>`, `<path>`, "
        "symbol name, or `<Module>.<name>`.",
    )
    direction: Literal["both", "up", "down"] = Field(
        default="both",
        description="Walk direction for traceability mode (`both`, `up`, `down`).",
    )
    mode: Literal["traceability", "callers", "callees"] = Field(
        default="traceability",
        description="Trace mode: `traceability` (model/spec/code), `callers` (live reverse calls), "
        "or `callees` (live forward calls).",
    )
    depth: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum traversal depth for `callers` or `callees` mode (1 to 10).",
    )
    min_confidence: Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"] = Field(
        default="INFERRED",
        description="Minimum confidence threshold for `callers` or `callees` mode (`EXTRACTED`, "
        "`INFERRED`, `AMBIGUOUS`).",
    )
    cursor: str | None = Field(
        default=None,
        description="Opaque pagination cursor returned by a previous `trace` call.",
    )

    @field_validator("min_confidence", mode="before")
    @classmethod
    def _normalize_confidence(cls, value: object) -> object:
        return _normalize_confidence_value(value)


class CheckConformanceArguments(RepositoryArguments):
    paths: list[str] | None = Field(
        default=None,
        description="Optional relative POSIX file paths or directory prefixes to filter "
        "`changed_files`.",
    )

    @field_validator("paths")
    @classmethod
    def _validate_paths(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return [validate_relative_posix_path(item) for item in value]


class ValidateModelArguments(Arguments):
    documents: list[DraftDocument] = Field(
        min_length=1,
        description="Non-empty list of draft SysML `.sysml` documents (<= 512 KiB total).",
    )

    @field_validator("documents")
    @classmethod
    def _validate_documents(cls, value: list[DraftDocument]) -> list[DraftDocument]:
        return validate_draft_documents(value)


class CheckSpecArguments(Arguments):
    files: list[DraftSpecFile] = Field(
        min_length=1,
        description="Non-empty list of draft TLA+ `.tla` and `.cfg` files (<= 512 KiB total).",
    )
    module: str = Field(description="Root TLA+ module name matching `<module>.tla`.")
    config: str = Field(description="Configuration `.cfg` path, filename, or stem to check.")
    timeout_s: int = Field(
        default=DEFAULT_SPEC_TIMEOUT_S,
        description="Model-checking timeout in seconds (clamped to 1..120).",
    )

    @field_validator("timeout_s", mode="before")
    @classmethod
    def _reject_bool_timeout(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("timeout_s must be an integer, not a boolean.")
        return value

    @field_validator("timeout_s", mode="after")
    @classmethod
    def _clamp_timeout(cls, value: int) -> int:
        return clamp_spec_timeout(value)

    @model_validator(mode="after")
    def _validate_spec_request(self) -> CheckSpecArguments:
        files, module, config, timeout_s = validate_draft_spec_inputs(
            self.files, self.module, self.config, self.timeout_s
        )
        self.files = files
        self.module = module
        self.config = config
        self.timeout_s = timeout_s
        return self


class _QueryModelTools:
    def __init__(self, ports: Callable[[], AppPorts]) -> None:
        self._ports = ports

    async def search(self, _caller: Caller, arguments: SearchArguments) -> StructuredResult:
        ports = self._ports()
        if await ports.repositories.get(arguments.repository) is None:
            return StructuredResult(
                SearchOutput(
                    status="not_found",
                    message=NO_REPOSITORY.format(arguments.repository),
                    snapshot=SnapshotInfo(repository=arguments.repository),
                )
            )

        snapshot = await pin_snapshot(ports, arguments.repository)
        p_hash = params_hash(
            {
                "text": arguments.text,
                "domain": arguments.domain,
                "kinds": sorted(arguments.kinds) if arguments.kinds is not None else None,
                "limit": arguments.limit,
            }
        )
        offset = _resolve_cursor_offset(
            arguments.cursor,
            repository=arguments.repository,
            tool="search",
            p_hash=p_hash,
            snapshot=snapshot,
        )
        if offset is None:
            return StructuredResult(
                SearchOutput(
                    status="cursor_expired",
                    message="Cursor expired or does not match current snapshot/parameters.",
                    snapshot=snapshot.snapshot_info,
                )
            )

        snap = snapshot.snap
        published = snapshot.published
        if arguments.domain == "model" and published is None:
            return StructuredResult(
                SearchOutput(
                    status="no_model",
                    message=f"No model is published for {arguments.repository} yet.",
                    snapshot=snapshot.snapshot_info,
                )
            )
        if arguments.domain == "code" and snap is None:
            return StructuredResult(
                SearchOutput(
                    status="unavailable",
                    message="Repository has no code index snapshot loaded yet.",
                    snapshot=snapshot.snapshot_info,
                )
            )
        if arguments.domain == "both" and snap is None and published is None:
            return StructuredResult(
                SearchOutput(
                    status="unavailable",
                    message="Repository has neither a code index nor a published model yet.",
                    snapshot=snapshot.snapshot_info,
                )
            )

        kinds_set = set(arguments.kinds) if arguments.kinds else None
        ranked_items: list[tuple[tuple[int, int, str, str], CandidateItem]] = []

        if arguments.domain in ("both", "code") and snap is not None:
            search_limit = max(200, offset + arguments.limit * 4)
            nodes = await ports.graphs.search_snapshot(snap, arguments.text, limit=search_limit)
            if nodes is None:
                return StructuredResult(
                    SearchOutput(
                        status="index_superseded",
                        message="The live code index changed during search; retry.",
                        snapshot=snapshot.snapshot_info,
                    )
                )
            needle = arguments.text.strip().casefold()
            for rank_idx, node in enumerate(nodes):
                if kinds_set is not None and node.kind not in kinds_set:
                    continue
                tier = _code_match_tier(node, needle)
                ranked_items.append(
                    (
                        (tier, rank_idx, node.label, node.id),
                        CandidateItem(
                            domain="code",
                            kind=node.kind,
                            id=node.id,
                            label=node.label,
                            path=node.file,
                            line=node.line,
                        ),
                    )
                )

        if arguments.domain in ("both", "model") and published is not None:
            facts = await ports.sysml.facts(published.documents)
            ranked_items.extend(_search_model_items(facts, arguments.text, kinds_set))

        ranked_items.sort(key=lambda entry: entry[0])
        all_items = [item for _, item in ranked_items]
        page = paginate_items(
            all_items,
            offset=offset,
            max_rows=arguments.limit,
            max_bytes=STRUCTURED_MAX_BYTES,
            serialize=lambda item: item.model_dump_json(),
        )
        next_cursor = _next_cursor(
            repository=arguments.repository,
            tool="search",
            p_hash=p_hash,
            index_version=snapshot.index_version,
            model_commit=snapshot.model_commit,
            next_offset=page.next_offset,
        )
        has_repo_text = any(item.domain == "code" for item in page.items)
        notes: list[str] = []
        if arguments.domain == "both" and published is None:
            notes.append("No model is published yet; returning code results only.")
        if has_repo_text:
            notes.append(UNTRUSTED_PROVENANCE_NOTE)
        return StructuredResult(
            SearchOutput(
                status="ok",
                message=" ".join(notes) if notes else None,
                snapshot=snapshot.snapshot_info,
                coverage=CoverageInfo(
                    total_relation=page.total_relation,
                    truncated=page.truncated,
                    omitted_count=page.omitted_count,
                    next_cursor=next_cursor,
                ),
                untrusted_repo_text=has_repo_text,
                items=list(page.items),
            )
        )

    async def inspect_code(
        self, _caller: Caller, arguments: InspectCodeArguments
    ) -> StructuredResult:
        ports = self._ports()
        repo = await ports.repositories.get(arguments.repository)
        if repo is None:
            return StructuredResult(
                InspectCodeOutput(
                    status="not_found",
                    message=NO_REPOSITORY.format(arguments.repository),
                    snapshot=SnapshotInfo(repository=arguments.repository),
                    target=arguments.target,
                )
            )

        snapshot = await pin_snapshot(ports, arguments.repository)
        p_hash = params_hash(
            {
                "target": arguments.target,
                "depth": arguments.depth,
                "min_confidence": arguments.min_confidence,
                "include_source": arguments.include_source,
            }
        )
        offset = _resolve_cursor_offset(
            arguments.cursor,
            repository=arguments.repository,
            tool="inspect_code",
            p_hash=p_hash,
            snapshot=snapshot,
        )
        if offset is None:
            return StructuredResult(
                InspectCodeOutput(
                    status="cursor_expired",
                    message="Cursor expired or does not match current snapshot/parameters.",
                    snapshot=snapshot.snapshot_info,
                    target=arguments.target,
                )
            )

        snap = snapshot.snap
        published = snapshot.published
        repo_path = Path(repo.path)
        live_graph = snap.loaded_graph if snap is not None else None
        facts: ModelFacts | None = None
        frozen: FrozenIndex | None = None
        frozen_graph: LoadedGraph | None = None
        frozen_code: frozenset[str] = frozenset()
        frozen_tests: frozenset[str] = frozenset()
        verified_texts: dict[str, str] = {}
        verified_statuses: dict[str, SourceFileStatus] = {}

        if published is not None:
            facts = await ports.sysml.facts(published.documents)
            frozen = await ports.runfiles.frozen(arguments.repository, published.version.run_id)
            if frozen is not None:
                frozen_graph = await frozen_loaded_graph(ports, frozen)
                frozen_code = frozen.code
                frozen_tests = frozen.tests
                source_paths = {src.path.strip() for el in facts.elements for src in el.sources}
                verified_texts, verified_statuses = verify_files(
                    repo_path, frozen.kept, frozen.digests, source_paths
                )

        if live_graph is None and frozen_graph is None:
            return StructuredResult(
                InspectCodeOutput(
                    status="unavailable" if published is None else "not_found",
                    message="Repository has no code graph snapshot loaded yet.",
                    snapshot=snapshot.snapshot_info,
                    target=arguments.target,
                )
            )

        proj = inspect_code_projection(
            arguments.target,
            live_graph,
            live_version=snapshot.index_version,
            frozen_graph=frozen_graph,
            model_code_version=published.version.code_version if published is not None else None,
            facts=facts,
            documents=published.documents if published is not None else (),
            spec_files=published.texts if published is not None else (),
            texts=verified_texts if verified_texts else None,
            source_statuses=verified_statuses if verified_statuses else None,
            frozen_code=frozen_code,
            frozen_tests=frozen_tests,
            depth=arguments.depth,
            min_confidence=arguments.min_confidence,
            include_source=False,
        )

        if arguments.include_source and proj.status == "ok":
            target_file = (proj.live_node.file if proj.live_node is not None else None) or (
                proj.frozen_node.file if proj.frozen_node is not None else None
            )
            if target_file is not None and target_file not in verified_statuses:
                if frozen is not None:
                    kept, digests = frozen.kept, frozen.digests
                elif published is None:
                    idx = snapshot.index_record or await ports.indexes.get(arguments.repository)
                    kept, digests = live_kept_and_digests(idx, snap)
                else:
                    kept, digests = (), None
                extra_texts, extra_statuses = verify_files(repo_path, kept, digests, [target_file])
                verified_texts.update(extra_texts)
                verified_statuses.update(extra_statuses)
            proj = inspect_code_projection(
                arguments.target,
                live_graph,
                live_version=snapshot.index_version,
                frozen_graph=frozen_graph,
                model_code_version=published.version.code_version
                if published is not None
                else None,
                facts=facts,
                documents=published.documents if published is not None else (),
                spec_files=published.texts if published is not None else (),
                texts=verified_texts if verified_texts else None,
                source_statuses=verified_statuses if verified_statuses else None,
                frozen_code=frozen_code,
                frozen_tests=frozen_tests,
                depth=arguments.depth,
                min_confidence=arguments.min_confidence,
                include_source=True,
            )

        return StructuredResult(
            _build_inspect_code_output(
                arguments=arguments,
                snapshot_info=snapshot.snapshot_info,
                proj=proj,
                published=published,
                facts=facts,
                frozen=frozen,
                p_hash=p_hash,
                index_version=snapshot.index_version,
                model_commit=snapshot.model_commit,
                offset=offset,
            )
        )

    async def inspect_model(
        self, _caller: Caller, arguments: InspectModelArguments
    ) -> StructuredResult:
        ports = self._ports()
        repo = await ports.repositories.get(arguments.repository)
        if repo is None:
            return StructuredResult(
                InspectModelOutput(
                    status="not_found",
                    message=NO_REPOSITORY.format(arguments.repository),
                    snapshot=SnapshotInfo(repository=arguments.repository),
                    element=arguments.element,
                )
            )

        snapshot = await pin_snapshot(ports, arguments.repository)
        published = snapshot.published
        if published is None:
            return StructuredResult(
                InspectModelOutput(
                    status="no_model",
                    message=f"No model is published for {arguments.repository} yet.",
                    snapshot=snapshot.snapshot_info,
                    element=arguments.element,
                )
            )

        p_hash = params_hash(
            {"element": arguments.element, "include_source": arguments.include_source}
        )
        offset = _resolve_cursor_offset(
            arguments.cursor,
            repository=arguments.repository,
            tool="inspect_model",
            p_hash=p_hash,
            snapshot=snapshot,
        )
        if offset is None:
            return StructuredResult(
                InspectModelOutput(
                    status="cursor_expired",
                    message="Cursor expired or does not match current snapshot/parameters.",
                    snapshot=snapshot.snapshot_info,
                    element=arguments.element,
                )
            )

        facts = await ports.sysml.facts(published.documents)
        frozen = await ports.runfiles.frozen(arguments.repository, published.version.run_id)
        trace_text = await usecases.published_trace_text(
            ports, arguments.repository, published=published
        )
        trace = trace_from_json(trace_text) if trace_text is not None else None

        repo_path = Path(repo.path)
        frozen_graph: LoadedGraph | None = None
        verified_texts: dict[str, str] = {}
        verified_statuses: dict[str, SourceFileStatus] = {}
        if frozen is not None:
            frozen_graph = await frozen_loaded_graph(ports, frozen)
            tie_paths = model_source_paths(facts, published.texts)
            verified_texts, verified_statuses = verify_files(
                repo_path, frozen.kept, frozen.digests, tie_paths
            )

        findings_report, _ = await compute_findings_report(
            ports, repo_path, published, facts, frozen
        )
        proj = inspect_model_projection(
            arguments.element,
            facts,
            documents=published.documents,
            frozen_kept=frozen.kept if frozen is not None else None,
            frozen_code=frozen.code if frozen is not None else None,
            frozen_tests=frozen.tests if frozen is not None else None,
            frozen_graph=frozen_graph,
            spec_files=published.texts,
            trace=trace,
            findings_report=findings_report,
            texts=verified_texts if verified_texts else None,
            source_statuses=verified_statuses if verified_statuses else None,
            live_version=snapshot.index_version,
            model_code_version=published.version.code_version,
            include_source=arguments.include_source,
        )

        return StructuredResult(
            _build_inspect_model_output(
                arguments=arguments,
                snapshot_info=snapshot.snapshot_info,
                proj=proj,
                facts=facts,
                frozen=frozen,
                p_hash=p_hash,
                index_version=snapshot.index_version,
                model_commit=snapshot.model_commit,
                offset=offset,
            )
        )

    async def trace(self, _caller: Caller, arguments: TraceArguments) -> StructuredResult:
        ports = self._ports()
        if await ports.repositories.get(arguments.repository) is None:
            return StructuredResult(
                TraceOutput(
                    status="not_found",
                    message=NO_REPOSITORY.format(arguments.repository),
                    snapshot=SnapshotInfo(repository=arguments.repository),
                    mode=arguments.mode,
                    direction=arguments.direction,
                    start=arguments.start,
                )
            )

        snapshot = await pin_snapshot(ports, arguments.repository)
        p_hash = params_hash(
            {
                "start": arguments.start,
                "direction": arguments.direction,
                "mode": arguments.mode,
                "depth": arguments.depth,
                "min_confidence": arguments.min_confidence,
            }
        )
        offset = _resolve_cursor_offset(
            arguments.cursor,
            repository=arguments.repository,
            tool="trace",
            p_hash=p_hash,
            snapshot=snapshot,
        )
        if offset is None:
            return StructuredResult(
                TraceOutput(
                    status="cursor_expired",
                    message="Cursor expired or does not match current snapshot/parameters.",
                    snapshot=snapshot.snapshot_info,
                    mode=arguments.mode,
                    direction=arguments.direction,
                    start=arguments.start,
                )
            )

        published = snapshot.published
        if arguments.mode == "traceability":
            if published is None:
                return StructuredResult(
                    TraceOutput(
                        status="no_model",
                        message=f"No model is published for {arguments.repository} yet.",
                        snapshot=snapshot.snapshot_info,
                        mode=arguments.mode,
                        direction=arguments.direction,
                        start=arguments.start,
                    )
                )
            try:
                reached = await trace_queries.traceability_walk(
                    ports,
                    arguments.repository,
                    start=arguments.start,
                    direction=arguments.direction,
                    published=published,
                )
            except TraceNotFound:
                return StructuredResult(
                    TraceOutput(
                        status="not_found",
                        message=f"Trace has no node matching {arguments.start!r}.",
                        snapshot=snapshot.snapshot_info,
                        mode=arguments.mode,
                        direction=arguments.direction,
                        start=arguments.start,
                    )
                )
            if reached is None:
                return StructuredResult(
                    TraceOutput(
                        status="not_yet_published",
                        message=(
                            "No specification trace is published yet (verdicts pass has not run)."
                        ),
                        snapshot=snapshot.snapshot_info,
                        mode=arguments.mode,
                        direction=arguments.direction,
                        start=arguments.start,
                    )
                )
            nodes = [
                TraceNodeItem(id=n.id, kind=n.kind, label=n.label, detail=n.detail)
                for n in reached.nodes
            ]
            edges = [
                TraceEdgeItem(source=e.source, target=e.target, relation=e.relation)
                for e in reached.edges
            ]
            return StructuredResult(
                _paginate_trace_output(
                    arguments=arguments,
                    snapshot_info=snapshot.snapshot_info,
                    nodes=nodes,
                    edges=edges,
                    p_hash=p_hash,
                    index_version=snapshot.index_version,
                    model_commit=snapshot.model_commit,
                    offset=offset,
                )
            )

        snap = snapshot.snap
        if snap is None:
            return StructuredResult(
                TraceOutput(
                    status="unavailable",
                    message="Repository has no live code graph snapshot loaded yet.",
                    snapshot=snapshot.snapshot_info,
                    mode=arguments.mode,
                    direction=arguments.direction,
                    start=arguments.start,
                )
            )
        start_ids = trace_queries.resolve_call_starts(snap.loaded_graph, arguments.start)
        if not start_ids:
            return StructuredResult(
                TraceOutput(
                    status="not_found",
                    message=f"Code graph has no node matching {arguments.start!r}.",
                    snapshot=snapshot.snapshot_info,
                    mode=arguments.mode,
                    direction=arguments.direction,
                    start=arguments.start,
                )
            )
        walked = await trace_queries.call_walk(
            ports,
            arguments.repository,
            start_ids=start_ids,
            direction=arguments.mode,
            max_depth=arguments.depth,
            min_confidence=arguments.min_confidence,
            loaded_graph=snap.loaded_graph,
            published=published,
        )
        assert walked is not None
        nodes = [
            TraceNodeItem(
                id=n.id,
                kind=n.kind,
                label=n.label,
                detail=f"depth={n.depth}",
                path=n.file,
                line=n.line,
                owning_parts=list(n.parts),
            )
            for n in walked.nodes
        ]
        edges = [
            TraceEdgeItem(
                source=e.source_id,
                target=e.target_id,
                relation=e.relation,
                direction=e.direction,
                confidence=e.confidence,
                confidence_score=e.confidence_score,
                source_location=e.source_location,
            )
            for e in walked.edges
        ]
        return StructuredResult(
            _paginate_trace_output(
                arguments=arguments,
                snapshot_info=snapshot.snapshot_info,
                nodes=nodes,
                edges=edges,
                p_hash=p_hash,
                index_version=snapshot.index_version,
                model_commit=snapshot.model_commit,
                offset=offset,
                ambiguous_edges_hidden=walked.ambiguous_edges_hidden,
                depth_capped=walked.depth_capped,
                upstream_truncated=walked.truncated,
                upstream_omitted=walked.omitted_count,
            )
        )

    async def check_conformance(
        self, _caller: Caller, arguments: CheckConformanceArguments
    ) -> StructuredResult:
        report = await conformance_service.check_conformance(
            self._ports(),
            arguments.repository,
            paths=arguments.paths,
        )
        return StructuredResult(report)

    async def validate_model(
        self, _caller: Caller, arguments: ValidateModelArguments
    ) -> StructuredResult:
        report = await conformance_service.validate_model(
            self._ports(),
            arguments.documents,
        )
        return StructuredResult(report)

    async def check_spec(self, _caller: Caller, arguments: CheckSpecArguments) -> StructuredResult:
        report = await conformance_service.check_spec(
            self._ports(),
            arguments.files,
            arguments.module,
            arguments.config,
            timeout_s=arguments.timeout_s,
        )
        return StructuredResult(report)


def _resolve_cursor_offset(
    cursor: str | None,
    *,
    repository: str,
    tool: str,
    p_hash: str,
    snapshot: PinnedSnapshot,
) -> int | None:
    if cursor is None:
        return 0
    resolved_offset, expired = validate_cursor(
        cursor,
        repository=repository,
        tool=tool,
        params_hash=p_hash,
        index_version=snapshot.index_version,
        model_commit=snapshot.model_commit,
    )
    if expired or resolved_offset is None:
        return None
    return resolved_offset


def _code_match_tier(node: GraphNode, needle: str) -> int:
    name = node.label.removeprefix(".").removesuffix("()").casefold()
    if name == needle or node.id.casefold() == needle:
        return 0
    if name.startswith(needle):
        return 1
    return 2


def _search_model_items(
    facts: ModelFacts, text: str, kinds_set: set[str] | None
) -> list[tuple[tuple[int, int, str, str], CandidateItem]]:
    needle = text.strip().casefold()
    if not needle:
        return []
    out: list[tuple[tuple[int, int, str, str], CandidateItem]] = []
    for el in facts.elements:
        if kinds_set is not None and el.kind not in kinds_set:
            continue
        short = short_name(el.qualified_name)
        q_cf = el.qualified_name.casefold()
        s_cf = short.casefold()
        d_cf = (el.doc or "").casefold()
        if s_cf == needle or q_cf == needle:
            tier = 0
        elif s_cf.startswith(needle) or q_cf.startswith(needle):
            tier = 1
        elif needle in s_cf or needle in q_cf:
            tier = 2
        elif needle in d_cf:
            tier = 3
        else:
            continue
        out.append(
            (
                (tier, len(el.qualified_name), el.qualified_name, el.qualified_name),
                CandidateItem(
                    domain="model",
                    kind=el.kind,
                    id=el.qualified_name,
                    label=short,
                    path=el.document,
                    qualified_name=el.qualified_name,
                ),
            )
        )
    if kinds_set is None or "spec" in kinds_set:
        for mark in facts.specifications:
            m_cf = mark.module.casefold()
            if needle not in m_cf:
                continue
            tier = 0 if m_cf == needle else 1 if m_cf.startswith(needle) else 2
            spec_id = f"spec:{mark.module}"
            out.append(
                (
                    (tier, len(spec_id), spec_id, spec_id),
                    CandidateItem(
                        domain="model",
                        kind="spec",
                        id=spec_id,
                        label=mark.module,
                        path=mark.path,
                        qualified_name=spec_id,
                    ),
                )
            )
    return out


def _to_call_neighbors(neighbors: Sequence[CodeNeighbor]) -> list[CallNeighbor]:
    return [
        CallNeighbor(
            id=n.node_id,
            label=n.label,
            kind=n.kind,
            path=n.file,
            line=n.line,
            relation=n.relation,
            confidence=n.confidence,
            confidence_score=n.confidence_score,
            source_location=n.source_location,
        )
        for n in neighbors
    ]


def _to_symbol_tie_items(
    ties: Sequence[DirectSymbolTie],
    doc_map: Mapping[str, str],
    spec_doc_map: Mapping[str, str],
    *,
    fallback_doc: str | None = None,
) -> list[SymbolTieItem]:
    return [
        SymbolTieItem(
            tie_kind=t.tie_kind,
            element=t.owner,
            document=doc_map.get(t.owner) or spec_doc_map.get(t.owner) or fallback_doc,
            path=t.path or None,
            symbol=t.symbol or None,
            line=t.line,
            quote=t.quote,
            match=t.match,
            reason=t.reason,
        )
        for t in ties
    ]


def _to_specification_refs(specs: Sequence[LinkedSpecification]) -> list[SpecificationRef]:
    return [
        SpecificationRef(module=s.module, path=s.path, about=list(s.about), document=s.document)
        for s in specs
    ]


def _to_verdict_items(verdicts: Sequence[LinkedVerdict]) -> list[VerdictItem]:
    return [
        VerdictItem(
            part=v.part,
            module=v.module,
            config=v.config,
            scenario=v.scenario,
            property=v.property,
            result=v.result,
            states=v.states,
            assumptions=list(v.assumptions),
        )
        for v in verdicts
    ]


def _build_inspect_code_output(
    *,
    arguments: InspectCodeArguments,
    snapshot_info: SnapshotInfo,
    proj: CodeProjection,
    published: PublishedModel | None,
    facts: ModelFacts | None,
    frozen: FrozenIndex | None,
    p_hash: str,
    index_version: str | None,
    model_commit: str | None,
    offset: int,
) -> InspectCodeOutput:
    if proj.status == "not_found":
        return InspectCodeOutput(
            status="not_found",
            message=f"No code target matching {arguments.target!r} found.",
            snapshot=snapshot_info,
            target=arguments.target,
        )

    if proj.status == "ambiguous_candidates":
        all_candidates = [
            CandidateItem(
                domain="code",
                kind=c.kind,
                id=c.node_id,
                label=c.label,
                path=c.file,
                line=c.line,
            )
            for c in proj.candidates
        ]
        page = paginate_items(
            all_candidates,
            offset=offset,
            max_rows=STRUCTURED_MAX_ROWS,
            max_bytes=STRUCTURED_MAX_BYTES,
            serialize=lambda item: item.model_dump_json(),
        )
        next_cursor = _next_cursor(
            repository=arguments.repository,
            tool="inspect_code",
            p_hash=p_hash,
            index_version=index_version,
            model_commit=model_commit,
            next_offset=page.next_offset,
        )
        return InspectCodeOutput(
            status="ambiguous_candidates",
            message=(
                f"Multiple code targets match {arguments.target!r}. {UNTRUSTED_PROVENANCE_NOTE}"
            ),
            snapshot=snapshot_info,
            coverage=CoverageInfo(
                total_relation=page.total_relation,
                truncated=page.truncated,
                omitted_count=page.omitted_count,
                ambiguous_edges_hidden=proj.ambiguous_edges_hidden,
                next_cursor=next_cursor,
            ),
            untrusted_repo_text=True,
            candidates=list(page.items),
            target=arguments.target,
        )

    node = proj.live_node or proj.frozen_node
    location = (
        CodeLocation(
            path=node.file,
            line=node.line,
            kind=node.kind,
            language=None,
        )
        if node is not None
        else None
    )

    doc_map = {e.qualified_name: e.document for e in facts.elements} if facts is not None else {}
    spec_doc_map = {m.module: m.document for m in facts.specifications} if facts is not None else {}

    callers_all = _to_call_neighbors(proj.callers)
    callees_all = _to_call_neighbors(proj.callees)
    ties_all = _to_symbol_tie_items(proj.direct_symbol_ties, doc_map, spec_doc_map)
    owners_all = [
        ModelElementRef(
            qualified_name=o.qualified_name,
            kind=o.kind,
            document=o.document,
            realizations=list(o.matched_patterns),
        )
        for o in proj.file_realization_owners
    ]
    actions_all = [
        ModelElementRef(qualified_name=a.qualified_name, kind=a.kind, document=a.document)
        for a in proj.actions
    ]
    reqs_all = [
        ModelElementRef(
            qualified_name=r.qualified_name, kind=r.kind, document=r.document, doc=r.doc
        )
        for r in proj.requirements
    ]
    cases_all = [
        ModelElementRef(
            qualified_name=c.qualified_name, kind="verification def", document=c.document
        )
        for c in proj.verification_cases
    ]
    specs_all = _to_specification_refs(proj.specifications)
    verdicts_all = _to_verdict_items(proj.verdicts)

    source_lines_all: list[SourceLine] = []
    if not arguments.include_source:
        source_status_val: SourceStatus = "not_requested"
    elif proj.source_excerpt is None:
        source_status_val = "unavailable"
    else:
        source_status_val = source_status(proj.source_excerpt.status)
        source_lines_all = excerpt_source_lines(
            proj.source_excerpt.text, proj.source_excerpt.start_line
        )

    packed: list[tuple[str, BaseModel]] = [
        *[("tie", item) for item in ties_all],
        *[("owner", item) for item in owners_all],
        *[("caller", item) for item in callers_all],
        *[("callee", item) for item in callees_all],
        *[("action", item) for item in actions_all],
        *[("req", item) for item in reqs_all],
        *[("case", item) for item in cases_all],
        *[("spec", item) for item in specs_all],
        *[("verdict", item) for item in verdicts_all],
        *[("source_line", item) for item in source_lines_all],
    ]
    page = paginate_items(
        packed,
        offset=offset,
        max_rows=STRUCTURED_MAX_ROWS,
        max_bytes=STRUCTURED_MAX_BYTES,
        serialize=lambda entry: entry[1].model_dump_json(),
    )
    next_cursor = _next_cursor(
        repository=arguments.repository,
        tool="inspect_code",
        p_hash=p_hash,
        index_version=index_version,
        model_commit=model_commit,
        next_offset=page.next_offset,
    )

    model_graph_status: ModelGraphStatus
    if published is None:
        model_graph_status = "no_model"
    elif frozen is None or proj.model_graph_status == "unavailable":
        model_graph_status = "unavailable"
    elif snapshot_info.stale:
        model_graph_status = "stale"
    else:
        model_graph_status = "ok"

    notes: list[str] = [UNTRUSTED_PROVENANCE_NOTE]
    if model_graph_status == "unavailable":
        notes.append("Model frozen code graph is unavailable for this run.")
    if source_status_val in ("source_changed", "source_unavailable"):
        notes.append(f"Source verification status: {source_status_val}.")

    return InspectCodeOutput(
        status="ok",
        message=" ".join(notes),
        snapshot=snapshot_info,
        coverage=CoverageInfo(
            total_relation=page.total_relation,
            truncated=page.truncated,
            omitted_count=page.omitted_count,
            ambiguous_edges_hidden=proj.ambiguous_edges_hidden,
            next_cursor=next_cursor,
        ),
        untrusted_repo_text=True,
        target=arguments.target,
        location=location,
        source=SourceExcerpt(
            status=source_status_val,
            lines=[cast(SourceLine, item) for kind, item in page.items if kind == "source_line"],
        ),
        live_call_graph=(
            LiveCallGraph(
                snapshot_index_version=proj.live_version,
                callers=[cast(CallNeighbor, item) for kind, item in page.items if kind == "caller"],
                callees=[cast(CallNeighbor, item) for kind, item in page.items if kind == "callee"],
            )
            if proj.live_version is not None
            else None
        ),
        model_ties=CodeModelTies(
            snapshot_model_version=model_commit,
            model_graph_status=model_graph_status,
            direct_symbol_ties=[
                cast(SymbolTieItem, item) for kind, item in page.items if kind == "tie"
            ],
            file_realization_owners=[
                cast(ModelElementRef, item) for kind, item in page.items if kind == "owner"
            ],
            actions=[cast(ModelElementRef, item) for kind, item in page.items if kind == "action"],
            requirements=[
                cast(ModelElementRef, item) for kind, item in page.items if kind == "req"
            ],
            verification_cases=[
                cast(ModelElementRef, item) for kind, item in page.items if kind == "case"
            ],
            specifications=[
                cast(SpecificationRef, item) for kind, item in page.items if kind == "spec"
            ],
            verdicts=[cast(VerdictItem, item) for kind, item in page.items if kind == "verdict"],
        ),
    )


def _build_inspect_model_output(
    *,
    arguments: InspectModelArguments,
    snapshot_info: SnapshotInfo,
    proj: ModelProjection,
    facts: ModelFacts,
    frozen: FrozenIndex | None,
    p_hash: str,
    index_version: str | None,
    model_commit: str | None,
    offset: int,
) -> InspectModelOutput:
    if proj.status == "not_found":
        return InspectModelOutput(
            status="not_found",
            message=f"No model element matching {arguments.element!r} found.",
            snapshot=snapshot_info,
            element=arguments.element,
        )

    if proj.status == "ambiguous_candidates":
        all_candidates = [
            CandidateItem(
                domain="model",
                kind=c.kind,
                id=c.qualified_name,
                label=short_name(c.qualified_name),
                path=c.document,
                qualified_name=c.qualified_name,
            )
            for c in proj.candidates
        ]
        page = paginate_items(
            all_candidates,
            offset=offset,
            max_rows=STRUCTURED_MAX_ROWS,
            max_bytes=STRUCTURED_MAX_BYTES,
            serialize=lambda item: item.model_dump_json(),
        )
        next_cursor = _next_cursor(
            repository=arguments.repository,
            tool="inspect_model",
            p_hash=p_hash,
            index_version=index_version,
            model_commit=model_commit,
            next_offset=page.next_offset,
        )
        return InspectModelOutput(
            status="ambiguous_candidates",
            message=f"Multiple model elements match {arguments.element!r}.",
            snapshot=snapshot_info,
            coverage=CoverageInfo(
                total_relation=page.total_relation,
                truncated=page.truncated,
                omitted_count=page.omitted_count,
                next_cursor=next_cursor,
            ),
            candidates=list(page.items),
            element=arguments.element,
        )

    assert proj.element is not None
    qname = proj.element.qualified_name
    usage_or_def: Literal["usage", "definition", "other"] = (
        "other"
        if proj.element.kind == "spec"
        else ("definition" if proj.is_definition else "usage")
    )

    ports_by_name: dict[str, ModelPortItem] = {}
    for p in proj.owned_ports:
        ports_by_name[p.port] = ModelPortItem(
            name=short_name(p.port),
            qualified_name=p.port,
            definition=p.definition,
            conjugated=p.conjugated,
        )
    if proj.port_typing is not None and proj.port_typing.port not in ports_by_name:
        pt = proj.port_typing
        ports_by_name[pt.port] = ModelPortItem(
            name=short_name(pt.port),
            qualified_name=pt.port,
            definition=pt.definition,
            conjugated=pt.conjugated,
        )
    ports_all = list(ports_by_name.values())
    relations_all = _model_relations_for(qname, facts, proj)

    in_graph_files = set(proj.realizations.code_files) | set(proj.realizations.test_files)
    realizing_all = [
        RealizingFileItem(
            path=path,
            pattern=_first_matching_pattern(proj.realizations.patterns, path),
            in_frozen_graph=path in in_graph_files,
        )
        for path in proj.realizations.all_files
    ]
    realizing_status: ModelGraphStatus = (
        "unavailable"
        if proj.realizations.status == "unavailable"
        else ("stale" if snapshot_info.stale else "ok")
    )

    doc_map = {e.qualified_name: e.document for e in facts.elements}
    spec_doc_map = {m.module: m.document for m in facts.specifications}
    ties_all = _to_symbol_tie_items(
        proj.symbol_ties, doc_map, spec_doc_map, fallback_doc=proj.element.document
    )

    own_modules = {s.module for s in proj.specifications}
    if proj.element.module:
        own_modules.add(proj.element.module)
    crossings_all = [
        ModelCrossingItem(
            kind=c.relation,
            other=(
                c.receiver
                if c.sender.removeprefix("spec:").split(".", 1)[0] in own_modules
                else c.sender
            ),
            direction=(
                "out" if c.sender.removeprefix("spec:").split(".", 1)[0] in own_modules else "in"
            ),
            joining=c.joining,
            reason=c.reason,
        )
        for c in proj.crossings
    ]
    specs_all = _to_specification_refs(proj.specifications)
    verdicts_all = _to_verdict_items(proj.verdicts)
    findings_all = _model_findings_items(proj.findings)

    excerpts_all: list[FileExcerpt] = []
    if not arguments.include_source:
        source_status_val: SourceStatus = "not_requested"
    else:
        for ex in proj.source_excerpts:
            ex_status = source_status(ex.status)
            excerpts_all.append(
                FileExcerpt(
                    path=ex.path,
                    status=ex_status,
                    start_line=ex.start_line,
                    lines=excerpt_source_lines(ex.text, ex.start_line),
                )
            )
        statuses = {ex.status for ex in excerpts_all}
        if "source_changed" in statuses:
            source_status_val = "source_changed"
        elif "source_unavailable" in statuses:
            source_status_val = "source_unavailable"
        elif excerpts_all:
            source_status_val = "ok"
        else:
            source_status_val = "ok" if frozen is not None else "unavailable"

    packed: list[tuple[str, BaseModel]] = [
        *[("port", item) for item in ports_all],
        *[("relation", item) for item in relations_all],
        *[("realizing_file", item) for item in realizing_all],
        *[("tie", item) for item in ties_all],
        *[("crossing", item) for item in crossings_all],
        *[("spec", item) for item in specs_all],
        *[("verdict", item) for item in verdicts_all],
        *[("finding", item) for item in findings_all],
        *[("excerpt", item) for item in excerpts_all],
    ]
    page = paginate_items(
        packed,
        offset=offset,
        max_rows=STRUCTURED_MAX_ROWS,
        max_bytes=STRUCTURED_MAX_BYTES,
        serialize=lambda entry: entry[1].model_dump_json(),
    )
    next_cursor = _next_cursor(
        repository=arguments.repository,
        tool="inspect_model",
        p_hash=p_hash,
        index_version=index_version,
        model_commit=model_commit,
        next_offset=page.next_offset,
    )

    has_repo_text = bool(
        realizing_all
        or any(t.path or t.symbol or t.quote for t in ties_all)
        or any(ex.lines for ex in excerpts_all)
    )
    notes: list[str] = []
    if proj.trace_status == "not_yet_published":
        notes.append("trace_status=not_yet_published (no specification trace published yet).")
    if realizing_status == "unavailable":
        notes.append("Realizing files unavailable (no frozen index for this run).")
    if source_status_val in ("source_changed", "source_unavailable"):
        notes.append(f"Source verification status: {source_status_val}.")
    if has_repo_text:
        notes.append(UNTRUSTED_PROVENANCE_NOTE)

    return InspectModelOutput(
        status="ok",
        message=" ".join(notes) if notes else None,
        snapshot=snapshot_info,
        coverage=CoverageInfo(
            total_relation=page.total_relation,
            truncated=page.truncated,
            omitted_count=page.omitted_count,
            next_cursor=next_cursor,
        ),
        untrusted_repo_text=has_repo_text,
        element=qname,
        kind=proj.element.kind,
        usage_or_def=usage_or_def,
        document=proj.element.document or None,
        ports=[cast(ModelPortItem, item) for kind, item in page.items if kind == "port"],
        relations=[
            cast(ModelRelationItem, item) for kind, item in page.items if kind == "relation"
        ],
        realizing_files=RealizingFilesInfo(
            status=realizing_status,
            files=[
                cast(RealizingFileItem, item)
                for kind, item in page.items
                if kind == "realizing_file"
            ],
        ),
        symbol_ties=[cast(SymbolTieItem, item) for kind, item in page.items if kind == "tie"],
        crossings=[
            cast(ModelCrossingItem, item) for kind, item in page.items if kind == "crossing"
        ],
        specifications=[
            cast(SpecificationRef, item) for kind, item in page.items if kind == "spec"
        ],
        verdicts=[cast(VerdictItem, item) for kind, item in page.items if kind == "verdict"],
        findings=[cast(ModelFindingItem, item) for kind, item in page.items if kind == "finding"],
        source=ModelSourceExcerpts(
            status=source_status_val,
            excerpts=[cast(FileExcerpt, item) for kind, item in page.items if kind == "excerpt"],
        ),
    )


def _model_relations_for(
    qname: str, facts: ModelFacts, proj: ModelProjection
) -> list[ModelRelationItem]:
    items: list[ModelRelationItem] = []
    for sat in facts.satisfactions:
        if qname in {sat.by, sat.requirement, sat.owner}:
            items.append(
                ModelRelationItem(
                    relation="satisfies", source=sat.by, target=sat.requirement, detail=sat.owner
                )
            )
    for case in facts.cases:
        if qname == case.qualified_name or qname == case.subject or qname in case.verifies:
            for req in case.verifies:
                items.append(
                    ModelRelationItem(
                        relation="verifies",
                        source=case.qualified_name,
                        target=req,
                        detail=case.subject,
                    )
                )
    for perf in facts.performs:
        if qname in {perf.performer, perf.action, perf.name}:
            items.append(
                ModelRelationItem(
                    relation="performs",
                    source=perf.performer,
                    target=perf.action or perf.name,
                    detail=perf.name,
                )
            )
    for usage, definition in facts.references:
        if qname in {usage, definition}:
            items.append(ModelRelationItem(relation="typed_by", source=usage, target=definition))
    for joining in proj.joinings:
        items.append(
            ModelRelationItem(
                relation=joining.kind,
                source=joining.ends[0] or joining.ports[0] or joining.owner,
                target=joining.ends[1] or joining.ports[1] or joining.owner,
                detail=joining.not_in_graph,
            )
        )
    return sorted(
        set_of_relations(items),
        key=lambda r: (r.relation, r.source, r.target, r.detail or ""),
    )


def set_of_relations(items: Sequence[ModelRelationItem]) -> list[ModelRelationItem]:
    seen: set[tuple[str, str, str, str | None]] = set()
    unique: list[ModelRelationItem] = []
    for item in items:
        key = (item.relation, item.source, item.target, item.detail)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _first_matching_pattern(patterns: Sequence[str], path: str) -> str | None:
    for pattern in patterns:
        try:
            if matched(pattern, [path]):
                return pattern
        except PatternError:
            continue
    return None


def _model_findings_items(report: ModelFindingsReport | None) -> list[ModelFindingItem]:
    if report is None:
        return []
    f = report.findings
    items: list[ModelFindingItem] = []
    for name in f.unsatisfied:
        items.append(ModelFindingItem(category="unsatisfied", summary=name))
    for name in f.unverified:
        items.append(ModelFindingItem(category="unverified", summary=name))
    for name in f.verifying_nothing:
        items.append(ModelFindingItem(category="verifying_nothing", summary=name))
    for name in f.unreached:
        items.append(ModelFindingItem(category="unreached", summary=name))
    for v in f.violated:
        items.append(
            ModelFindingItem(
                category="violated",
                summary=f"{v.part} {v.property} ({v.scenario})",
                detail=f"requirement={v.requirement}; actions={', '.join(v.actions) or 'none'}",
            )
        )
    for u in f.unchecked:
        items.append(
            ModelFindingItem(category="unchecked", summary=f"{u.part} {u.property} ({u.scenario})")
        )
    for ns in f.not_specified:
        items.append(ModelFindingItem(category="not_specified", summary=ns.leaf, detail=ns.reason))
    for name in f.unstated_requirements:
        items.append(ModelFindingItem(category="unstated_requirements", summary=name))
    for entry in f.unseen:
        items.append(ModelFindingItem(category="unseen", summary=entry))
    for entry in f.not_expressible:
        items.append(ModelFindingItem(category="not_expressible", summary=entry))
    for ex in f.exits_not_modelled:
        items.append(
            ModelFindingItem(
                category="exits_not_modelled",
                summary=f"{ex.module}: {ex.path}#{ex.symbol}",
                detail=ex.reason,
            )
        )
    for entry in f.ways_in_untied:
        items.append(ModelFindingItem(category="ways_in_untied", summary=entry))
    for entry in f.unobserved:
        items.append(ModelFindingItem(category="unobserved", summary=entry))
    for entry in f.open_obligations:
        items.append(ModelFindingItem(category="open_obligations", summary=entry))
    for part, reason in f.not_kept:
        items.append(ModelFindingItem(category="not_kept", summary=part, detail=reason))
    for cat, _ in FINDING_LABELS:
        st: FindingStatus = report.status(cat)
        if st != "computed":
            items.append(
                ModelFindingItem(
                    category=cat,
                    summary=st,
                    detail=f"{cat} could not be computed ({st}).",
                )
            )
    return items


def _paginate_trace_output(
    *,
    arguments: TraceArguments,
    snapshot_info: SnapshotInfo,
    nodes: Sequence[TraceNodeItem],
    edges: Sequence[TraceEdgeItem],
    p_hash: str,
    index_version: str | None,
    model_commit: str | None,
    offset: int,
    ambiguous_edges_hidden: int = 0,
    depth_capped: bool = False,
    upstream_truncated: bool = False,
    upstream_omitted: int = 0,
) -> TraceOutput:
    packed: list[tuple[str, BaseModel]] = [
        *[("node", item) for item in nodes],
        *[("edge", item) for item in edges],
    ]
    page = paginate_items(
        packed,
        offset=offset,
        max_rows=STRUCTURED_MAX_ROWS,
        max_bytes=STRUCTURED_MAX_BYTES,
        serialize=lambda entry: entry[1].model_dump_json(),
        capped=upstream_truncated or depth_capped,
    )
    next_cursor = _next_cursor(
        repository=arguments.repository,
        tool="trace",
        p_hash=p_hash,
        index_version=index_version,
        model_commit=model_commit,
        next_offset=page.next_offset,
    )
    page_nodes = [cast(TraceNodeItem, item) for kind, item in page.items if kind == "node"]
    page_edges = [cast(TraceEdgeItem, item) for kind, item in page.items if kind == "edge"]
    has_repo_text = any(
        n.path is not None or n.kind in ("code", "relation") for n in page_nodes
    ) or any(e.source_location is not None for e in page_edges)
    return TraceOutput(
        status="ok",
        message=UNTRUSTED_PROVENANCE_NOTE if has_repo_text else None,
        snapshot=snapshot_info,
        coverage=CoverageInfo(
            total_relation=page.total_relation,
            truncated=page.truncated or upstream_truncated,
            omitted_count=page.omitted_count + upstream_omitted,
            ambiguous_edges_hidden=ambiguous_edges_hidden,
            depth_capped=depth_capped,
            next_cursor=next_cursor,
        ),
        untrusted_repo_text=has_repo_text,
        mode=arguments.mode,
        direction=arguments.direction,
        start=arguments.start,
        nodes=page_nodes,
        edges=page_edges,
    )


def _next_cursor(
    *,
    repository: str,
    tool: str,
    p_hash: str,
    index_version: str | None,
    model_commit: str | None,
    next_offset: int | None,
) -> str | None:
    if next_offset is None:
        return None
    return encode_cursor(
        CursorPayload(
            repository=repository,
            tool=tool,
            params_hash=p_hash,
            index_version=index_version,
            model_commit=model_commit,
            offset=next_offset,
        )
    )


def query_model_tools(ports: Callable[[], AppPorts]) -> tuple[Tool, ...]:
    """Build the 7 structured model tools for the user's coding agent."""
    tools = _QueryModelTools(ports)
    return (
        make_model_tool(
            "search",
            SearchArguments,
            "Search code graph symbols/files and SysML model elements (`both`, `code`, or `model`) "
            "with kind filtering and snapshot-bound cursor pagination.",
            tools.search,
            output_model=SearchOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "inspect_code",
            InspectCodeArguments,
            "Inspect a code target (`<path>`, `<path>#<symbol>`, symbol name, or node id): live "
            "call neighbors separated from frozen-graph model ties, realization owners, actions, "
            "requirements, verification cases, TLA+ specs, verdicts, and verified source.",
            tools.inspect_code,
            output_model=InspectCodeOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "inspect_model",
            InspectModelArguments,
            "Inspect a SysML element, conjugated port `~P`, requirement, or "
            "`spec:<Module>.<name>`: ports, relations, realizing files, symbol ties, crossings, "
            "specifications, verdicts, findings, and verified source excerpts.",
            tools.inspect_model,
            output_model=InspectModelOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "trace",
            TraceArguments,
            "Walk traceability across requirements, TLA+ specifications, model elements, and "
            "code, or walk bounded live callers/callees from a code target.",
            tools.trace,
            output_model=TraceOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "check_conformance",
            CheckConformanceArguments,
            "Check whether working-tree code conforms to the repository's published model, "
            "optionally filtered by `paths`, returning explicit ledger statuses, findings, "
            "and impacted requirements, cases, and specs.",
            tools.check_conformance,
            output_model=ConformanceReportOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "validate_model",
            ValidateModelArguments,
            "Statelessly validate in-memory draft SysML `documents` (without repository state) "
            "using OpenSysML and MAGE's structural/form rules, skipping repository file-existence "
            "and tie checks.",
            tools.validate_model,
            output_model=ModelValidationReportOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
        make_model_tool(
            "check_spec",
            CheckSpecArguments,
            "Statelessly parse and model-check in-memory TLA+ `files` (`module`, `config`, "
            "bounded `timeout_s` 1..120) with SANY and TLC, returning SANY diagnostics, verdicts, "
            "and counterexample traces.",
            tools.check_spec,
            output_model=SpecCheckReportOutput,
            annotations=READ_ONLY_ANNOTATIONS,
        ),
    )
