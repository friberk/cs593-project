"""Indexing and freezing the toy repository: graphify marks both test files (`FrozenIndex.tests`),
keeps `docs/requirements.md` as a non-code file, and records the tests' calls into
`services/billing.py` and `services/payments/`."""

from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.index.model import VersionLabel
from mage_core.runfiles import FrozenIndex
from mage_core.testing.index.store import an_index
from mage_indexing.graphify_adapter import build_index, read_graph
from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.index.store import FsIndexStore
from mage_infra.runfiles.fs import FsRunFiles
from mage_infra.testing.toy_repo import ToyIndex, write_toy_repo

pytestmark = pytest.mark.filterwarnings("ignore:stat index switched from cache root:RuntimeWarning")


async def test_freezing_the_indexed_toy_marks_both_test_files_and_keeps_requirements(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "toy"
    write_toy_repo(repo)
    work = tmp_path / "work"
    layout = RepoMageLayout(repo)
    layout.root.mkdir(exist_ok=True)
    ensure_mage_gitignore(layout.root)
    layout.index.mkdir(exist_ok=True)
    report = build_index(repo, layout.index, on_phase=lambda phase: None)
    record = replace(
        an_index("repo_toy"),
        version_label=VersionLabel("toy"),
        kept=tuple(sorted(report.walk.kept)),
        report_sha256=report.report_sha256,
        manifest_sha256=report.manifest_sha256,
        digests_sha256=report.digests_sha256,
        graph_sha256=report.graph_sha256,
    )

    async def repo_dir(_repository_id: str) -> Path:
        return repo

    indexes = FsIndexStore(repo_dir)
    await indexes.put(record)

    frozen = await FsRunFiles(work, indexes, repo_dir=repo_dir).freeze("repo_toy", "run_1")

    assert frozen.tests == frozenset({"tests/test_billing.py", "tests/test_payments.py"})
    assert frozen.tests <= frozen.code
    assert "docs/requirements.md" in frozen.kept
    assert "docs/requirements.md" not in frozen.code


def test_the_indexed_toy_graph_holds_the_tests_calls_into_billing_and_payments(
    toy_index: ToyIndex,
) -> None:
    graph = read_graph(toy_index.graph_file)
    nodes = {node.id: node for node in graph.nodes}
    calls = {
        (nodes[r.source].file, nodes[r.target].file, nodes[r.target].label)
        for r in graph.relations
        if r.relation == "calls" and r.source in nodes and r.target in nodes
    }

    assert ("tests/test_billing.py", "services/billing.py", "issue_invoice()") in calls
    assert ("tests/test_payments.py", "services/payments/api.py", "charge_order()") in calls
    assert ("tests/test_payments.py", "services/payments/refunds.py", "refund()") in calls


async def test_the_code_graph_of_the_indexed_toy_has_its_45_nodes_and_every_relation(
    tmp_path: Path, toy_index: ToyIndex
) -> None:
    raw = read_graph(toy_index.graph_file)
    frozen = FrozenIndex(
        version_label="toy",
        kept=toy_index.kept,
        code=frozenset(),
        graph_file=toy_index.graph_file,
        report_file=toy_index.report_file,
        manifest={},
        digests=toy_index.digests,
    )

    async def repo_dir(_repository_id: str) -> Path:
        return toy_index.repository

    graph = await FsRunFiles(tmp_path, FsIndexStore(repo_dir), repo_dir=repo_dir).code_graph(frozen)

    assert len(graph.nodes) == 45
    assert [n.id for n in graph.nodes] == [n.id for n in raw.nodes]
    assert len(graph.relations) == len(raw.relations)
    billing = next(n for n in graph.nodes if n.label == "issue_invoice()")
    assert (billing.file, billing.kind, billing.language) == (
        "services/billing.py",
        "function",
        "python",
    )
