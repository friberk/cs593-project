"""Unit tests for `$ref`-free MCP output schemas and snapshot-bound cursor pagination."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest
from mage_infra.agents.schemas import inlined
from mage_infra.mcp.cursors import (
    CursorPayload,
    decode_cursor,
    encode_cursor,
    paginate_items,
    params_hash,
    validate_cursor,
)
from mage_infra.mcp.schemas import (
    CallNeighbor,
    CandidateItem,
    CodeLocation,
    CodeModelTies,
    ConformanceFindingItem,
    ConformanceLedgerItem,
    ConformanceReportOutput,
    CoverageInfo,
    DraftApproveOutput,
    DraftCheckOutput,
    DraftDiffOutput,
    DraftOpenOutput,
    DraftReconcileOutput,
    DraftScopePayload,
    DraftSpecReportItem,
    ElementDeltaPayload,
    FileExcerpt,
    InspectCodeOutput,
    InspectModelOutput,
    LiveCallGraph,
    ModelCrossingItem,
    ModelElementRef,
    ModelFindingItem,
    ModelPortItem,
    ModelProblemPayload,
    ModelRelationItem,
    ModelSourceExcerpts,
    ModelValidationReportOutput,
    OutputModel,
    PlannedDeltaPayload,
    PlannedItemPayload,
    RealizingFileItem,
    RealizingFilesInfo,
    SearchOutput,
    SnapshotInfo,
    SourceExcerpt,
    SourceLine,
    SpecCheckReportOutput,
    SpecificationRef,
    SpecProblemPayload,
    SpecVerdictPayload,
    SymbolTieItem,
    TlaPropertyDeltaPayload,
    TraceEdgeItem,
    TraceNodeItem,
    TraceOutput,
    TraceStepPayload,
    VerdictItem,
)

ALL_OUTPUT_MODELS: tuple[type[OutputModel], ...] = (
    SnapshotInfo,
    CoverageInfo,
    CandidateItem,
    CodeLocation,
    SourceLine,
    SourceExcerpt,
    CallNeighbor,
    LiveCallGraph,
    SymbolTieItem,
    ModelElementRef,
    SpecificationRef,
    VerdictItem,
    CodeModelTies,
    ModelPortItem,
    ModelRelationItem,
    RealizingFileItem,
    RealizingFilesInfo,
    ModelCrossingItem,
    ModelFindingItem,
    FileExcerpt,
    ModelSourceExcerpts,
    TraceNodeItem,
    TraceEdgeItem,
    SearchOutput,
    InspectCodeOutput,
    InspectModelOutput,
    TraceOutput,
    ConformanceLedgerItem,
    ConformanceFindingItem,
    ConformanceReportOutput,
    ModelProblemPayload,
    ModelValidationReportOutput,
    SpecProblemPayload,
    TraceStepPayload,
    SpecVerdictPayload,
    SpecCheckReportOutput,
    DraftScopePayload,
    DraftSpecReportItem,
    DraftOpenOutput,
    DraftCheckOutput,
    ElementDeltaPayload,
    TlaPropertyDeltaPayload,
    PlannedItemPayload,
    PlannedDeltaPayload,
    DraftDiffOutput,
    DraftApproveOutput,
    DraftReconcileOutput,
)

TOOL_OUTPUT_MODELS: tuple[type[OutputModel], ...] = (
    SearchOutput,
    InspectCodeOutput,
    InspectModelOutput,
    TraceOutput,
)


@pytest.mark.parametrize("model_cls", ALL_OUTPUT_MODELS, ids=lambda cls: cls.__name__)
def test_every_output_schema_inlines_to_object_rooted_schema_without_refs_or_top_level_anyof(
    model_cls: type[OutputModel],
) -> None:
    schema = inlined(model_cls.model_json_schema())
    dumped = json.dumps(schema)

    assert schema.get("type") == "object"
    assert "anyOf" not in schema
    assert "$ref" not in dumped
    assert "$defs" not in dumped


@pytest.mark.parametrize("model_cls", ALL_OUTPUT_MODELS, ids=lambda cls: cls.__name__)
def test_every_output_model_ignores_unknown_fields_for_bridge_forward_compatibility(
    model_cls: type[OutputModel],
) -> None:
    assert model_cls.model_config.get("extra") in ("ignore", "allow")
    assert model_cls.model_config.get("extra") != "forbid"


def test_tool_outputs_accept_future_extra_fields_on_envelope_and_nested_models() -> None:
    payload = {
        "status": "ok",
        "message": "found",
        "future_envelope_field": "forward-compatible",
        "snapshot": {
            "repository": "repo-1",
            "index_version": "idx-1",
            "model_version": "mod-1",
            "future_snapshot_field": 42,
        },
        "coverage": {
            "total_relation": "eq",
            "truncated": False,
            "omitted_count": 0,
            "future_coverage_field": True,
        },
        "untrusted_repo_text": True,
        "candidates": [
            {
                "domain": "code",
                "kind": "function",
                "id": "fn:pay",
                "label": "pay",
                "future_candidate_field": "extra",
            }
        ],
        "items": [
            {
                "domain": "code",
                "kind": "function",
                "id": "fn:pay",
                "label": "pay",
                "path": "services/payments.py",
                "line": 12,
            }
        ],
    }

    parsed = SearchOutput.model_validate(payload)
    assert parsed.status == "ok"
    assert parsed.snapshot.repository == "repo-1"
    assert parsed.untrusted_repo_text is True
    assert len(parsed.items) == 1


@pytest.mark.parametrize("model_cls", TOOL_OUTPUT_MODELS, ids=lambda cls: cls.__name__)
def test_all_four_tool_outputs_share_common_envelope_fields(
    model_cls: type[OutputModel],
) -> None:
    fields = set(model_cls.model_fields)
    assert {
        "status",
        "message",
        "snapshot",
        "coverage",
        "untrusted_repo_text",
        "candidates",
    }.issubset(fields)


def test_all_query_status_values_validate_on_tool_outputs() -> None:
    statuses = (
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
    )
    snap = SnapshotInfo(repository="repo-1")
    for status in statuses:
        out = SearchOutput(status=status, snapshot=snap)
        assert out.status == status


def test_inspect_code_output_round_trips_structured_ties_and_call_graph() -> None:
    out = InspectCodeOutput(
        status="ok",
        snapshot=SnapshotInfo(
            repository="repo-1",
            index_version="v2",
            model_version="m1",
            model_pass="verdicts",
            model_run_id="run-1",
            code_version="v1",
            stale=True,
        ),
        untrusted_repo_text=True,
        target="services/payments.py#charge",
        location=CodeLocation(
            path="services/payments.py",
            line=10,
            kind="function",
            language="python",
        ),
        source=SourceExcerpt(
            status="ok",
            lines=[SourceLine(line=10, text="def charge():")],
        ),
        live_call_graph=LiveCallGraph(
            snapshot_index_version="v2",
            callers=[
                CallNeighbor(
                    id="n1",
                    label="checkout",
                    kind="function",
                    path="services/checkout.py",
                    line=4,
                    relation="calls",
                    confidence="EXTRACTED",
                    confidence_score=1.0,
                    source_location="services/checkout.py:4",
                )
            ],
            callees=[],
        ),
        model_ties=CodeModelTies(
            snapshot_model_version="m1",
            model_graph_status="stale",
            direct_symbol_ties=[
                SymbolTieItem(
                    tie_kind="way_in",
                    element="Shop::Payments::Charge",
                    document="/Shop/Payments.sysml",
                    path="services/payments.py",
                    symbol="charge",
                    line=10,
                )
            ],
            file_realization_owners=[
                ModelElementRef(
                    qualified_name="Shop::Payments",
                    kind="part def",
                    document="/Shop/Payments.sysml",
                    realizations=["services/payments.py"],
                )
            ],
            actions=[ModelElementRef(qualified_name="Shop::Payments::Charge", kind="action def")],
            requirements=[ModelElementRef(qualified_name="Shop::Req1", kind="requirement def")],
            verification_cases=[
                ModelElementRef(qualified_name="Shop::PaymentsVerify", kind="verification def")
            ],
            specifications=[
                SpecificationRef(
                    module="Payments",
                    path="/Shop/Payments.tla",
                    about=["Shop::Payments"],
                )
            ],
            verdicts=[
                VerdictItem(
                    part="Shop::Payments",
                    module="Payments",
                    config="Payments.cfg",
                    scenario="base",
                    property="Safety",
                    result="holds",
                    states=42,
                )
            ],
        ),
    )

    dumped = out.model_dump(mode="json")
    restored = InspectCodeOutput.model_validate(dumped)
    assert restored == out


def test_inspect_model_output_round_trips_ports_crossings_and_source_ties() -> None:
    out = InspectModelOutput(
        status="ok",
        snapshot=SnapshotInfo(repository="repo-1", index_version="v1", model_version="m1"),
        element="Shop::Payments",
        kind="part def",
        usage_or_def="definition",
        document="/Shop/Payments.sysml",
        ports=[
            ModelPortItem(
                name="invoices",
                qualified_name="Shop::Payments::invoices",
                definition="Shop::Billing::InvoicePort",
                conjugated=True,
                direction="out",
            )
        ],
        relations=[
            ModelRelationItem(
                relation="satisfies",
                source="Shop::Payments",
                target="Shop::Requirements::R1",
            )
        ],
        realizing_files=RealizingFilesInfo(
            status="ok",
            files=[RealizingFileItem(path="services/payments.py", pattern="services/payments.py")],
        ),
        symbol_ties=[
            SymbolTieItem(
                tie_kind="source",
                element="Shop::Requirements::R1",
                path="docs/requirements.md",
                quote="Payments charges once.",
                match="exact",
            )
        ],
        crossings=[
            ModelCrossingItem(
                kind="crosses-symbol",
                other="Shop::Billing",
                direction="out",
                port="invoices",
                source_location="services/payments.py:18",
            )
        ],
        specifications=[SpecificationRef(module="Payments", path="/Shop/Payments.tla")],
        verdicts=[
            VerdictItem(
                part="Shop::Payments",
                module="Payments",
                config="Payments.cfg",
                scenario="base",
                property="Safety",
                result="holds",
                states=10,
            )
        ],
        findings=[ModelFindingItem(category="unverified", summary="Shop::Requirements::R1")],
        source=ModelSourceExcerpts(
            status="ok",
            excerpts=[
                FileExcerpt(
                    path="services/payments.py",
                    status="ok",
                    start_line=1,
                    lines=[SourceLine(line=1, text="# payments")],
                )
            ],
        ),
    )

    dumped = out.model_dump(mode="json")
    assert InspectModelOutput.model_validate(dumped) == out


def test_trace_output_round_trips_nodes_and_edges() -> None:
    out = TraceOutput(
        status="ok",
        snapshot=SnapshotInfo(repository="repo-1", index_version="v1", model_version="m1"),
        mode="callers",
        direction="up",
        start="services/billing.py#invoice",
        nodes=[
            TraceNodeItem(
                id="n1",
                kind="function",
                label="charge",
                path="services/payments.py",
                line=12,
                owning_parts=["Shop::Payments"],
            )
        ],
        edges=[
            TraceEdgeItem(
                source="n1",
                target="n2",
                relation="calls",
                direction="up",
                confidence="INFERRED",
                confidence_score=0.8,
                source_location="services/payments.py:15",
                owning_parts=["Shop::Payments"],
            )
        ],
    )

    dumped = out.model_dump(mode="json")
    assert TraceOutput.model_validate(dumped) == out


def test_cursor_encode_decode_round_trips_with_c1_prefix() -> None:
    payload = CursorPayload(
        repository="repo-1",
        tool="search",
        params_hash="abc123",
        index_version="idx-9",
        model_commit="deadbeef",
        offset=25,
    )

    token = encode_cursor(payload)
    assert token.startswith("c1.")
    assert "=" not in token
    assert decode_cursor(token) == payload


def test_decode_cursor_rejects_malformed_or_negative_tokens() -> None:
    import base64

    def _raw_token(obj: object) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return "c1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    assert decode_cursor("") is None
    assert decode_cursor("c2.abc") is None
    assert decode_cursor("c1.not!valid!b64") is None
    assert decode_cursor("c1.e30") is None  # "{}" missing required fields
    assert decode_cursor(_raw_token(["not", "a", "dict"])) is None
    assert (
        decode_cursor(
            _raw_token(
                {
                    "repository": "r",
                    "tool": "search",
                    "params_hash": "p",
                    "index_version": None,
                    "model_commit": None,
                    "offset": True,
                }
            )
        )
        is None
    )
    assert (
        decode_cursor(
            _raw_token(
                {
                    "repository": "r",
                    "tool": "search",
                    "params_hash": "p",
                    "index_version": None,
                    "model_commit": None,
                    "offset": -2,
                }
            )
        )
        is None
    )

    with pytest.raises(ValueError, match="non-negative"):
        encode_cursor(
            CursorPayload(
                repository="r",
                tool="search",
                params_hash="p",
                index_version=None,
                model_commit=None,
                offset=-1,
            )
        )


def test_validate_cursor_fails_closed_on_snapshot_or_param_drift() -> None:
    payload = CursorPayload(
        repository="repo-1",
        tool="search",
        params_hash="hash-1",
        index_version="idx-1",
        model_commit="mod-1",
        offset=10,
    )
    token = encode_cursor(payload)

    assert validate_cursor(
        token,
        repository="repo-1",
        tool="search",
        params_hash="hash-1",
        index_version="idx-1",
        model_commit="mod-1",
    ) == (10, False)

    # Drift on any bound dimension fails closed as expired.
    drifts = [
        validate_cursor(
            token,
            repository="repo-2",
            tool="search",
            params_hash="hash-1",
            index_version="idx-1",
            model_commit="mod-1",
        ),
        validate_cursor(
            token,
            repository="repo-1",
            tool="trace",
            params_hash="hash-1",
            index_version="idx-1",
            model_commit="mod-1",
        ),
        validate_cursor(
            token,
            repository="repo-1",
            tool="search",
            params_hash="hash-2",
            index_version="idx-1",
            model_commit="mod-1",
        ),
        validate_cursor(
            token,
            repository="repo-1",
            tool="search",
            params_hash="hash-1",
            index_version="idx-2",
            model_commit="mod-1",
        ),
        validate_cursor(
            token,
            repository="repo-1",
            tool="search",
            params_hash="hash-1",
            index_version=None,
            model_commit="mod-1",
        ),
        validate_cursor(
            token,
            repository="repo-1",
            tool="search",
            params_hash="hash-1",
            index_version="idx-1",
            model_commit="mod-2",
        ),
        validate_cursor(
            token,
            repository="repo-1",
            tool="search",
            params_hash="hash-1",
            index_version="idx-1",
            model_commit=None,
        ),
    ]
    for result in drifts:
        assert result == (None, True)

    assert validate_cursor(
        "corrupt-token",
        repository="repo-1",
        tool="search",
        params_hash="hash-1",
        index_version="idx-1",
        model_commit="mod-1",
    ) == (None, True)


def test_params_hash_is_deterministic_across_dict_key_order() -> None:
    h1 = params_hash({"text": "pay", "domain": "both", "limit": 10})
    h2 = params_hash({"limit": 10, "domain": "both", "text": "pay"})
    h3 = params_hash({"limit": 20, "domain": "both", "text": "pay"})

    assert h1 == h2
    assert h1 != h3


@dataclass(frozen=True)
class _Row:
    id: int
    text: str


def _serialize_row(row: _Row) -> str:
    return json.dumps({"id": row.id, "text": row.text}, separators=(",", ":"))


def test_paginate_items_slices_at_whole_item_boundaries_under_row_and_byte_budgets() -> None:
    rows = [_Row(i, "x" * 10) for i in range(5)]
    row_bytes = len(_serialize_row(rows[0]).encode("utf-8"))

    # Byte budget fits exactly 2 whole items.
    page1 = paginate_items(
        rows,
        offset=0,
        max_rows=10,
        max_bytes=row_bytes * 2,
        serialize=_serialize_row,
    )
    assert page1.items == (rows[0], rows[1])
    assert page1.truncated is True
    assert page1.omitted_count == 3
    assert page1.total_relation == "eq"
    assert page1.next_offset == 2

    # Row budget caps at 2 items even when byte budget is generous.
    page2 = paginate_items(
        rows,
        offset=2,
        max_rows=2,
        max_bytes=10_000,
        serialize=_serialize_row,
    )
    assert page2.items == (rows[2], rows[3])
    assert page2.truncated is True
    assert page2.omitted_count == 1
    assert page2.total_relation == "eq"
    assert page2.next_offset == 4

    # Final page exhausts the list.
    page3 = paginate_items(
        rows,
        offset=4,
        max_rows=2,
        max_bytes=10_000,
        serialize=_serialize_row,
    )
    assert page3.items == (rows[4],)
    assert page3.truncated is False
    assert page3.omitted_count == 0
    assert page3.total_relation == "eq"
    assert page3.next_offset is None


def test_paginate_items_handles_oversized_single_item_at_offset_zero_as_valid_json() -> None:
    oversized = _Row(0, "a" * 500)
    small = _Row(1, "b")

    single = paginate_items(
        [oversized],
        offset=0,
        max_rows=10,
        max_bytes=20,
        serialize=_serialize_row,
    )
    assert single.items == (oversized,)
    assert single.truncated is False
    assert single.omitted_count == 0
    assert single.total_relation == "eq"
    assert single.next_offset is None
    assert json.loads(_serialize_row(single.items[0])) == {"id": 0, "text": "a" * 500}

    with_trailing = paginate_items(
        [oversized, small],
        offset=0,
        max_rows=10,
        max_bytes=20,
        serialize=_serialize_row,
    )
    assert with_trailing.items == (oversized,)
    assert with_trailing.truncated is True
    assert with_trailing.omitted_count == 1
    assert with_trailing.total_relation == "eq"
    assert with_trailing.next_offset == 1


def test_paginate_items_counts_utf8_bytes_and_handles_empty_or_past_end_offsets() -> None:
    utf8_rows = [_Row(0, "éééé"), _Row(1, "éééé")]  # 4 chars, 8 UTF-8 bytes inside text
    single_bytes = len(_serialize_row(utf8_rows[0]).encode("utf-8"))

    page = paginate_items(
        utf8_rows,
        offset=0,
        max_rows=10,
        max_bytes=single_bytes + 2,  # enough for 1 item in UTF-8 bytes, not 2
        serialize=_serialize_row,
    )
    assert page.items == (utf8_rows[0],)
    assert page.next_offset == 1

    empty = paginate_items([], offset=0, max_rows=10, max_bytes=100, serialize=_serialize_row)
    assert empty.items == ()
    assert empty.truncated is False
    assert empty.omitted_count == 0
    assert empty.total_relation == "eq"
    assert empty.next_offset is None

    past_end = paginate_items(
        utf8_rows, offset=5, max_rows=10, max_bytes=100, serialize=_serialize_row
    )
    assert past_end.items == ()
    assert past_end.truncated is False
    assert past_end.omitted_count == 0
    assert past_end.next_offset is None


def test_paginate_items_supports_capped_upstream_and_validates_bounds() -> None:
    rows = [_Row(0, "a"), _Row(1, "b")]
    capped = paginate_items(
        rows,
        offset=0,
        max_rows=10,
        max_bytes=10_000,
        serialize=_serialize_row,
        capped=True,
    )
    assert capped.items == tuple(rows)
    assert capped.truncated is True
    assert capped.omitted_count == 0
    assert capped.total_relation == "gte"
    assert capped.next_offset is None

    with pytest.raises(ValueError, match="offset"):
        paginate_items(rows, offset=-1, max_rows=1, max_bytes=10, serialize=_serialize_row)
    with pytest.raises(ValueError, match="max_rows"):
        paginate_items(rows, offset=0, max_rows=0, max_bytes=10, serialize=_serialize_row)
    with pytest.raises(ValueError, match="max_bytes"):
        paginate_items(rows, offset=0, max_rows=1, max_bytes=0, serialize=_serialize_row)


def test_conformance_and_draft_outputs_round_trip_and_ignore_unknown_fields() -> None:
    conformance = ConformanceReportOutput.model_validate(
        {
            "model_version_id": "v1",
            "code_version": "c1",
            "stale": False,
            "summary_status": "clean",
            "changed_files": ["services/pay.py"],
            "ledger": [{"check": "realizations", "status": "verified", "extra_field": 1}],
            "findings": [
                {
                    "code": "pattern-matches-nothing",
                    "part": "Shop::Billing",
                    "path": "Shop::Billing",
                    "message": "missing",
                    "affected_requirements": ["ShopRequirements::R1"],
                    "affected_cases": [],
                    "affected_specs": ["BillingSpec"],
                    "extra_finding_field": True,
                }
            ],
            "drifted_parts": ["Shop::Billing"],
            "untrusted_repo_text": True,
            "future_field": "ignored",
        }
    )
    assert conformance.untrusted_repo_text is True
    assert conformance.ledger[0].status == "verified"

    model_validation = ModelValidationReportOutput.model_validate(
        {
            "valid": False,
            "problems": [{"code": "doc-missing", "path": "Toy.sysml", "line": 3, "message": "x"}],
            "future_field": "ignored",
        }
    )
    assert model_validation.valid is False
    assert model_validation.problems[0].code == "doc-missing"

    spec_check = SpecCheckReportOutput.model_validate(
        {
            "sany_valid": True,
            "sany_problems": [],
            "verdicts": [
                {
                    "property": "Safe",
                    "config": "Counter",
                    "result": "violated",
                    "states": 3,
                    "reason": "broken",
                    "trace": [{"action": "Inc", "state": {"count": "2"}, "extra_step": 1}],
                    "extra_verdict": True,
                }
            ],
            "timed_out": False,
            "future_field": "ignored",
        }
    )
    assert spec_check.verdicts[0].result == "violated"
    assert spec_check.verdicts[0].trace[0].state == {"count": "2"}
