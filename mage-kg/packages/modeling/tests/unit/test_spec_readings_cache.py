"""Cache-independent pre-TLC mode on SpecChecks."""

from datetime import UTC, datetime
from pathlib import Path

from mage_core.specs import SpecLogContext, SpecRun
from mage_core.sysml import ModelElement, ModelFacts, SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.specs import FakeSpecChecker
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.recipe import PartRef
from mage_modeling.specs.checked import FULL

BILLING_STATE = SysmlDocument(
    "Bookshop/Billing/BillingState.tla",
    "---- MODULE BillingState ----\nVARIABLES step_Issue\n====\n",
)
BILLING_TLA = SysmlDocument(
    "Bookshop/Billing/Billing.tla",
    "---- MODULE Billing ----\n"
    "EXTENDS BillingFill\n"
    "\\* @model Billing Billing::Billing\n"
    "\\* @model step_Issue Billing::Issue\n"
    "\\* @model Issue_do Billing::Issue\n"
    "Issue_do == step_Issue' = 1\n"
    "ModelNext == Issue_do\n"
    "====\n",
)
BILLING_FILL = SysmlDocument(
    "Bookshop/Billing/BillingFill.tla",
    "---- MODULE BillingFill ----\n"
    "EXTENDS BillingState\n"
    "agentVars == <<>>\n"
    "AgentInit == TRUE\n"
    "AgentNext == FALSE\n"
    "====\n",
)
BILLING_CFG = SysmlDocument(
    "Bookshop/Billing/Billing.cfg",
    "SPECIFICATION Spec\n",
)
SPEC_FILES = (BILLING_STATE, BILLING_TLA, BILLING_FILL, BILLING_CFG)
FACTS = ModelFacts(
    elements=(
        ModelElement(
            "Billing::Billing",
            "part def",
            "Bookshop/Billing.sysml",
            "Bills orders.",
            None,
            ("services/billing.py",),
            (),
        ),
        ModelElement(
            "Billing::Issue",
            "action def",
            "Bookshop/Billing.sysml",
            "Issues invoice.",
            None,
            (),
            (),
        ),
    ),
    libraries=frozenset(),
)


async def test_spec_inputs_ignores_warmed_runs_cache_when_cached_tlc_false_or_tlc_none(
    tmp_path: Path,
) -> None:
    specs = FakeSpecChecker()
    specs.answer(
        "Billing",
        "Billing",
        SpecRun("Billing", "error", None, None, (), {}, 0, 0, 0, 0.1, "cached error"),
    )
    run_files = FakeRunFiles(tmp_path, digests={})
    frozen = await run_files.freeze("repo_a", "run_1")
    reader = FakeFileReader(FakeDisk(FakeClock(datetime(2026, 12, 5, tzinfo=UTC))))
    spec_checks = SpecChecks(specs, run_files, reader, FULL)
    own_part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)

    warmed = await spec_checks.spec_inputs(
        SPEC_FILES,
        FACTS,
        frozen,
        "",
        generator=None,
        within="Bookshop/Billing",
        own_part=own_part,
        tlc=True,
    )
    assert warmed is not None
    assert len(warmed.parts) == 1
    assert len(warmed.parts[0].runs) == 1

    with_cache = await spec_checks.spec_inputs(
        SPEC_FILES,
        FACTS,
        frozen,
        "",
        generator=None,
        within="Bookshop/Billing",
        own_part=own_part,
        tlc=False,
        cached_tlc=True,
    )
    assert with_cache is not None
    assert len(with_cache.parts[0].runs) == 1

    without_cache = await spec_checks.spec_inputs(
        SPEC_FILES,
        FACTS,
        frozen,
        "",
        generator=None,
        within="Bookshop/Billing",
        own_part=own_part,
        tlc=False,
        cached_tlc=False,
    )
    assert without_cache is not None
    assert without_cache.parts[0].runs == ()

    tlc_none = await spec_checks.spec_inputs(
        SPEC_FILES,
        FACTS,
        frozen,
        "",
        generator=None,
        within="Bookshop/Billing",
        own_part=own_part,
        tlc="none",
    )
    assert tlc_none is not None
    assert tlc_none.parts[0].runs == ()


async def test_spec_inputs_threads_log_context_to_checker(tmp_path: Path) -> None:
    specs = FakeSpecChecker()
    run_files = FakeRunFiles(tmp_path, digests={})
    frozen = await run_files.freeze("repo_a", "run_9")
    run_dir = await run_files.run_dir("repo_a", "run_9")
    reader = FakeFileReader(FakeDisk(FakeClock(datetime(2026, 12, 5, tzinfo=UTC))))
    spec_checks = SpecChecks(specs, run_files, reader, FULL)
    own_part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)

    await spec_checks.spec_inputs(
        SPEC_FILES,
        FACTS,
        frozen,
        "",
        generator=None,
        within="Bookshop/Billing",
        own_part=own_part,
        run_id="run_9",
        run_dir=run_dir,
        piece_slug="Bookshop/Billing",
    )

    assert specs.log_contexts == [
        (
            "Billing",
            "Billing",
            SpecLogContext(run_id="run_9", piece_slug="Bookshop/Billing", run_dir=run_dir),
        )
    ]
