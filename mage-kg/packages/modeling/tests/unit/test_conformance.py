"""Unit tests for the pure IO-free conformance engine (`mage_modeling.conformance`)."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeExit, NodeObservation
from mage_core.modelstore import ModelVersion, ModelVersionId, PublishedModel
from mage_core.runfiles import FrozenIndex, relation_examples
from mage_core.runs import DeriveRequest
from mage_core.specs import SpecFile
from mage_core.sysml import (
    Case,
    CrossingAnswer,
    ElementKind,
    ExitLeftOut,
    ExitTie,
    Joining,
    ModelElement,
    ModelFacts,
    NotAWayIn,
    NotConnected,
    Perform,
    Satisfaction,
    Source,
    SpecificationMark,
    Step,
    Succession,
    SuccessionGuard,
    SysmlDocument,
    SysmlProblem,
    WayInTie,
)
from mage_core.testing.runfiles import FakeRunFiles
from mage_modeling import conformance as conformance_mod
from mage_modeling.conformance import (
    CHECK_FAMILIES,
    CheckLedgerEntry,
    ConformanceFinding,
    ConformanceReport,
    check_conformance,
)
from mage_modeling.derivation.plan import Plan, truncated_recipe
from mage_modeling.owed import record_path, record_text
from mage_modeling.problems import Problem
from mage_modeling.stages import RECIPE, STAGES

PAY_SYSML = "Bookshop/Payments.sysml"
BILL_SYSML = "Bookshop/Billing.sysml"
BOOKSHOP_SYSML = "Bookshop.sysml"
VERIFY_SYSML = "Bookshop/BillingVerification.sysml"
REQ_SYSML = "Bookshop/Requirements.sysml"
SPECS_SYSML = "Bookshop/Specifications.sysml"
BILL_FILL = "Bookshop/Billing/BillingFill.tla"

PAY_PART = "Payments::Payments"
BILL_PART = "Billing::Billing"
ROOT_PART = "Bookshop::Bookshop"
CHARGE_ACTION = "Payments::ChargeOrder"
ISSUE_ACTION = "Billing::IssueInvoice"

PAY_PY = "services/payments/api.py"
BILL_PY = "services/billing.py"
BILL_TEST = "tests/test_billing.py"
REQ_DOC = "docs/requirements.md"

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

PAY_CODE = (
    "from services import billing\n"
    "\n"
    "def charge_order(order):\n"
    "    result = charge(order)\n"
    "    if not result.ok:\n"
    "        raise RuntimeError(result.reason)\n"
    "    return billing.issue_invoice(order)\n"
)

BILL_CODE = (
    "def issue_invoice(order):\n"
    "    invoice_id = next_id()\n"
    "    return invoice_id\n"
    "\n"
    "def helper():\n"
    "    return 42\n"
)

BILL_TEST_CODE = (
    "from services import billing\n"
    "\n"
    "def test_issue_invoice():\n"
    "    inv = billing.issue_invoice('o1')\n"
    "    assert inv is not None\n"
)

REQ_DOC_TEXT = "Every paid order must receive an invoice.\n"

BILL_FILL_TEXT = (
    "---- MODULE BillingFill ----\n"
    "\\* @model Billing Billing::Billing\n"
    f'\\* @code IssueInvoice_issue {BILL_PY} issue_invoice "return invoice_id"\n'
    "\\* @model InvoiceNumbered BookshopRequirements::paidOrderIsInvoiced\n"
    "\\* @requirement InvoiceNumbered BookshopRequirements::paidOrderIsInvoiced\n"
    "InvoiceNumbered == TRUE\n"
    "====\n"
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _el(
    qname: str,
    kind: ElementKind,
    doc: str,
    *,
    realizations: tuple[str, ...] = (),
    unassigned: tuple[str, ...] = (),
    sources: tuple[Source, ...] = (),
) -> ModelElement:
    return ModelElement(qname, kind, doc, "Doc.", None, realizations, unassigned, sources)


def _guarded(action: str, source: str, target: str, text: str) -> Succession:
    return Succession(
        action,
        source,
        target,
        True,
        SuccessionGuard(None, text.startswith("not "), text),
    )


def _base_facts() -> ModelFacts:
    return ModelFacts(
        elements=(
            _el("Bookshop", "package", BOOKSHOP_SYSML),
            _el(ROOT_PART, "part def", BOOKSHOP_SYSML),
            _el("Bookshop::Bookshop::payments", "part", BOOKSHOP_SYSML),
            _el("Bookshop::Bookshop::billing", "part", BOOKSHOP_SYSML),
            _el("Payments", "package", PAY_SYSML),
            _el(PAY_PART, "part def", PAY_SYSML, realizations=(PAY_PY,)),
            _el(CHARGE_ACTION, "action def", PAY_SYSML),
            _el("Billing", "package", BILL_SYSML),
            _el(BILL_PART, "part def", BILL_SYSML, realizations=(BILL_PY,)),
            _el(ISSUE_ACTION, "action def", BILL_SYSML),
            _el("BookshopVerification", "package", VERIFY_SYSML),
            _el(
                "BookshopVerification::BillingTests",
                "verification def",
                VERIFY_SYSML,
                realizations=(BILL_TEST,),
                sources=(Source(BILL_TEST, "assert inv is not None"),),
            ),
            _el("BookshopRequirements", "package", REQ_SYSML),
            _el(
                "BookshopRequirements::PaidOrderIsInvoiced",
                "requirement def",
                REQ_SYSML,
                sources=(Source(BILL_TEST, "assert inv is not None"),),
            ),
            _el("BookshopRequirements::paidOrderIsInvoiced", "requirement", REQ_SYSML),
            _el(
                "BookshopRequirements::DocReq",
                "requirement def",
                REQ_SYSML,
                sources=(Source(REQ_DOC, "Every paid order must receive an invoice."),),
            ),
            _el("BookshopRequirements::docReq", "requirement", REQ_SYSML),
        ),
        libraries=frozenset(),
        joinings=(
            Joining(
                "Bookshop::Bookshop::payToBill",
                "connection",
                BOOKSHOP_SYSML,
                ROOT_PART,
                (PAY_PART, BILL_PART),
                None,
            ),
        ),
        references=(
            ("Bookshop::Bookshop::payments", PAY_PART),
            ("Bookshop::Bookshop::billing", BILL_PART),
            (
                "BookshopRequirements::paidOrderIsInvoiced",
                "BookshopRequirements::PaidOrderIsInvoiced",
            ),
            ("BookshopRequirements::docReq", "BookshopRequirements::DocReq"),
        ),
        cases=(
            Case(
                "BookshopVerification::BillingTests",
                "verification",
                VERIFY_SYSML,
                BILL_PART,
                (),
                ("BookshopRequirements::PaidOrderIsInvoiced",),
                (),
                objective="Verify billing.",
            ),
            Case(
                "BookshopRequirements::CheckoutOrder",
                "use case",
                REQ_SYSML,
                ROOT_PART,
                ("Bookshop::Customer",),
                (),
                (CHARGE_ACTION, ISSUE_ACTION),
                objective="Checkout an order.",
            ),
        ),
        satisfactions=(
            Satisfaction(
                "BookshopRequirements::PaidOrderIsInvoiced",
                BILL_PART,
                ROOT_PART,
            ),
            Satisfaction(
                "BookshopRequirements::DocReq",
                PAY_PART,
                ROOT_PART,
            ),
        ),
        performs=(
            Perform(PAY_PART, f"{PAY_PART}::charge", CHARGE_ACTION, ()),
            Perform(BILL_PART, f"{BILL_PART}::issue", ISSUE_ACTION, ()),
        ),
        steps=(
            Step(CHARGE_ACTION, "charged", "decide", None, None),
            Step(CHARGE_ACTION, "askInvoice", "send", None, None),
            Step(CHARGE_ACTION, "answer", "send", None, None),
        ),
        successions=(
            _guarded(CHARGE_ACTION, "charged", "askInvoice", "ok"),
            _guarded(CHARGE_ACTION, "charged", "answer", "not ok"),
        ),
        crossing_answers=(
            CrossingAnswer(PAY_PART, BILL_PART, "out", "", "", "Calls billing service"),
            CrossingAnswer(BILL_PART, PAY_PART, "in", "", "", "Receives payment request"),
        ),
        way_ins=(
            WayInTie(CHARGE_ACTION, PAY_PY, "charge_order"),
            WayInTie(ISSUE_ACTION, BILL_PY, "issue_invoice"),
        ),
        exit_ties=(
            ExitTie(CHARGE_ACTION, 6, "answer", "charge_order"),
            ExitTie(CHARGE_ACTION, 7, "askInvoice", "charge_order"),
        ),
        specifications=(
            SpecificationMark((BILL_PART, ISSUE_ACTION), SPECS_SYSML, BILL_FILL, "Billing"),
        ),
    )


def _base_graph() -> CodeGraph:
    return CodeGraph(
        nodes=(
            GraphNode("f_pay", "api.py", "file", "python", PAY_PY, 1, end_line=7),
            GraphNode(
                "fn_charge",
                "charge_order()",
                "function",
                "python",
                PAY_PY,
                3,
                end_line=7,
                exits=(
                    NodeExit(6, "throw", "raise RuntimeError(result.reason)"),
                    NodeExit(7, "return", "return billing.issue_invoice(order)"),
                ),
            ),
            GraphNode("f_bill", "billing.py", "file", "python", BILL_PY, 1, end_line=6),
            GraphNode(
                "fn_issue",
                "issue_invoice()",
                "function",
                "python",
                BILL_PY,
                1,
                end_line=3,
                exits=(NodeExit(3, "return", "return invoice_id"),),
            ),
            GraphNode(
                "fn_helper",
                "helper()",
                "function",
                "python",
                BILL_PY,
                5,
                end_line=6,
                exits=(NodeExit(6, "return", "return 42"),),
            ),
            GraphNode("f_test", "test_billing.py", "file", "python", BILL_TEST, 1, end_line=5),
            GraphNode(
                "fn_test",
                "test_issue_invoice()",
                "function",
                "python",
                BILL_TEST,
                3,
                end_line=5,
                observations=(NodeObservation(5, "assert", "assert inv is not None"),),
            ),
        ),
        relations=(
            GraphRelation("fn_charge", "fn_issue", "calls"),
            GraphRelation("fn_test", "fn_issue", "calls"),
            GraphRelation("fn_issue", "fn_helper", "calls"),
        ),
    )


def _base_texts() -> dict[str, str]:
    return {
        PAY_PY: PAY_CODE,
        BILL_PY: BILL_CODE,
        BILL_TEST: BILL_TEST_CODE,
        REQ_DOC: REQ_DOC_TEXT,
    }


def _published(
    *,
    pass_name: str = "verdicts",
    code_version: str = "v1",
    documents: tuple[SysmlDocument, ...] | None = None,
    texts: tuple[SpecFile, ...] = (SysmlDocument(BILL_FILL, BILL_FILL_TEXT),),
) -> PublishedModel:
    docs = documents or (
        SysmlDocument(BOOKSHOP_SYSML, ""),
        SysmlDocument(PAY_SYSML, ""),
        SysmlDocument(BILL_SYSML, ""),
        SysmlDocument(VERIFY_SYSML, ""),
        SysmlDocument(REQ_SYSML, ""),
        SysmlDocument(SPECS_SYSML, ""),
    )
    return PublishedModel(
        version=ModelVersion(
            id=ModelVersionId("ver_1"),
            repository_id="repo_1",
            run_id="run_1",
            pass_name=pass_name,
            code_version=code_version,
            published_at=NOW,
        ),
        documents=docs,
        texts=texts,
    )


def _index(
    tmp_path: Path,
    texts: dict[str, str],
    *,
    version_label: str = "v1",
    kept: frozenset[str] | None = None,
    code: frozenset[str] | None = None,
    tests: frozenset[str] | None = None,
    digests: dict[str, str] | None = None,
) -> FrozenIndex:
    kept_set = kept if kept is not None else frozenset({PAY_PY, BILL_PY, BILL_TEST, REQ_DOC})
    code_set = code if code is not None else frozenset({PAY_PY, BILL_PY, BILL_TEST})
    tests_set = tests if tests is not None else frozenset({BILL_TEST})
    resolved_digests = (
        digests
        if digests is not None
        else {path: _sha(texts[path]) for path in kept_set if path in texts}
    )
    return FrozenIndex(
        version_label=version_label,
        kept=kept_set,
        code=code_set,
        graph_file=tmp_path / "graph.json",
        report_file=tmp_path / "report.md",
        manifest={},
        tests=tests_set,
        digests=resolved_digests,
        graph_sha256="graph_sha",
    )


def _fake_files(tmp_path: Path, index: FrozenIndex, graph: CodeGraph) -> FakeRunFiles:
    return FakeRunFiles(
        tmp_path,
        kept=index.kept,
        code=index.code,
        tests=index.tests,
        relations=relation_examples(graph),
        graph=graph,
        version_label=index.version_label,
        digests=index.digests,
    )


# --- 1. Clean baseline & internal refactor ------------------------------------------------------


async def test_clean_unchanged_model_and_code_returns_clean_report(tmp_path: Path) -> None:
    texts = _base_texts()
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v1")
    files = _fake_files(tmp_path, live_idx, graph)

    report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
    )

    assert isinstance(report, ConformanceReport)
    assert report.model_version_id == "ver_1"
    assert report.code_version == "v1"
    assert report.stale is False
    assert report.summary_status == "clean"
    assert report.changed_files == ()
    assert report.findings == ()
    assert report.drifted_parts == ()
    assert report.untrusted_repo_text is True
    assert tuple(e.check for e in report.ledger) == CHECK_FAMILIES
    assert all(e == CheckLedgerEntry(e.check, "verified", None) for e in report.ledger)


async def test_internal_refactor_changing_digest_stays_clean_with_changed_files(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    # Internal comment edit inside helper() that changes file digest without altering boundary
    texts[BILL_PY] = "# internal refactor\n" + texts[BILL_PY]
    # Shift node lines of BILL_PY by +1 cleanly
    frozen_graph = _base_graph()
    live_graph = CodeGraph(
        nodes=tuple(
            replace(
                n,
                line=n.line + 1 if n.file == BILL_PY and n.line is not None else n.line,
                end_line=(
                    n.end_line + 1 if n.file == BILL_PY and n.end_line is not None else n.end_line
                ),
                exits=tuple(replace(e, line=e.line + 1) for e in n.exits)
                if n.file == BILL_PY
                else n.exits,
            )
            for n in frozen_graph.nodes
        ),
        relations=frozen_graph.relations,
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "clean"
    assert report.stale is True
    assert report.changed_files == (BILL_PY,)
    assert report.findings == ()
    assert report.drifted_parts == ()
    assert all(e.status == "verified" for e in report.ledger)


# --- 2. Pre-check @Mage::Exit line-shift normalization ------------------------------------------


async def test_line_shift_above_way_in_suppresses_exit_unanswered_and_statement_unneeded(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    texts[PAY_PY] = "import logging\nimport os\n\n\n" + texts[PAY_PY]
    frozen_graph = _base_graph()
    # Shift charge_order lines by +4 and add a catch exit (catch is not an owed exit kind)
    live_graph = CodeGraph(
        nodes=tuple(
            replace(
                n,
                line=(n.line + 4 if n.line is not None else None),
                end_line=(n.end_line + 4 if n.end_line is not None else None),
                exits=(
                    NodeExit(9, "catch", "except Exception:"),
                    *(replace(e, line=e.line + 4) for e in n.exits),
                ),
            )
            if n.id == "fn_charge"
            else n
            for n in frozen_graph.nodes
        ),
        relations=frozen_graph.relations,
    )
    facts = replace(
        _base_facts(),
        exit_ties=(ExitTie(CHARGE_ACTION, 7, "askInvoice", "charge_order"),),
        exits_not_modelled=(
            ExitLeftOut(CHARGE_ACTION, 6, "caller handles decline", "charge_order"),
        ),
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=facts,
        changed_files=(PAY_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "clean"
    assert report.findings == ()
    assert report.changed_files == (PAY_PY,)


async def test_multi_way_action_only_remaps_unchanged_exit_sequence_way_in(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    texts[PAY_PY] = (
        texts[PAY_PY]
        + "\ndef refund(order):\n"
        + "    if not order:\n"
        + "        raise ValueError('bad')\n"
        + "    return True\n"
    )
    frozen_graph = CodeGraph(
        nodes=(
            *_base_graph().nodes,
            GraphNode(
                "fn_refund",
                "refund()",
                "function",
                "python",
                PAY_PY,
                9,
                end_line=12,
                exits=(
                    NodeExit(11, "throw", "raise ValueError('bad')"),
                    NodeExit(12, "return", "return True"),
                ),
            ),
        ),
        relations=_base_graph().relations,
    )
    # Shift charge_order by +3 (unchanged kinds: throw, return) and add a new return to refund
    live_graph = CodeGraph(
        nodes=tuple(
            replace(
                n,
                line=(n.line + 3 if n.line is not None else None),
                end_line=(n.end_line + 3 if n.end_line is not None else None),
                exits=tuple(replace(e, line=e.line + 3) for e in n.exits),
            )
            if n.id == "fn_charge"
            else replace(
                n,
                exits=(
                    *n.exits,
                    NodeExit(13, "return", "return False"),
                ),
            )
            if n.id == "fn_refund"
            else n
            for n in frozen_graph.nodes
        ),
        relations=frozen_graph.relations,
    )
    facts = replace(
        _base_facts(),
        steps=(
            *_base_facts().steps,
            Step(CHARGE_ACTION, "refuseRefund", "send", None, None),
            Step(CHARGE_ACTION, "acceptRefund", "send", None, None),
        ),
        successions=(
            *_base_facts().successions,
            _guarded(CHARGE_ACTION, "charged", "refuseRefund", "not ok"),
            _guarded(CHARGE_ACTION, "charged", "acceptRefund", "ok"),
        ),
        way_ins=(
            *_base_facts().way_ins,
            WayInTie(CHARGE_ACTION, PAY_PY, "refund"),
        ),
        exit_ties=(
            *_base_facts().exit_ties,
            ExitTie(CHARGE_ACTION, 11, "refuseRefund", "refund"),
            ExitTie(CHARGE_ACTION, 12, "acceptRefund", "refund"),
        ),
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=facts,
        changed_files=(PAY_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    exit_findings = [f for f in report.findings if f.code == "exit-unanswered"]
    assert len(exit_findings) == 1
    assert "refund" in exit_findings[0].message
    assert "charge_order" not in exit_findings[0].message
    assert not any(f.code == "statement-unneeded" for f in report.findings)


async def test_changed_exit_kind_or_new_exit_is_not_remapped_and_violates(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    frozen_graph = _base_graph()
    # Add a third owed exit (return) at line 10 and shift existing lines by +2
    live_graph = CodeGraph(
        nodes=tuple(
            replace(
                n,
                line=5,
                end_line=10,
                exits=(
                    NodeExit(8, "throw", "raise RuntimeError(result.reason)"),
                    NodeExit(9, "return", "return billing.issue_invoice(order)"),
                    NodeExit(10, "return", "return None"),
                ),
            )
            if n.id == "fn_charge"
            else n
            for n in frozen_graph.nodes
        ),
        relations=frozen_graph.relations,
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(PAY_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    codes = {f.code for f in report.findings}
    assert "exit-unanswered" in codes
    assert "statement-unneeded" in codes
    assert dict((e.check, e.status) for e in report.ledger)["exits"] == "violated"
    assert PAY_PART in report.drifted_parts


async def test_stray_and_unread_exit_statements_are_not_masked_by_normalization(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    frozen_graph = _base_graph()
    facts = replace(
        _base_facts(),
        exit_ties=(
            *_base_facts().exit_ties,
            ExitTie(CHARGE_ACTION, 99, "answer", "charge_order"),
            ExitTie(CHARGE_ACTION, None, "askInvoice", "charge_order"),
        ),
    )
    live_idx = _index(tmp_path, texts, version_label="v1")
    files = _fake_files(tmp_path, live_idx, frozen_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=facts,
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=frozen_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    assert {f.code for f in report.findings} == {"statement-unneeded", "statement-unread"}
    assert {e.check: e.status for e in report.ledger}["exits"] == "violated"


# --- 3. Real violations across all families + spec-code-* + touches enrichment ----------------


async def test_realization_violations_pattern_matches_nothing_and_not_covered(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    texts["services/new_module.py"] = "def orphan():\n    return 1\n"
    # Drop PAY_PY from live index so PAY_PART matches nothing, and add uncovered file
    kept = frozenset({BILL_PY, BILL_TEST, REQ_DOC, "services/new_module.py"})
    code = frozenset({BILL_PY, BILL_TEST, "services/new_module.py"})
    frozen_graph = _base_graph()
    live_graph = CodeGraph(
        nodes=(
            *(n for n in frozen_graph.nodes if n.file != PAY_PY),
            GraphNode("f_new", "new_module.py", "file", "python", "services/new_module.py", 1),
        ),
        relations=tuple(r for r in frozen_graph.relations if r.source != "fn_charge"),
    )
    live_idx = _index(tmp_path, texts, version_label="v2", kept=kept, code=code)
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(pass_name="system"),
        facts=_base_facts(),
        changed_files=(PAY_PY, "services/new_module.py"),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    by_code = {f.code: f for f in report.findings}
    assert "pattern-matches-nothing" in by_code
    assert by_code["pattern-matches-nothing"].part == PAY_PART
    assert by_code["pattern-matches-nothing"].affected_requirements == (
        "BookshopRequirements::DocReq",
    )
    assert "not-covered" in by_code
    assert by_code["not-covered"].part is None
    assert by_code["not-covered"].path == "services/new_module.py"
    assert report.drifted_parts == (PAY_PART,)
    assert dict((e.check, e.status) for e in report.ledger)["realizations"] == "violated"


async def test_way_in_unmodelled_and_crossing_unanswered_and_relation_untied(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    frozen_graph = _base_graph()
    # Add an unmodelled public way-in with 2 exits in BILL_PY calling PAY_PY
    new_node = GraphNode(
        "fn_refund_bill",
        "refund_bill()",
        "function",
        "python",
        BILL_PY,
        8,
        end_line=12,
        exits=(
            NodeExit(10, "throw", "raise ValueError('bad')"),
            NodeExit(12, "return", "return 0"),
        ),
    )
    live_graph = CodeGraph(
        nodes=(*frozen_graph.nodes, new_node),
        relations=(
            *frozen_graph.relations,
            GraphRelation("fn_refund_bill", "fn_charge", "calls"),
        ),
    )
    facts = replace(
        _base_facts(),
        joinings=(),
        crossing_answers=(),
        not_ways_in=(NotAWayIn(BILL_PART, BILL_PY, "gone_fn", "legacy"),),
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=facts,
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    codes = {f.code for f in report.findings}
    assert "way-in-unmodelled" in codes
    assert "crossing-unanswered" in codes
    assert "relation-untied" in codes
    assert "statement-unneeded" in codes
    ledger = {e.check: e.status for e in report.ledger}
    assert ledger["ways_in"] == "violated"
    assert ledger["crossings"] == "violated"
    assert ledger["ties"] == "violated"
    bill_finding = next(f for f in report.findings if f.code == "way-in-unmodelled")
    assert isinstance(bill_finding, ConformanceFinding)
    assert bill_finding.part == BILL_PART
    assert bill_finding.affected_requirements == ("BookshopRequirements::PaidOrderIsInvoiced",)
    assert bill_finding.affected_cases == ("BookshopVerification::BillingTests",)
    assert bill_finding.affected_specs == ("Billing",)
    assert BILL_PART in report.drifted_parts


async def test_connection_unbacked_and_unneeded_not_connected_and_crossing_statements(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    frozen_graph = _base_graph()
    # Remove cross-part calls between PAY_PY and BILL_PY while joinings/NotConnected remain
    live_graph = CodeGraph(
        nodes=frozen_graph.nodes,
        relations=tuple(
            r
            for r in frozen_graph.relations
            if not (r.source == "fn_charge" and r.target == "fn_issue")
        ),
    )
    facts = replace(
        _base_facts(),
        not_connected=(NotConnected(ROOT_PART, "Payments", "Billing", "no longer needed"),),
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=facts,
        changed_files=(PAY_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    codes = {f.code for f in report.findings}
    assert "connection-unbacked" in codes
    assert "statement-unneeded" in codes
    ledger = {e.check: e.status for e in report.ledger}
    assert ledger["ties"] == "violated"
    assert ledger["crossings"] == "violated"


async def test_pure_python_spec_code_drift_surfaces_all_four_codes_without_java(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    texts[BILL_PY] = BILL_CODE.replace("return invoice_id", "return f'INV-{invoice_id}'")
    fill_with_all_four = (
        "---- MODULE BillingFill ----\n"
        "\\* @model Billing Billing::Billing\n"
        '\\* @code missing_path services/missing.py fn "x"\n'
        f'\\* @code missing_sym {BILL_PY} missing_fn "x"\n'
        f'\\* @code changed_quote {BILL_PY} issue_invoice "return invoice_id"\n'
        f'\\* @code outside_quote {BILL_PY} helper "invoice_id = next_id()"\n'
        "\\* @model UncheckedProp BookshopRequirements::paidOrderIsInvoiced\n"
        '\\* @not-specified MissingSym OtherSym "no reason needed"\n'
        "====\n"
    )
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, graph)

    report = await check_conformance(
        files,
        _published(texts=(SysmlDocument(BILL_FILL, fill_with_all_four),)),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
    )

    assert report.summary_status == "violated"
    spec_findings = [f for f in report.findings if f.code.startswith("spec-code-")]
    assert {f.code for f in spec_findings} == {
        "spec-code-path",
        "spec-code-symbol",
        "spec-code-quote",
        "spec-code-outside",
    }
    # Non-spec-code-* problems from Fill (spec-tie-missing, .tla statement-unneeded) are filtered
    assert not any(
        f.code.startswith("spec-") and not f.code.startswith("spec-code-") for f in report.findings
    )
    assert not any(
        f.path.endswith(".tla") and f.code == "statement-unneeded" for f in report.findings
    )
    for finding in spec_findings:
        assert finding.part == BILL_PART
        assert finding.path == BILL_FILL
        assert finding.affected_requirements == ("BookshopRequirements::PaidOrderIsInvoiced",)
        assert finding.affected_cases == ("BookshopVerification::BillingTests",)
        assert finding.affected_specs == ("Billing",)
    assert report.drifted_parts == (BILL_PART,)
    assert {e.check: e.status for e in report.ledger}["ties"] == "violated"


async def test_one_at_a_time_test_ties_and_nothing_fill_tags(tmp_path: Path) -> None:
    texts = _base_texts()
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, graph)

    # @one-at-a-time and @test quote drift fire spec-code-quote without Java
    fill_tags = (
        "---- MODULE BillingFill ----\n"
        "\\* @model Billing Billing::Billing\n"
        f'\\* @one-at-a-time seq {BILL_PY} issue_invoice "with missing_lock:" "single writer"\n'
        f'\\* @test ok {BILL_TEST} test_issue_invoice "assert missing_expr"\n'
        "====\n"
    )
    violated = await check_conformance(
        files,
        _published(texts=(SysmlDocument(BILL_FILL, fill_tags),)),
        facts=_base_facts(),
        changed_files=(BILL_PY, BILL_TEST),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
    )
    assert [f.code for f in violated.findings] == ["spec-code-quote", "spec-code-quote"]

    # @nothing with reason skips spec-code-* checks on that Fill
    nothing_fill = (
        "---- MODULE BillingFill ----\n"
        '\\* @nothing "stateless helper needs no specification"\n'
        f'\\* @code stale {BILL_PY} issue_invoice "does not exist"\n'
        "====\n"
    )
    clean = await check_conformance(
        files,
        _published(texts=(SysmlDocument(BILL_FILL, nothing_fill),)),
        facts=_base_facts(),
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
    )
    assert clean.summary_status == "clean"
    assert clean.findings == ()


async def test_observation_drift_and_requirement_impact_enrichment(tmp_path: Path) -> None:
    texts = _base_texts()
    texts[REQ_DOC] = "Orders are processed asynchronously.\n"
    texts[BILL_TEST] = (
        "from services import billing\n\n"
        "def test_issue_invoice():\n"
        "    inv = billing.issue_invoice('o1')\n"
        "    assert inv is not None\n"
        "    assert inv.startswith('INV')\n"
    )
    frozen_graph = _base_graph()
    live_graph = CodeGraph(
        nodes=tuple(
            replace(
                n,
                end_line=6,
                observations=(NodeObservation(6, "assert", "assert inv.startswith('INV')"),),
            )
            if n.id == "fn_test"
            else n
            for n in frozen_graph.nodes
        ),
        relations=frozen_graph.relations,
    )
    facts = replace(
        _base_facts(),
        elements=(
            *_base_facts().elements,
            _el(
                "BookshopRequirements::PrefixCheck",
                "requirement def",
                REQ_SYSML,
                sources=(Source(BILL_TEST, "assert inv.startswith('INV')"),),
            ),
            _el("BookshopRequirements::prefixCheck", "requirement", REQ_SYSML),
        ),
        references=(
            *_base_facts().references,
            ("BookshopRequirements::prefixCheck", "BookshopRequirements::PrefixCheck"),
        ),
        cases=(
            Case(
                "BookshopVerification::BillingTests",
                "verification",
                VERIFY_SYSML,
                BILL_PART,
                (),
                (
                    "BookshopRequirements::PaidOrderIsInvoiced",
                    "BookshopRequirements::PrefixCheck",
                ),
                (),
                objective="Verify billing.",
            ),
            _base_facts().cases[1],
        ),
    )
    live_idx = _index(tmp_path, texts, version_label="v2")
    files = _fake_files(tmp_path, live_idx, live_graph)

    report = await check_conformance(
        files,
        _published(),
        facts=facts,
        changed_files=(REQ_DOC, BILL_TEST),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )

    assert report.summary_status == "violated"
    codes = {f.code for f in report.findings}
    assert "quote-not-found" in codes
    assert "quote-unobserved" in codes
    assert "observation-uncited" in codes
    assert {e.check: e.status for e in report.ledger}["observations"] == "violated"

    doc_finding = next(f for f in report.findings if f.code == "quote-not-found")
    assert doc_finding.part == PAY_PART
    assert "BookshopRequirements::DocReq" in doc_finding.affected_requirements
    obs_finding = next(f for f in report.findings if f.code == "observation-uncited")
    assert obs_finding.part == BILL_PART
    assert "BookshopVerification::BillingTests" in obs_finding.affected_cases
    assert "Billing" in obs_finding.affected_specs


async def test_stated_open_records_suppress_acknowledged_problems_once_each(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    frozen_graph = _base_graph()
    fn_one = GraphNode(
        "fn_one",
        "way_one()",
        "function",
        "python",
        BILL_PY,
        8,
        end_line=11,
        exits=(NodeExit(9, "throw", "raise RuntimeError()"), NodeExit(11, "return", "return 1")),
    )
    fn_two = GraphNode(
        "fn_two",
        "way_two()",
        "function",
        "python",
        BILL_PY,
        13,
        end_line=16,
        exits=(NodeExit(14, "throw", "raise ValueError()"), NodeExit(16, "return", "return 2")),
    )
    live_graph_one = CodeGraph(
        nodes=(*frozen_graph.nodes, fn_one), relations=frozen_graph.relations
    )
    live_graph_two = CodeGraph(
        nodes=(*frozen_graph.nodes, fn_one, fn_two), relations=frozen_graph.relations
    )
    open_record = SysmlDocument(
        record_path("Bookshop/Billing", "behavior.after.0"),
        record_text("behavior", [Problem("way-in-unmodelled", BILL_PART, "acknowledged open")]),
    )

    idx1 = _index(tmp_path, texts, version_label="v2")
    report_one = await check_conformance(
        _fake_files(tmp_path, idx1, live_graph_one),
        _published(texts=(SysmlDocument(BILL_FILL, BILL_FILL_TEXT), open_record)),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=idx1,
        live_graph=live_graph_one,
        frozen_graph=frozen_graph,
    )
    assert report_one.summary_status == "clean"
    assert report_one.findings == ()

    # Adding a SECOND unmodelled way-in exceeds the 1 open record -> fires!
    report_two = await check_conformance(
        _fake_files(tmp_path, idx1, live_graph_two),
        _published(texts=(SysmlDocument(BILL_FILL, BILL_FILL_TEXT), open_record)),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=idx1,
        live_graph=live_graph_two,
        frozen_graph=frozen_graph,
    )
    assert report_two.summary_status == "violated"
    assert [f.code for f in report_two.findings] == ["way-in-unmodelled"]


# --- 4. Plan.held pass-name resolution (views@<stage>, normal, non-recipe) -------------------


async def test_views_projection_and_non_recipe_pass_names_resolve_held_without_raising(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    frozen_graph = _base_graph()
    live_graph = CodeGraph(
        nodes=(
            *frozen_graph.nodes,
            GraphNode(
                "fn_unmodelled",
                "extra_entry()",
                "function",
                "python",
                BILL_PY,
                8,
                end_line=11,
                exits=(
                    NodeExit(9, "throw", "raise RuntimeError()"),
                    NodeExit(11, "return", "return 1"),
                ),
            ),
            GraphNode("f_extra_test", "test_extra.py", "file", "python", "tests/test_extra.py", 1),
        ),
        relations=frozen_graph.relations,
    )
    live_idx = _index(
        tmp_path,
        texts,
        version_label="v2",
        kept=frozenset({PAY_PY, BILL_PY, BILL_TEST, "tests/test_extra.py", REQ_DOC}),
        code=frozenset({PAY_PY, BILL_PY, BILL_TEST, "tests/test_extra.py"}),
        tests=frozenset({BILL_TEST, "tests/test_extra.py"}),
    )
    files = _fake_files(tmp_path, live_idx, live_graph)

    # At views@structure: neither behavior nor verification is held; Views.sysml rules filtered.
    views_doc = SysmlDocument("Bookshop/Views.sysml", "package BookshopViews {}")
    at_structure = await check_conformance(
        files,
        _published(
            pass_name="views@structure",
            documents=(
                SysmlDocument(BOOKSHOP_SYSML, ""),
                SysmlDocument(PAY_SYSML, ""),
                SysmlDocument(BILL_SYSML, ""),
                views_doc,
            ),
            texts=(),
        ),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )
    assert at_structure.summary_status == "clean"
    assert at_structure.findings == ()

    # At views@behavior: behavior duty holds (way-in-unmodelled fires), verification does NOT
    at_behavior = await check_conformance(
        files,
        _published(pass_name="views@behavior", texts=()),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=live_graph,
        frozen_graph=frozen_graph,
    )
    assert {f.code for f in at_behavior.findings} == {"way-in-unmodelled"}

    # Non-recipe pass names ("reconcile", and "views" on semantic-only Plan) fall back to verdicts
    semantic_plan = Plan(
        STAGES, truncated_recipe(RECIPE, DeriveRequest(until="views", include_views=False))
    )
    for pass_name in ("reconcile", "views"):
        at_non_recipe = await check_conformance(
            files,
            _published(pass_name=pass_name),
            facts=_base_facts(),
            changed_files=(BILL_PY, "tests/test_extra.py"),
            texts=texts,
            live_index=live_idx,
            live_graph=live_graph,
            frozen_graph=frozen_graph,
            plan=semantic_plan,
        )
        assert at_non_recipe.summary_status == "violated"
        assert {"way-in-unmodelled", "test-untied"} <= {f.code for f in at_non_recipe.findings}


# --- 5. Epistemic Honesty: live index lag, missing frozen baseline, SysmlInvalid -------------


async def test_lagging_live_index_skips_graph_families_and_runs_realizations_and_ties(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    old_digests = {path: _sha(texts[path]) for path in texts}
    texts[BILL_PY] = "# new header\n" * 5 + BILL_CODE.replace("return invoice_id", "return 999")
    frozen_graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v1", digests=old_digests)
    files = _fake_files(tmp_path, live_idx, frozen_graph)

    # First check: quote is BROKEN in texts -> spec-code-quote catches it immediately -> "violated"
    violated_report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=frozen_graph,
        frozen_graph=frozen_graph,
    )
    ledger = {e.check: e for e in violated_report.ledger}
    assert ledger["ways_in"] == CheckLedgerEntry(
        "ways_in", "skipped", "live index catching up to working tree"
    )
    assert ledger["exits"] == CheckLedgerEntry(
        "exits", "skipped", "live index catching up to working tree"
    )
    assert ledger["crossings"] == CheckLedgerEntry(
        "crossings", "skipped", "live index catching up to working tree"
    )
    assert ledger["realizations"].status == "verified"
    assert ledger["ties"].status == "violated"
    assert [f.code for f in violated_report.findings] == ["spec-code-quote"]
    assert violated_report.summary_status == "violated"

    # Second check: only line shifts (quote intact, even though shifted past stale end_line=3).
    # Must NOT false-fire spec-code-outside against stale live_graph, and MUST report "incomplete".
    texts[BILL_PY] = "# new header\n" * 5 + BILL_CODE
    incomplete_report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(BILL_PY,),
        texts=texts,
        live_index=live_idx,
        live_graph=frozen_graph,
        frozen_graph=frozen_graph,
    )
    assert incomplete_report.findings == ()
    assert incomplete_report.summary_status == "incomplete"
    incomplete_ledger = {e.check: e for e in incomplete_report.ledger}
    assert incomplete_ledger["realizations"].status == "verified"
    assert incomplete_ledger["ties"].status == "verified"
    assert incomplete_ledger["ways_in"].status == "skipped"
    assert incomplete_ledger["exits"].status == "skipped"
    assert incomplete_ledger["crossings"].status == "skipped"


async def test_missing_live_index_returns_incomplete_with_graph_families_skipped(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    graph = _base_graph()
    files = FakeRunFiles(tmp_path)

    report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(),
        texts=texts,
        live_index=None,
        live_graph=None,
        frozen_graph=graph,
    )

    assert report.summary_status == "incomplete"
    assert report.stale is True
    ledger = {e.check: e for e in report.ledger}
    for family in ("ways_in", "exits", "crossings"):
        assert ledger[family] == CheckLedgerEntry(
            family, "skipped", "live index catching up to working tree"
        )


async def test_missing_frozen_baseline_returns_incomplete_with_all_families_skipped(
    tmp_path: Path,
) -> None:
    texts = _base_texts()
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v1")
    files = _fake_files(tmp_path, live_idx, graph)

    report = await check_conformance(
        files,
        _published(),
        facts=_base_facts(),
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=None,
        frozen_index=None,
    )

    assert report.summary_status == "incomplete"
    assert report.findings == ()
    assert all(
        e == CheckLedgerEntry(e.check, "skipped", "frozen baseline index unavailable")
        for e in report.ledger
    )


async def test_sysml_invalid_skips_all_families_with_parse_error_reason(tmp_path: Path) -> None:
    texts = _base_texts()
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v1")
    files = _fake_files(tmp_path, live_idx, graph)

    report = await check_conformance(
        files,
        _published(),
        facts=None,
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
        sysml_errors=(SysmlProblem(PAY_SYSML, 12, "expected '}'"),),
    )

    assert report.summary_status == "incomplete"
    assert report.findings == ()
    assert report.drifted_parts == ()
    assert all(e.status == "skipped" for e in report.ledger)
    assert all(
        e.reason is not None
        and "Bookshop/Payments.sysml:12" in e.reason
        and "expected '}'" in e.reason
        for e in report.ledger
    )


def test_scope_conformance_report_scopes_findings_drifted_parts_ledger_and_summary() -> None:
    report = ConformanceReport(
        model_version_id=ModelVersionId("ver_1"),
        code_version="v1",
        stale=True,
        summary_status="violated",
        changed_files=("src/payments/charge.py",),
        ledger=(
            CheckLedgerEntry("realizations", "violated", None),
            CheckLedgerEntry("ways_in", "violated", None),
            CheckLedgerEntry("exits", "violated", None),
            CheckLedgerEntry("crossings", "skipped", "live index catching up to working tree"),
            CheckLedgerEntry("ties", "violated", None),
            CheckLedgerEntry("observations", "verified", None),
        ),
        findings=(
            ConformanceFinding(
                code="exit-unanswered",
                part="Shop::Payments",
                path="model/Payments.sysml",
                message="Exit at line 12 of charge_order is unanswered.",
            ),
            ConformanceFinding(
                code="way-in-unmodelled",
                part="Shop::Orders",
                path="model/Orders.sysml",
                message="Unmodelled way-in create_order.",
            ),
            ConformanceFinding(
                code="statement-unneeded",
                part="Shop::Orders",
                path="model/Orders.sysml",
                message="The @Mage::NotConnected statement is unneeded.",
            ),
            ConformanceFinding(
                code="not-covered",
                part=None,
                path="src/orphan.py",
                message="src/orphan.py is not covered.",
            ),
        ),
        drifted_parts=("Shop::Orders", "Shop::Payments"),
        untrusted_repo_text=True,
    )
    part_map = {
        "Shop::Payments": frozenset({"src/payments/charge.py"}),
        "Shop::Orders": frozenset({"src/orders/create.py"}),
    }

    # 1. Scoping to Payments keeps model-path exit-unanswered for Payments, excludes Orders/orphan
    payments_scoped = conformance_mod.scope_conformance_report(
        report, paths=["src/payments/charge.py"], part_files=part_map
    )
    assert [f.code for f in payments_scoped.findings] == ["exit-unanswered"]
    assert payments_scoped.drifted_parts == ("Shop::Payments",)
    assert payments_scoped.summary_status == "violated"
    assert dict((e.check, (e.status, e.reason)) for e in payments_scoped.ledger) == {
        "realizations": ("verified", None),
        "ways_in": ("verified", None),
        "exits": ("violated", None),
        "crossings": ("skipped", "live index catching up to working tree"),
        "ties": ("verified", None),
        "observations": ("verified", None),
    }

    # 2. Scoping to unrelated clean path leaves skipped ledger entry & returns incomplete (or clean)
    clean_part_scoped = conformance_mod.scope_conformance_report(
        report, paths=["src/pay"], part_files=part_map
    )
    assert clean_part_scoped.findings == ()
    assert clean_part_scoped.drifted_parts == ()
    assert clean_part_scoped.summary_status == "incomplete"
    assert dict((e.check, e.status) for e in clean_part_scoped.ledger) == {
        "realizations": "verified",
        "ways_in": "verified",
        "exits": "verified",
        "crossings": "skipped",
        "ties": "verified",
        "observations": "verified",
    }

    no_skips_report = replace(
        report,
        ledger=tuple(
            CheckLedgerEntry(e.check, "verified", None) if e.status == "skipped" else e
            for e in report.ledger
        ),
    )
    fully_clean = conformance_mod.scope_conformance_report(
        no_skips_report, paths=["src/payments_other/ok.py"], part_files=part_map
    )
    assert fully_clean.summary_status == "clean"
    assert fully_clean.findings == ()
    assert fully_clean.drifted_parts == ()
    assert all(e == CheckLedgerEntry(e.check, "verified", None) for e in fully_clean.ledger)

    # 3. Directory prefix matches owned code; unowned finding matches by exact path
    dir_scoped = conformance_mod.scope_conformance_report(
        no_skips_report, paths=["src/orders"], part_files=part_map
    )
    assert {f.code for f in dir_scoped.findings} == {"way-in-unmodelled", "statement-unneeded"}
    assert dir_scoped.drifted_parts == ("Shop::Orders",)
    assert {e.check: e.status for e in dir_scoped.ledger} == {
        "realizations": "verified",
        "ways_in": "violated",
        "exits": "verified",
        "crossings": "verified",
        "ties": "violated",
        "observations": "verified",
    }

    orphan_scoped = conformance_mod.scope_conformance_report(
        no_skips_report, paths=["src/orphan.py"], part_files=part_map
    )
    assert [f.code for f in orphan_scoped.findings] == ["not-covered"]
    assert orphan_scoped.drifted_parts == ()
    assert {e.check: e.status for e in orphan_scoped.ledger}["realizations"] == "violated"


async def test_marked_unstated_property_in_tla_not_flagged_source_missing(tmp_path: Path) -> None:
    from mage_core.sysml import PropertyMark

    texts = _base_texts()
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v1")
    files = _fake_files(tmp_path, live_idx, graph)
    fill_path = "Bookshop/Billing/BillingFill.tla"
    fill_text = (
        "---- MODULE BillingFill ----\n"
        "\\* @model BillingFill Billing::Billing\n"
        "\\* @model InvoiceUnique Billing::Billing\n"
        '\\* @unstated InvoiceUnique "Implicit uniqueness."\n'
        '\\* @says InvoiceUnique "No two invoices share a number."\n'
        "InvoiceUnique == TRUE\n"
        "====\n"
    )
    base_facts = _base_facts()
    facts = replace(
        base_facts,
        elements=(
            *base_facts.elements,
            _el("BookshopSpecifications", "package", SPECS_SYSML),
            _el("BookshopSpecifications::BillingInvoiceUnique", "requirement def", SPECS_SYSML),
            _el("BookshopSpecifications::billingInvoiceUnique", "requirement", SPECS_SYSML),
        ),
        references=(
            *base_facts.references,
            (
                "BookshopSpecifications::billingInvoiceUnique",
                "BookshopSpecifications::BillingInvoiceUnique",
            ),
        ),
        property_marks=(
            PropertyMark(
                "BookshopSpecifications::BillingInvoiceUnique",
                (),
                "Billing",
                "InvoiceUnique",
                "Implicit uniqueness.",
            ),
        ),
    )
    published = replace(
        _published(pass_name="verdicts"),
        documents=(
            *_published().documents,
            SysmlDocument(
                SPECS_SYSML,
                "package BookshopSpecifications {}\n",
            ),
        ),
        texts=(
            SysmlDocument(
                "Bookshop/Billing/BillingState.tla", "---- MODULE BillingState ----\n====\n"
            ),
            SysmlDocument(
                "Bookshop/Billing/Billing.tla",
                "---- MODULE Billing ----\nEXTENDS BillingFill\n====\n",
            ),
            SysmlDocument(fill_path, fill_text),
        ),
    )

    report = await check_conformance(
        files,
        published,
        facts=facts,
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
        frozen_index=live_idx,
    )

    assert [f for f in report.findings if f.code == "source-missing"] == []


@pytest.mark.parametrize(
    "sources",
    [
        (Source("docs/deleted.md", "No duplicates"),),
        (Source(BILL_PY, "def issue_invoice(order):"),),
        (Source(REQ_DOC, "Every paid order"), Source("docs/deleted.md", "No duplicates")),
    ],
    ids=["missing-file", "code-source", "multiple-sources"],
)
async def test_marked_property_with_declared_source_still_flags_source_missing(
    tmp_path: Path,
    sources: tuple[Source, ...],
) -> None:
    from mage_core.sysml import PropertyMark

    texts = _base_texts()
    graph = _base_graph()
    live_idx = _index(tmp_path, texts, version_label="v1")
    files = _fake_files(tmp_path, live_idx, graph)
    fill_path = "Bookshop/Billing/BillingFill.tla"
    fill_text = (
        "---- MODULE BillingFill ----\n"
        "\\* @model Billing Billing::Billing\n"
        "\\* @model InvoiceUnique Billing::Billing\n"
        '\\* @unstated InvoiceUnique "Implicit uniqueness."\n'
        '\\* @says InvoiceUnique "No two invoices share a number."\n'
        "InvoiceUnique == TRUE\n"
        "====\n"
    )
    base_facts = _base_facts()
    facts = replace(
        base_facts,
        elements=(
            *base_facts.elements,
            _el("BookshopSpecifications", "package", SPECS_SYSML),
            _el(
                "BookshopSpecifications::BillingInvoiceUnique",
                "requirement def",
                SPECS_SYSML,
                sources=sources,
            ),
            _el("BookshopSpecifications::billingInvoiceUnique", "requirement", SPECS_SYSML),
        ),
        references=(
            *base_facts.references,
            (
                "BookshopSpecifications::billingInvoiceUnique",
                "BookshopSpecifications::BillingInvoiceUnique",
            ),
        ),
        property_marks=(
            PropertyMark(
                "BookshopSpecifications::BillingInvoiceUnique",
                (),
                "Billing",
                "InvoiceUnique",
                "Implicit uniqueness.",
            ),
        ),
    )
    published = replace(
        _published(pass_name="verdicts"),
        documents=(
            *_published().documents,
            SysmlDocument(SPECS_SYSML, "package BookshopSpecifications {}\n"),
        ),
        texts=(
            SysmlDocument(
                "Bookshop/Billing/BillingState.tla", "---- MODULE BillingState ----\n====\n"
            ),
            SysmlDocument(
                "Bookshop/Billing/Billing.tla",
                "---- MODULE Billing ----\nEXTENDS BillingFill\n====\n",
            ),
            SysmlDocument(fill_path, fill_text),
        ),
    )

    report = await check_conformance(
        files,
        published,
        facts=facts,
        changed_files=(),
        texts=texts,
        live_index=live_idx,
        live_graph=graph,
        frozen_graph=graph,
        frozen_index=live_idx,
    )

    missing = [f for f in report.findings if f.code == "source-missing"]
    assert len(missing) == 1
    assert missing[0].path == SPECS_SYSML
