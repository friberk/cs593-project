"""Unit tests for frozen verified reads, fallback inventory, and specification ask metadata."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mage_core.index.graph import CodeGraph, GraphNode, GraphRelation, NodeExit
from mage_core.runfiles import FrozenIndex
from mage_core.runs import RunFailure
from mage_core.sysml import ElementKind, ModelElement, ModelFacts, Source, SysmlDocument
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.specs import FakeSpecChecker
from mage_core.testing.sysml import FakeSysmlTool
from mage_modeling.derivation.part_graph import ways_of_parts
from mage_modeling.derivation.reads import case_inputs, cited_texts, other_kept_files
from mage_modeling.derivation.spec_evidence import exits_text
from mage_modeling.derivation.spec_readings import SpecChecks
from mage_modeling.derivation.turn_evidence import Evidence
from mage_modeling.library import MAGE_FILE, MAGE_SYSML
from mage_modeling.recipe import PartRef, Turn
from mage_modeling.specs import PartSpec
from mage_modeling.specs.checked import FAST
from mage_modeling.stages.results import SpecificationResult

REPO = "/repo"


def _elem(
    qualified_name: str,
    kind: ElementKind,
    document: str,
    *,
    realizations: tuple[str, ...] = (),
    sources: tuple[Source, ...] = (),
) -> ModelElement:
    return ModelElement(
        qualified_name=qualified_name,
        kind=kind,
        document=document,
        doc="Documented.",
        element_id=None,
        realizations=realizations,
        unassigned=(),
        sources=sources,
    )


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _disk_and_reader(files: dict[str, str]) -> tuple[FakeDisk, FakeFileReader]:
    disk = FakeDisk(FakeClock(datetime(2026, 12, 6, tzinfo=UTC)))
    for rel, content in files.items():
        disk.write(f"{REPO}/{rel}", content.encode("utf-8"))
    return disk, FakeFileReader(disk)


def _frozen(
    tmp_path: Path,
    *,
    kept: set[str],
    code: set[str] | None = None,
    tests: set[str] | None = None,
    digests: dict[str, str] | None = None,
    graph: CodeGraph | None = None,
) -> tuple[FakeRunFiles, FrozenIndex]:
    code_set: set[str] = set() if code is None else code
    tests_set: set[str] = set() if tests is None else tests
    files = FakeRunFiles(
        tmp_path / "runfiles",
        kept=kept,
        code=code_set,
        tests=tests_set,
        graph=graph or CodeGraph((), ()),
        digests=digests if digests is not None else {},
    )
    frozen = FrozenIndex(
        version_label="v1",
        kept=frozenset(kept),
        code=frozenset(code_set),
        graph_file=tmp_path / "graph.json",
        report_file=tmp_path / "report.md",
        manifest={},
        tests=frozenset(tests_set),
        digests=digests,
    )
    return files, frozen


async def test_case_inputs_uses_verified_reads_and_fails_closed_on_drift_or_unavailable(
    tmp_path: Path,
) -> None:
    doc_path = "docs/requirements.md"
    original = "Orders are charged once.\n"
    facts = ModelFacts(
        elements=(
            _elem(
                "BookshopRequirements::ChargedOnce",
                "requirement def",
                "Bookshop/Requirements.sysml",
                sources=(Source(doc_path, "Orders are charged once."),),
            ),
        ),
        libraries=frozenset(),
    )
    docs = (SysmlDocument("Bookshop/Requirements.sysml", "package BookshopRequirements;"),)

    _, reader = _disk_and_reader({doc_path: original})
    files, frozen = _frozen(tmp_path / "ok", kept={doc_path}, digests={doc_path: _sha(original)})
    _, texts = await case_inputs(
        files, reader, facts, docs, frozen, frozenset({"requirements"}), REPO
    )
    assert texts == {doc_path: original}

    _, drifted_reader = _disk_and_reader({doc_path: "Tampered.\n"})
    with pytest.raises(RunFailure) as drifted:
        await case_inputs(
            files, drifted_reader, facts, docs, frozen, frozenset({"requirements"}), REPO
        )
    assert drifted.value.error.type == "source-changed"

    _, missing_reader = _disk_and_reader({})
    with pytest.raises(RunFailure) as missing:
        await case_inputs(
            files, missing_reader, facts, docs, frozen, frozenset({"requirements"}), REPO
        )
    assert missing.value.error.type == "source-unavailable"


async def test_cited_texts_uses_verified_reads_and_fails_closed_on_drift_or_unavailable(
    tmp_path: Path,
) -> None:
    code_path = "services/billing.py"
    original = "def issue_invoice():\n    return 1\n"
    fill = SysmlDocument(
        "Bookshop/Billing/BillingFill.tla",
        "---- MODULE BillingFill ----\n"
        '\\* @code Issue services/billing.py issue_invoice "return 1"\n'
        "====\n",
    )
    spec = PartSpec("Billing::Billing", "Billing", (fill,), None, (), ())

    _, reader = _disk_and_reader({code_path: original})
    _, frozen = _frozen(
        tmp_path / "ok", kept={code_path}, code={code_path}, digests={code_path: _sha(original)}
    )
    assert await cited_texts(reader, (spec,), frozen, REPO) == {code_path: original}

    _, drifted_reader = _disk_and_reader({code_path: "def issue_invoice():\n    return 2\n"})
    with pytest.raises(RunFailure) as drifted:
        await cited_texts(drifted_reader, (spec,), frozen, REPO)
    assert drifted.value.error.type == "source-changed"

    _, missing_reader = _disk_and_reader({})
    with pytest.raises(RunFailure) as missing:
        await cited_texts(missing_reader, (spec,), frozen, REPO)
    assert missing.value.error.type == "source-unavailable"


async def test_ways_of_parts_uses_verified_reads_and_fails_closed_on_drift_or_unavailable(
    tmp_path: Path,
) -> None:
    billing_path = "services/billing.py"
    payments_path = "services/payments.py"
    billing_src = (
        "def issue_invoice(amount):\n"
        "    if amount <= 0:\n"
        "        raise ValueError('bad')\n"
        "    return 1\n"
    )
    payments_src = "def pay():\n    return issue_invoice(10)\n"
    facts = ModelFacts(
        elements=(
            _elem(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                realizations=(billing_path,),
            ),
            _elem(
                "Payments::Payments",
                "part def",
                "Bookshop/Payments.sysml",
                realizations=(payments_path,),
            ),
        ),
        libraries=frozenset(),
    )
    graph = CodeGraph(
        nodes=(
            GraphNode("b_fn", "issue_invoice()", "function", "python", billing_path, 1, end_line=4),
            GraphNode("p_fn", "pay()", "function", "python", payments_path, 1, end_line=2),
        ),
        relations=(GraphRelation("p_fn", "b_fn", "calls"),),
    )

    _, reader = _disk_and_reader({billing_path: billing_src, payments_path: payments_src})
    files, frozen = _frozen(
        tmp_path / "ok",
        kept={billing_path, payments_path},
        code={billing_path, payments_path},
        digests={billing_path: _sha(billing_src), payments_path: _sha(payments_src)},
        graph=graph,
    )
    ways = await ways_of_parts(files, reader, facts, frozen, REPO, ("Billing::Billing",))
    assert len(ways) == 1
    assert (billing_path, "issue_invoice") in ways[0].ways

    _, drifted_reader = _disk_and_reader(
        {billing_path: "def issue_invoice(amount):\n    return 0\n"}
    )
    with pytest.raises(RunFailure) as drifted:
        await ways_of_parts(files, drifted_reader, facts, frozen, REPO, ("Billing::Billing",))
    assert drifted.value.error.type == "source-changed"

    _, missing_reader = _disk_and_reader({})
    with pytest.raises(RunFailure) as missing:
        await ways_of_parts(files, missing_reader, facts, frozen, REPO, ("Billing::Billing",))
    assert missing.value.error.type == "source-unavailable"


async def test_exits_text_and_uncapped_turn_evidence_fail_closed_on_drift_or_unavailable(
    tmp_path: Path,
) -> None:
    billing_path = "services/billing.py"
    billing_src = (
        "def issue_invoice(amount):\n"
        "    if amount <= 0:\n"
        "        raise ValueError('bad')\n"
        "    return 1\n"
    )
    facts = ModelFacts(
        elements=(
            _elem(
                "Billing::Billing",
                "part def",
                "Bookshop/Billing.sysml",
                realizations=(billing_path,),
            ),
        ),
        libraries=frozenset(),
    )
    graph = CodeGraph(
        nodes=(
            GraphNode(
                "b_fn",
                "issue_invoice()",
                "function",
                "python",
                billing_path,
                1,
                end_line=4,
                exits=(
                    NodeExit(3, "throw", "raise ValueError('bad')"),
                    NodeExit(4, "return", "return 1"),
                ),
            ),
        ),
        relations=(),
    )
    part = PartRef("Bookshop/Billing", "Bookshop/Billing.sysml", is_root=False)

    _, ok_reader = _disk_and_reader({billing_path: billing_src})
    files, frozen = _frozen(
        tmp_path / "ok",
        kept={billing_path},
        code={billing_path},
        digests={billing_path: _sha(billing_src)},
        graph=graph,
    )
    rendered = await exits_text(files, ok_reader, part, facts, frozen, REPO)
    assert "issue_invoice" in rendered

    _, drifted_reader = _disk_and_reader(
        {billing_path: "def issue_invoice(amount):\n    return 2\n"}
    )
    with pytest.raises(RunFailure) as drifted:
        await exits_text(files, drifted_reader, part, facts, frozen, REPO)
    assert drifted.value.error.type == "source-changed"

    _, missing_reader = _disk_and_reader({})
    with pytest.raises(RunFailure) as missing:
        await exits_text(files, missing_reader, part, facts, frozen, REPO)
    assert missing.value.error.type == "source-unavailable"

    # Uncapped Evidence.evidence(..., section="exits") must also verify digests and fail closed
    checkout = tmp_path / "checkout"
    (checkout / "Bookshop").mkdir(parents=True)
    (checkout / MAGE_FILE).write_text(MAGE_SYSML, encoding="utf-8")
    (checkout / "Bookshop" / "Billing.sysml").write_text(
        "package Billing {\n"
        "  part def Billing {\n"
        '    @Mage::Realization { path = "services/billing.py"; }\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    turn = Turn(
        instructions="Specify.",
        rubric="Review.",
        result_type=SpecificationResult,
        writable=lambda p: (f"/{p.path}/*Fill.tla",),
        message=lambda p, f, i: "",
        evidence=("exits",),
    )
    sysml = FakeSysmlTool()
    ev_drifted = Evidence(
        files, drifted_reader, sysml, SpecChecks(FakeSpecChecker(), files, drifted_reader, FAST)
    )
    with pytest.raises(RunFailure) as ev_err:
        await ev_drifted.evidence(turn, part, frozen, REPO, checkout, section="exits")
    assert ev_err.value.error.type == "source-changed"


def test_other_kept_files_computes_complete_fallback_inventory_independent_of_listed_documents(
    tmp_path: Path,
) -> None:
    many_docs = {f"docs/doc_{i:03d}.md" for i in range(210)}
    configs = {"config/application.yaml", "pom.xml", "schema.sql", "Dockerfile"}
    code = {"src/App.java", "tests/AppTest.java"}
    binaries = {"assets/logo.png", "gradle/wrapper/gradle-wrapper.jar", "fonts/app.woff2"}
    kept = many_docs | configs | code | binaries
    # Simulate listed_documents truncation at 200 (docs/doc_000.md .. docs/doc_199.md)
    read_files = tuple(sorted(many_docs)[:200])

    frozen = FrozenIndex(
        version_label="v1",
        kept=frozenset(kept),
        code=frozenset(code),
        graph_file=tmp_path / "graph.json",
        report_file=tmp_path / "report.md",
        manifest={},
        tests=frozenset({"tests/AppTest.java"}),
        digests={},
    )

    fallback = other_kept_files(frozen, read_files)

    expected_remaining_docs = tuple(sorted(many_docs)[200:])
    assert set(configs) <= set(fallback)
    assert set(expected_remaining_docs) <= set(fallback)
    assert not (set(code) & set(fallback))
    assert not (set(read_files) & set(fallback))
    assert not (set(binaries) & set(fallback))
    assert fallback == tuple(sorted((*configs, *expected_remaining_docs)))
    assert len(fallback) == 4 + 10
