"""Integration of cache-independent pre-TLC turn_checks and collect_owed_items."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation
from mage_core.runfiles import MAX_EXAMPLES, relation_examples
from mage_core.specs import SpecRun
from mage_core.sysml import SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.modelstore import FakeModelStore
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.specs import FakeSpecChecker
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling.derivation.checking import Checks, collect_owed_items
from mage_modeling.derivation.gating import Gate
from mage_modeling.derivation.plan import Plan
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.turn_evidence import Evidence
from mage_modeling.derivation.writing import Writable
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import PartRef
from mage_modeling.specs.checked import FULL
from mage_modeling.stages import RECIPE, STAGES

T0 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)

BOOKSHOP_SYSML = """\
package Bookshop {
    part def Bookshop {
        doc /* Sells books. */
        part billing : Billing::Billing;
        part payments : Payments::Payments;
    }
}
"""
BILLING_SYSML = """\
package Billing {
    part def Billing {
        doc /* Bills orders. */
        @Mage::Realization { path = "services/billing.py"; }
        action def IssueInvoice {
            doc /* Issues an invoice. */
        }
        perform action issue : IssueInvoice;
    }
}
"""
PAYMENTS_SYSML = """\
package Payments {
    part def Payments {
        doc /* Takes payments. */
        @Mage::Realization { path = "services/payments/**"; }
        part checkout : Checkout;
        part gateway : Gateway::Gateway;
    }
    part def Checkout {
        doc /* Checkout flow. */
        @Mage::Realization { path = "services/payments/checkout.py"; }
    }
}
"""
GATEWAY_SYSML = """\
package Gateway {
    part def Gateway {
        doc /* Payment gateway. */
        @Mage::Realization { path = "services/payments/gateway.py"; }
    }
}
"""
BILLING_STATE_TLA = "---- MODULE BillingState ----\nVARIABLES step_IssueInvoice\n====\n"
BILLING_TLA = (
    "---- MODULE Billing ----\n"
    "EXTENDS BillingFill\n"
    "\\* @model Billing Billing::Billing\n"
    "\\* @model step_IssueInvoice Billing::IssueInvoice\n"
    "\\* @model IssueInvoice_issue Billing::IssueInvoice\n"
    "IssueInvoice_issue == step_IssueInvoice' = 1\n"
    "ModelNext == IssueInvoice_issue\n"
    "====\n"
)
BILLING_FILL_TLA = (
    "---- MODULE BillingFill ----\n"
    "EXTENDS BillingState\n"
    "agentVars == <<>>\n"
    "AgentInit == TRUE\n"
    "AgentNext == FALSE\n"
    "====\n"
)
BILLING_CFG = "SPECIFICATION Spec\n"


def _build_env(
    tmp_path: Path,
    *,
    graph: CodeGraph | None = None,
    code: frozenset[str] = frozenset({"services/billing.py"}),
    specs: FakeSpecChecker | None = None,
) -> tuple[Checks, Writable, FakeRunFiles]:
    plan = Plan(STAGES, RECIPE, frozenset({"mage-spec-generation", "mage-code-analysis"}))
    resolved_graph = graph or CodeGraph((), ())
    run_files = FakeRunFiles(
        tmp_path / "runfiles",
        kept=code,
        code=code,
        relations=relation_examples(resolved_graph),
        graph=resolved_graph,
        digests={path: hashlib.sha256(b"").hexdigest() for path in sorted(code)},
    )
    clock = FakeClock(T0)
    disk = FakeDisk(clock)
    for path in sorted(code):
        disk.write(path, b"")
    reader = FakeFileReader(disk)
    sysml = FakeSysmlTool()
    spec_checker = specs or FakeSpecChecker()
    spec_checks = SpecChecks(spec_checker, run_files, reader, FULL)
    writable = Writable(run_files, sysml, spec_checks)
    checks = Checks(
        FakeModelStore(tmp_path / "models", clock=clock),
        run_files,
        sysml,
        FakeRepositoryStore(),
        reader,
        plan,
        spec_checks,
        writable,
    )
    return checks, writable, run_files


async def test_turn_checks_and_collect_owed_items_ignore_warmed_tlc_cache(tmp_path: Path) -> None:
    specs = FakeSpecChecker()
    specs.answer(
        "Billing",
        "Billing",
        SpecRun("Billing", "error", None, None, (), {}, 0, 0, 0, 0.1, "warmed tlc failure"),
    )
    checks, writable, run_files = _build_env(tmp_path, specs=specs)
    frozen = await run_files.freeze("repo_a", "run_1")
    checkout = tmp_path / "checkout"
    await run_files.write_model_files(
        checkout,
        (
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument("Bookshop.sysml", BOOKSHOP_SYSML),
            SysmlDocument("Bookshop/Billing.sysml", BILLING_SYSML),
            SysmlDocument("Bookshop/Payments.sysml", PAYMENTS_SYSML),
            SysmlDocument("Bookshop/Payments/Gateway.sysml", GATEWAY_SYSML),
            SysmlDocument("Bookshop/Billing/BillingState.tla", BILLING_STATE_TLA),
            SysmlDocument("Bookshop/Billing/Billing.tla", BILLING_TLA),
            SysmlDocument("Bookshop/Billing/BillingFill.tla", BILLING_FILL_TLA),
            SysmlDocument("Bookshop/Billing/Billing.cfg", BILLING_CFG),
        ),
    )
    one = next(p for p in RECIPE.passes if p.name == "specification")
    turn = STAGES["specification"].after
    assert turn is not None
    part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)

    # Warm SpecChecks._runs as `submit` would.
    warmed_problems, _, _ = await checks.turn_checks(
        turn,
        one,
        part,
        (),
        frozen,
        {},
        folder="",
        checkout=checkout,
        tlc=True,
    )
    assert any(p.code == "spec-check-error" for p in warmed_problems)

    # `tlc=False, cached_tlc=True` still sees the warmed run (backward compatible).
    cached_problems, _, _ = await checks.turn_checks(
        turn,
        one,
        part,
        (),
        frozen,
        {},
        folder="",
        checkout=checkout,
        tlc=False,
        cached_tlc=True,
    )
    assert any(p.code == "spec-check-error" for p in cached_problems)

    # `tlc=False, cached_tlc=False` and `tlc="none"` MUST ignore `_runs`.
    uncached_problems, _, _ = await checks.turn_checks(
        turn,
        one,
        part,
        (),
        frozen,
        {},
        folder="",
        checkout=checkout,
        tlc=False,
        cached_tlc=False,
    )
    assert not any(p.code == "spec-check-error" for p in uncached_problems)

    none_problems, _, _ = await checks.turn_checks(
        turn,
        one,
        part,
        (),
        frozen,
        {},
        folder="",
        checkout=checkout,
        tlc="none",
    )
    assert none_problems == uncached_problems

    # `collect_owed_items` never sees `spec-check-error` from warmed TLC cache.
    page = await collect_owed_items(
        checks,
        writable,
        turn,
        one,
        part,
        (),
        frozen,
        {},
        "",
        checkout,
        stage="specification",
    )
    assert page.status == "ok"
    assert page.computed_without == ("tlc",)
    assert not any(item.code == "spec-check-error" for item in page.items)


async def test_collect_owed_items_surfaces_paginated_examples_past_max_examples(
    tmp_path: Path,
) -> None:
    nodes = tuple(
        GraphNode(
            f"c{n}",
            f"pay_{n:02d}()",
            "function",
            "python",
            "services/payments/checkout.py",
            n,
        )
        for n in range(1, 8)
    ) + tuple(
        GraphNode(
            f"g{n}",
            f"gw_{n:02d}()",
            "function",
            "python",
            "services/payments/gateway.py",
            n,
        )
        for n in range(1, 8)
    )
    rels = tuple(GraphRelation(f"c{n}", f"g{n}", "calls") for n in range(1, 8))
    code = frozenset(
        {"services/billing.py", "services/payments/checkout.py", "services/payments/gateway.py"}
    )
    checks, writable, run_files = _build_env(
        tmp_path,
        graph=CodeGraph(nodes, rels),
        code=code,
    )
    frozen = await run_files.freeze("repo_a", "run_1")
    checkout = tmp_path / "checkout"
    await run_files.write_model_files(
        checkout,
        (
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument("Bookshop.sysml", BOOKSHOP_SYSML),
            SysmlDocument("Bookshop/Billing.sysml", BILLING_SYSML),
            SysmlDocument("Bookshop/Payments.sysml", PAYMENTS_SYSML),
            SysmlDocument("Bookshop/Payments/Gateway.sysml", GATEWAY_SYSML),
        ),
    )
    one = next(p for p in RECIPE.passes if p.name == "structure")
    turn = STAGES["structure"].after
    assert turn is not None
    part = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)

    page1 = await collect_owed_items(
        checks,
        writable,
        turn,
        one,
        part,
        ("Gateway",),
        frozen,
        {},
        "",
        checkout,
        stage="structure",
        example_offset=0,
        example_limit=MAX_EXAMPLES,
    )
    page2 = await collect_owed_items(
        checks,
        writable,
        turn,
        one,
        part,
        ("Gateway",),
        frozen,
        {},
        "",
        checkout,
        stage="structure",
        example_offset=MAX_EXAMPLES,
        example_limit=MAX_EXAMPLES,
    )

    untied1 = next(i for i in page1.items if i.code == "relation-untied")
    untied2 = next(i for i in page2.items if i.code == "relation-untied")
    assert len(untied1.examples) == MAX_EXAMPLES == 5
    assert untied1.examples_total == 7
    assert untied1.examples_omitted == 2
    assert untied1.examples_next_offset == 5

    assert len(untied2.examples) == 2
    assert untied2.examples_total == 7
    assert untied2.examples_omitted == 0
    assert untied2.examples_next_offset is None
    assert len({*untied1.examples, *untied2.examples}) == 7


async def test_collect_owed_items_reports_unreadable_checkout_when_model_invalid(
    tmp_path: Path,
) -> None:
    checks, writable, run_files = _build_env(tmp_path)
    frozen = await run_files.freeze("repo_a", "run_1")
    checkout = tmp_path / "checkout"
    # Bookshop.sysml references Payments::Payments which is missing -> OpenSysML check fails.
    await run_files.write_model_files(
        checkout,
        (
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument("Bookshop.sysml", BOOKSHOP_SYSML),
            SysmlDocument("Bookshop/Billing.sysml", BILLING_SYSML),
        ),
    )
    one = next(p for p in RECIPE.passes if p.name == "behavior")
    turn = STAGES["behavior"].after
    assert turn is not None
    part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)

    page = await collect_owed_items(
        checks,
        writable,
        turn,
        one,
        part,
        (),
        frozen,
        {},
        "",
        checkout,
        stage="behavior",
    )

    assert page.status == "unreadable_checkout"
    assert page.total_count >= 1
    assert len(page.items) >= 1
    assert any(item.code == "invalid" for item in page.items)


async def test_gate_owed_items_renders_json_and_expires_cursor_on_edit_and_flags_unreadable(
    tmp_path: Path,
) -> None:
    nodes = (
        GraphNode("c1", "pay_01()", "function", "python", "services/payments/checkout.py", 1),
        GraphNode("g1", "gw_01()", "function", "python", "services/payments/gateway.py", 1),
        GraphNode("b1", "bill_01()", "function", "python", "services/billing.py", 1),
    )
    rels = (
        GraphRelation("c1", "g1", "calls"),
        GraphRelation("c1", "b1", "calls"),
    )
    code = frozenset(
        {"services/billing.py", "services/payments/checkout.py", "services/payments/gateway.py"}
    )
    plan = Plan(STAGES, RECIPE, frozenset({"mage-spec-generation", "mage-code-analysis"}))
    graph = CodeGraph(nodes, rels)
    run_files = FakeRunFiles(
        tmp_path / "runfiles",
        kept=code,
        code=code,
        relations=relation_examples(graph),
        graph=graph,
        digests={path: hashlib.sha256(b"").hexdigest() for path in sorted(code)},
    )
    clock = FakeClock(T0)
    disk = FakeDisk(clock)
    for path in sorted(code):
        disk.write(path, b"")
    reader = FakeFileReader(disk)
    sysml = FakeSysmlTool()
    spec_checks = SpecChecks(FakeSpecChecker(), run_files, reader, FULL)
    writable = Writable(run_files, sysml, spec_checks)
    models = FakeModelStore(tmp_path / "models", clock=clock)
    repos = FakeRepositoryStore()
    checks = Checks(models, run_files, sysml, repos, reader, plan, spec_checks, writable)
    gate = Gate(
        models,
        run_files,
        sysml,
        repos,
        checks,
        writable,
        Evidence(run_files, reader, sysml, spec_checks),
    )
    frozen = await run_files.freeze("repo_a", "run_1")
    checkout = tmp_path / "checkout"
    payments_missing_doc = PAYMENTS_SYSML.replace("        doc /* Checkout flow. */\n", "")
    await run_files.write_model_files(
        checkout,
        (
            SysmlDocument(MAGE_FILE, MAGE_SYSML),
            SysmlDocument("Bookshop.sysml", BOOKSHOP_SYSML),
            SysmlDocument("Bookshop/Billing.sysml", BILLING_SYSML),
            SysmlDocument("Bookshop/Payments.sysml", payments_missing_doc),
            SysmlDocument("Bookshop/Payments/Gateway.sysml", GATEWAY_SYSML),
        ),
    )
    one = next(p for p in RECIPE.passes if p.name == "structure")
    turn = STAGES["structure"].after
    assert turn is not None
    part = PartRef("Bookshop/Payments", "Bookshop/Payments.sysml", is_root=False)

    rendered = await gate.owed_items(
        turn, one, part, ("Gateway",), frozen, {}, "", checkout, limit=1
    )
    first = json.loads(rendered)
    assert first["status"] == "ok"
    assert first["computed_without"] == ["tlc"]
    assert first["total_count"] >= 2
    assert first["next_cursor"] is not None

    # Editing a model file invalidates the cursor on the next call.
    (checkout / "Bookshop/Payments.sysml").write_text(
        PAYMENTS_SYSML + "// edited\n", encoding="utf-8"
    )
    expired = json.loads(
        await gate.owed_items(
            turn,
            one,
            part,
            ("Gateway",),
            frozen,
            {},
            "",
            checkout,
            limit=1,
            cursor=first["next_cursor"],
        )
    )
    assert expired["status"] == "cursor_expired"
    assert expired["items"] == []

    # Removing Gateway.sysml makes Payments.sysml invalid -> unreadable_checkout.
    (checkout / "Bookshop/Payments/Gateway.sysml").unlink()
    unreadable = json.loads(
        await gate.owed_items(turn, one, part, ("Gateway",), frozen, {}, "", checkout)
    )
    assert unreadable["status"] == "unreadable_checkout"
    assert unreadable["total_count"] >= 1
    assert any(item["code"] == "invalid" for item in unreadable["items"])
