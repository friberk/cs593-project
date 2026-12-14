"""Unit tests for pure work graph context and call slice (`mage_modeling.work_graph`)."""

from __future__ import annotations

import pytest
from mage_core.index.graph import GraphNode, GraphRelation, LoadedGraph
from mage_core.index.model import VersionLabel
from mage_modeling.work_graph import (
    render_call_slice,
    render_graph_context,
    work_call_slice,
    work_graph_context,
)

PAY_PY = "services/payments/pay.py"
HELPER_PY = "services/payments/helpers.py"
BILLING_PY = "services/billing/invoice.py"
AUDIT_PY = "services/audit/log.py"
TEST_PAY_PY = "tests/test_payments.py"


def _sample_graph() -> LoadedGraph:
    nodes = [
        GraphNode("file_pay", PAY_PY, "file", "python", PAY_PY, 1),
        GraphNode("fn_entry", "charge()", "function", "python", PAY_PY, 1),
        GraphNode("fn_h1", "validate_amount()", "function", "python", PAY_PY, 15),
        GraphNode("fn_h2", "format_cents()", "function", "python", HELPER_PY, 1),
        GraphNode("fn_dup_in", "helper()", "function", "python", PAY_PY, 30),
        GraphNode("fn_dup_out", "helper()", "function", "python", BILLING_PY, 40),
        GraphNode("fn_bill", "issue_invoice()", "function", "python", BILLING_PY, 5),
        GraphNode("fn_audit", "audit_event()", "function", "python", AUDIT_PY, 1),
        GraphNode("fn_test", "test_charge()", "function", "python", TEST_PAY_PY, 1),
        GraphNode("ext_db", "db.execute", "external", None, None, None),
    ]
    relations = [
        GraphRelation("file_pay", "fn_entry", "contains", confidence="EXTRACTED"),
        GraphRelation(
            "fn_test",
            "fn_entry",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{TEST_PAY_PY}:3",
        ),
        GraphRelation(
            "fn_entry",
            "fn_h1",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{PAY_PY}:4",
        ),
        GraphRelation(
            "fn_h1",
            "fn_h2",
            "indirect_call",
            confidence="AMBIGUOUS",
            confidence_score=0.35,
            source_location=f"{PAY_PY}:18",
        ),
        GraphRelation(
            "fn_h2",
            "fn_bill",
            "calls",
            confidence=None,
            confidence_score=None,
            source_location=f"{HELPER_PY}:7",
        ),
        # Outside part boundary expansion that must NOT be traversed in call_slice
        GraphRelation(
            "fn_bill",
            "fn_audit",
            "calls",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{BILLING_PY}:9",
        ),
        # Non-call relation inside part that call_slice must ignore
        GraphRelation(
            "fn_entry",
            "fn_dup_in",
            "imports",
            confidence="EXTRACTED",
            confidence_score=1.0,
            source_location=f"{PAY_PY}:1",
        ),
        # Multi-site edge from fn_h2 to fn_bill
        GraphRelation(
            "fn_h2",
            "fn_bill",
            "calls",
            confidence="INFERRED",
            confidence_score=0.8,
            source_location=f"{HELPER_PY}:12",
        ),
        # External call from fn_h1
        GraphRelation(
            "fn_h1",
            "ext_db",
            "calls",
            confidence="INFERRED",
            confidence_score=0.7,
            source_location=f"{PAY_PY}:20",
        ),
    ]
    return LoadedGraph(VersionLabel("v1"), nodes, relations)


def test_work_graph_context_defaults_to_all_confidences_and_preserves_provenance() -> None:
    graph = _sample_graph()
    ctx = work_graph_context(graph, f"{PAY_PY}#validate_amount")

    assert ctx.status == "ok"
    assert ctx.min_confidence == "all"
    assert ctx.hidden_edges == 0
    assert ctx.root is not None
    assert ctx.root.node_id == "fn_h1"

    # Includes EXTRACTED (fn_entry -> fn_h1), AMBIGUOUS (fn_h1 -> fn_h2),
    # and INFERRED (fn_h1 -> ext_db)
    by_pair = {(e.source_id, e.target_id, e.relation): e for e in ctx.edges}
    assert ("fn_entry", "fn_h1", "calls") in by_pair
    assert by_pair["fn_entry", "fn_h1", "calls"].direction == "in"
    assert ("fn_h1", "fn_h2", "indirect_call") in by_pair
    assert by_pair["fn_h1", "fn_h2", "indirect_call"].direction == "out"
    assert by_pair["fn_h1", "fn_h2", "indirect_call"].confidence == "AMBIGUOUS"
    assert by_pair["fn_h1", "fn_h2", "indirect_call"].confidence_score == 0.35
    assert by_pair["fn_h1", "fn_h2", "indirect_call"].source_location == f"{PAY_PY}:18"
    assert ("fn_h1", "ext_db", "calls") in by_pair


def test_work_graph_context_resolves_targets_and_handles_not_found_and_ambiguous() -> None:
    graph = _sample_graph()

    by_id = work_graph_context(graph, "fn_entry")
    assert by_id.status == "ok"
    assert by_id.root is not None
    assert by_id.root.node_id == "fn_entry"

    by_path = work_graph_context(graph, PAY_PY)
    assert by_path.status == "ok"
    assert by_path.root is not None
    assert by_path.root.node_id == "file_pay"

    by_label = work_graph_context(graph, "audit_event")
    assert by_label.status == "ok"
    assert by_label.root is not None
    assert by_label.root.node_id == "fn_audit"

    missing = work_graph_context(graph, "nonexistent_symbol")
    assert missing.status == "not_found"
    assert missing.root is None

    ambiguous = work_graph_context(graph, "helper")
    assert ambiguous.status == "ambiguous_candidates"
    assert {c.node_id for c in ambiguous.candidates} == {"fn_dup_in", "fn_dup_out"}


def test_work_graph_context_confidence_filter_direction_cycles_and_bounds() -> None:
    nodes = [
        GraphNode("a", "a()", "function", "python", PAY_PY, 1),
        GraphNode("b", "b()", "function", "python", PAY_PY, 10),
        GraphNode("c", "c()", "function", "python", PAY_PY, 20),
        GraphNode("d", "d()", "function", "python", PAY_PY, 30),
    ]
    relations = [
        GraphRelation("a", "b", "calls", confidence="EXTRACTED", source_location=f"{PAY_PY}:2"),
        GraphRelation("b", "c", "calls", confidence="INFERRED", source_location=f"{PAY_PY}:11"),
        GraphRelation("c", "a", "calls", confidence="EXTRACTED", source_location=f"{PAY_PY}:21"),
        GraphRelation("a", "a", "calls", confidence="AMBIGUOUS", source_location=f"{PAY_PY}:3"),
        GraphRelation("c", "d", "calls", confidence=None, source_location=f"{PAY_PY}:22"),
    ]
    graph = LoadedGraph(VersionLabel("v1"), nodes, relations)

    # Cycle terminates cleanly; self-loop not duplicated; INFERRED hides AMBIGUOUS and None
    inferred = work_graph_context(graph, "a", direction="out", depth=3, min_confidence="INFERRED")
    assert inferred.status == "ok"
    assert {n.node_id for n in inferred.nodes} == {"a", "b", "c"}
    assert inferred.hidden_edges == 2  # a->a (AMBIGUOUS) and c->d (None)
    assert not inferred.depth_capped

    # Depth 1 caps before b -> c is explored
    shallow = work_graph_context(graph, "a", direction="out", depth=1, min_confidence="all")
    assert {n.node_id for n in shallow.nodes} == {"a", "b"}
    assert shallow.depth_capped is True

    # Bounds truncation
    bounded = work_graph_context(graph, "a", direction="both", depth=3, max_nodes=2, max_edges=1)
    assert bounded.truncated is True
    assert bounded.omitted_count >= 1
    assert len(bounded.nodes) <= 2
    assert len(bounded.edges) <= 1

    with pytest.raises(ValueError, match="depth"):
        work_graph_context(graph, "a", depth=4)


def test_work_call_slice_walks_intra_part_stops_at_boundary_and_attaches_exits() -> None:
    graph = _sample_graph()
    part_files = frozenset({PAY_PY, HELPER_PY})
    part_of_file = {
        PAY_PY: "Payments::Payments",
        HELPER_PY: "Payments::Payments",
        BILLING_PY: "Billing::Billing",
        AUDIT_PY: "Audit::Audit",
    }
    file_exits = {
        PAY_PY: [
            ("charge", 4, "return: return validate_amount()"),
            ("validate_amount", 19, "throw: raise ValueError('bad')"),
        ],
        HELPER_PY: [
            ("format_cents", 8, "return: return f'{cents}'"),
        ],
    }

    sliced = work_call_slice(
        graph,
        part_files,
        "charge",
        part_of_file=part_of_file,
        file_exits=file_exits,
    )

    assert sliced.status == "ok"
    assert sliced.min_confidence == "all"
    assert sliced.entry is not None
    assert sliced.entry.node_id == "fn_entry"
    assert [(e.line, e.description) for e in sliced.entry.exits] == [
        (4, "return: return validate_amount()")
    ]

    helper_by_id = {h.node_id: h for h in sliced.internal_helpers}
    assert set(helper_by_id) == {"fn_h1", "fn_h2"}  # fn_dup_in excluded (only imports edge!)
    assert [(e.line, e.description) for e in helper_by_id["fn_h1"].exits] == [
        (19, "throw: raise ValueError('bad')")
    ]
    assert [(e.line, e.description) for e in helper_by_id["fn_h2"].exits] == [
        (8, "return: return f'{cents}'")
    ]

    # Stops at part boundary: records fn_h2 -> fn_bill (both call sites) and fn_h1 -> ext_db,
    # and NEVER expands to fn_audit!
    assert "fn_bill" not in helper_by_id
    assert "fn_audit" not in helper_by_id
    crossing_targets = {
        (c.target_id, c.source_location, c.target_part) for c in sliced.outward_crossings
    }
    assert ("fn_bill", f"{HELPER_PY}:7", "Billing::Billing") in crossing_targets
    assert ("fn_bill", f"{HELPER_PY}:12", "Billing::Billing") in crossing_targets
    assert ("ext_db", f"{PAY_PY}:20", None) in crossing_targets
    assert not any(c.target_id == "fn_audit" for c in sliced.outward_crossings)


def test_work_call_slice_prefers_part_files_for_resolution_and_terminates_cycles() -> None:
    nodes = [
        GraphNode("in_h", "helper()", "function", "python", PAY_PY, 1),
        GraphNode("in_h2", "step2()", "function", "python", PAY_PY, 10),
        GraphNode("out_h", "helper()", "function", "python", BILLING_PY, 1),
    ]
    relations = [
        GraphRelation("in_h", "in_h2", "calls", confidence="EXTRACTED"),
        GraphRelation("in_h2", "in_h", "calls", confidence="EXTRACTED"),
    ]
    graph = LoadedGraph(VersionLabel("v1"), nodes, relations)

    # Disambiguates "helper" inside part_files without ambiguity error
    sliced = work_call_slice(graph, frozenset({PAY_PY}), "helper", max_depth=6)
    assert sliced.status == "ok"
    assert sliced.entry is not None
    assert sliced.entry.node_id == "in_h"
    assert [h.node_id for h in sliced.internal_helpers] == ["in_h2"]
    assert {(e.source_id, e.target_id) for e in sliced.edges} == {
        ("in_h", "in_h2"),
        ("in_h2", "in_h"),
    }


def test_work_graph_renderers_produce_compact_plain_text() -> None:
    graph = _sample_graph()
    ctx = work_graph_context(graph, f"{PAY_PY}#validate_amount")
    ctx_text = render_graph_context(ctx)
    assert "validate_amount()" in ctx_text
    assert "AMBIGUOUS" in ctx_text
    assert f"{PAY_PY}:18" in ctx_text

    sliced = work_call_slice(
        graph,
        frozenset({PAY_PY, HELPER_PY}),
        "charge",
        part_of_file={BILLING_PY: "Billing::Billing"},
    )
    slice_text = render_call_slice(sliced)
    assert "charge()" in slice_text
    assert "validate_amount()" in slice_text
    assert "format_cents()" in slice_text
    assert "Billing::Billing" in slice_text
    assert "issue_invoice()" in slice_text

    missing_text = render_graph_context(work_graph_context(graph, "missing"))
    assert "missing" in missing_text
    ambig_text = render_graph_context(work_graph_context(graph, "helper"))
    assert "helper()" in ambig_text


def test_work_graph_context_direction_in_and_multisite_edges_preserved() -> None:
    graph = _sample_graph()
    in_ctx = work_graph_context(graph, "fn_bill", direction="in", depth=1)
    assert in_ctx.status == "ok"
    # Multi-site parallel edges from fn_h2 -> fn_bill are both preserved
    locs = {e.source_location for e in in_ctx.edges if e.source_id == "fn_h2"}
    assert locs == {f"{HELPER_PY}:7", f"{HELPER_PY}:12"}
    assert all(e.direction == "in" for e in in_ctx.edges)


def test_work_call_slice_fallback_outside_part_and_depth_cap() -> None:
    graph = _sample_graph()
    # Entry in BILLING_PY outside part_files resolves via fallback and does not expand further
    outside_slice = work_call_slice(graph, frozenset({PAY_PY, HELPER_PY}), "issue_invoice")
    assert outside_slice.status == "ok"
    assert outside_slice.entry is not None
    assert outside_slice.entry.node_id == "fn_bill"
    assert outside_slice.internal_helpers == ()
    assert outside_slice.outward_crossings == ()

    # max_depth=1 from charge reaches validate_amount (depth 1) and sets depth_capped=True
    shallow = work_call_slice(graph, frozenset({PAY_PY, HELPER_PY}), "charge", max_depth=1)
    assert shallow.status == "ok"
    assert [h.node_id for h in shallow.internal_helpers] == ["fn_h1"]
    assert shallow.depth_capped is True
