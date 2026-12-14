"""Tests for specification evidence (`spec_evidence.py`): persisted merged callee verdict
summaries across restarts, open obligations and not-kept preservation, and explicit
`unavailable` reporting when summaries are absent or stale."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.sysml import ElementKind, ModelElement, ModelFacts, Perform, SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.specs import FakeSpecChecker
from mage_modeling.derivation.spec_evidence import specification_text
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.recipe import PartRef, Turn
from mage_modeling.specs.checked import FULL
from mage_modeling.stages.results import SpecificationResult

BILLING_CODE = "services/billing.py"
PAYMENTS_CODE = "services/payments.py"
BILLING_FILL = "Bookshop/Billing/BillingFill.tla"
BILLING_STATE = "Bookshop/Billing/BillingState.tla"
BILLING_RUN = "Bookshop/Billing/Billing.tla"
BILLING_CFG = "Bookshop/Billing/Billing.cfg"
PAYMENTS_PART = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)

DOCS = (
    SysmlDocument("Bookshop.sysml", "package Bookshop;"),
    SysmlDocument("Bookshop/Billing.sysml", "package Billing;"),
    SysmlDocument("Bookshop/Payments.sysml", "package Payments;"),
)


def _elem(
    qualified_name: str,
    kind: ElementKind,
    document: str,
    doc: str | None = None,
    realizations: tuple[str, ...] = (),
) -> ModelElement:
    return ModelElement(
        qualified_name=qualified_name,
        kind=kind,
        document=document,
        doc=doc,
        element_id=None,
        realizations=realizations,
        unassigned=(),
    )


FACTS = ModelFacts(
    elements=(
        _elem("Bookshop", "package", "Bookshop.sysml"),
        _elem("Bookshop::Bookshop", "part def", "Bookshop.sysml", "Bookshop."),
        _elem("Billing", "package", "Bookshop/Billing.sysml"),
        _elem(
            "Billing::Billing", "part def", "Bookshop/Billing.sysml", "Billing.", (BILLING_CODE,)
        ),
        _elem("Payments", "package", "Bookshop/Payments.sysml"),
        _elem(
            "Payments::Payments",
            "part def",
            "Bookshop/Payments.sysml",
            "Payments.",
            (PAYMENTS_CODE,),
        ),
    ),
    libraries=frozenset(),
    performs=(
        Perform(
            name="Payments::Payments::pay",
            performer="Payments::Payments",
            action="Actions::Pay",
            bindings=(),
        ),
    ),
)

GRAPH = CodeGraph(
    nodes=(
        GraphNode("p_fn", "pay()", "function", "python", PAYMENTS_CODE, 1),
        GraphNode("b_fn", "bill()", "function", "python", BILLING_CODE, 1),
    ),
    relations=(GraphRelation("p_fn", "b_fn", "calls"),),
)

BILLING_FILL_TEXT = """\
---- MODULE BillingFill ----
EXTENDS BillingState
\\* @model InvoiceOnce Billing::Billing
\\* @unstated InvoiceOnce "Invoices are unique."
\\* @says InvoiceOnce "Invoices are unique."
agentVars == <<>>
AgentInit == TRUE
AgentNext == FALSE
InvoiceOnce == TRUE
====
"""

BILLING_STATE_TEXT = "---- MODULE BillingState ----\n====\n"
BILLING_RUN_TEXT = """\
---- MODULE Billing ----
EXTENDS BillingFill
====
"""
BILLING_CFG_TEXT = "SPECIFICATION Spec\nINVARIANT InvoiceOnce\n"


def _turn() -> Turn:
    return Turn(
        instructions="Specify.",
        rubric="Review.",
        result_type=SpecificationResult,
        writable=lambda part: (f"/{part.path}/*Fill.tla",),
        message=lambda part, facts, instruction: "Go.",
        evidence=("specification",),
    )


def _write_checkout(checkout: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = checkout / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


async def _setup_env(tmp_path: Path, fill_text: str = BILLING_FILL_TEXT):
    kept = (BILLING_CODE, PAYMENTS_CODE)
    run_files = FakeRunFiles(
        tmp_path / "data",
        kept=kept,
        code=kept,
        uses=((PAYMENTS_CODE, BILLING_CODE),),
        graph=GRAPH,
        digests={path: hashlib.sha256(b"").hexdigest() for path in kept},
    )
    frozen = await run_files.freeze("repo_a", "run_1")
    run_dir = await run_files.run_dir("repo_a", "run_1")
    checkout = tmp_path / "checkout"
    spec_files = {
        BILLING_STATE: BILLING_STATE_TEXT,
        BILLING_RUN: BILLING_RUN_TEXT,
        BILLING_CFG: BILLING_CFG_TEXT,
        BILLING_FILL: fill_text,
    }
    _write_checkout(checkout, spec_files)
    return run_files, frozen, run_dir, checkout, spec_files


def _reader() -> FakeFileReader:
    return FakeFileReader(FakeDisk(FakeClock(datetime(2026, 12, 5, tzinfo=UTC))))


async def test_specification_text_uses_persisted_callee_verdict_when_cache_empty(
    tmp_path: Path,
) -> None:
    from mage_modeling.derivation.spec_evidence import (
        callee_input_digest,
        callee_verdict_path,
        persist_callee_verdicts,
    )

    run_files, frozen, run_dir, checkout, spec_files = await _setup_env(tmp_path)
    specs = tuple(SysmlDocument(p, t) for p, t in sorted(spec_files.items()))

    # Warm SpecChecks as wave 0 would have done, then persist at wave boundary.
    checker = FakeSpecChecker()
    warm = SpecChecks(checker, run_files, _reader(), FULL)
    # Populate reading and run caches via spec_inputs(run=True)
    await warm.spec_inputs(specs, FACTS, frozen, "", generator=None, within="Bookshop/Billing")
    await persist_callee_verdicts(
        run_files, run_dir, warm, specs, FACTS, frozen, None, ("Bookshop/Billing",)
    )

    # Simulate engine restart / cache eviction with a brand-new empty SpecChecks.
    cold = SpecChecks(checker, run_files, _reader(), FULL)
    text = await specification_text(
        run_files, cold, _turn(), PAYMENTS_PART, DOCS, FACTS, frozen, checkout
    )

    assert callee_input_digest("Billing", BILLING_FILL, specs)
    assert (run_dir / callee_verdict_path("Billing")).is_file()
    assert "Billing::Billing" in text
    assert "verdict_status: verified" in text
    assert "InvoiceOnce" in text


async def test_specification_text_reports_unavailable_when_persisted_summary_missing(
    tmp_path: Path,
) -> None:
    run_files, frozen, _run_dir, checkout, _spec_files = await _setup_env(tmp_path)
    cold = SpecChecks(FakeSpecChecker(), run_files, _reader(), FULL)

    text = await specification_text(
        run_files, cold, _turn(), PAYMENTS_PART, DOCS, FACTS, frozen, checkout
    )

    assert "Billing::Billing" in text
    assert "verdict_status: unavailable" in text
    callee_section = text.split("Merged callee specifications")[1]
    assert "unchecked" not in callee_section
    assert "verified" not in callee_section


async def test_specification_text_reports_unavailable_on_input_digest_mismatch(
    tmp_path: Path,
) -> None:
    from mage_modeling.derivation.spec_evidence import persist_callee_verdicts

    run_files, frozen, run_dir, checkout, spec_files = await _setup_env(tmp_path)
    specs = tuple(SysmlDocument(p, t) for p, t in sorted(spec_files.items()))
    warm = SpecChecks(FakeSpecChecker(), run_files, _reader(), FULL)
    await warm.spec_inputs(specs, FACTS, frozen, "", generator=None, within="Bookshop/Billing")
    await persist_callee_verdicts(
        run_files, run_dir, warm, specs, FACTS, frozen, None, ("Bookshop/Billing",)
    )

    # Mutate BillingFill.tla in checkout so its input digest no longer matches persisted summary.
    (checkout / BILLING_FILL).write_text(
        BILLING_FILL_TEXT + "\\* modified after wave\n", encoding="utf-8"
    )
    cold = SpecChecks(FakeSpecChecker(), run_files, _reader(), FULL)

    text = await specification_text(
        run_files, cold, _turn(), PAYMENTS_PART, DOCS, FACTS, frozen, checkout
    )

    assert "Billing::Billing" in text
    assert "verdict_status: unavailable" in text
    callee_section = text.split("Merged callee specifications")[1]
    assert "unchecked" not in callee_section
    assert "verified" not in callee_section


async def test_specification_text_preserves_open_obligations_and_not_kept_callee_status(
    tmp_path: Path,
) -> None:
    from mage_modeling.derivation.spec_evidence import persist_callee_verdicts

    open_fill = BILLING_FILL_TEXT.replace(
        "====",
        '\\* @open spec-step-unreached Bookshop/Billing/BillingFill.tla "step not reached"\n====',
    )
    run_files, frozen, run_dir, checkout, spec_files = await _setup_env(
        tmp_path, fill_text=open_fill
    )
    specs = tuple(SysmlDocument(p, t) for p, t in sorted(spec_files.items()))
    warm = SpecChecks(FakeSpecChecker(), run_files, _reader(), FULL)
    await warm.spec_inputs(specs, FACTS, frozen, "", generator=None, within="Bookshop/Billing")
    await persist_callee_verdicts(
        run_files, run_dir, warm, specs, FACTS, frozen, None, ("Bookshop/Billing",)
    )

    cold = SpecChecks(FakeSpecChecker(), run_files, _reader(), FULL)
    text_open = await specification_text(
        run_files, cold, _turn(), PAYMENTS_PART, DOCS, FACTS, frozen, checkout
    )
    assert "verdict_status: open_obligations" in text_open
    assert "spec-step-unreached" in text_open

    # Now test @not-kept retained stub/Fill status
    not_kept_fill = BILLING_FILL_TEXT.replace(
        "====",
        '\\* @not-kept "Agent spec failed SANY; stub kept."\n====',
    )
    _write_checkout(checkout, {BILLING_FILL: not_kept_fill})
    specs_nk = tuple(
        SysmlDocument(p, not_kept_fill if p == BILLING_FILL else t)
        for p, t in sorted(spec_files.items())
    )
    await persist_callee_verdicts(
        run_files, run_dir, cold, specs_nk, FACTS, frozen, None, ("Bookshop/Billing",)
    )
    text_nk = await specification_text(
        run_files, cold, _turn(), PAYMENTS_PART, DOCS, FACTS, frozen, checkout
    )
    assert "verdict_status: not_kept" in text_nk
    assert "Agent spec failed SANY; stub kept." in text_nk
