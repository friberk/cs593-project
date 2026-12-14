from pathlib import Path

import pytest
from mage_core.repositories import RepositoryId
from mage_core.runfiles import NOT_USES, FrozenIndexMismatchError, RunFiles
from mage_core.testing.runfiles import FakeRunFiles, PutIndex, RunFilesContract, SeededIndex


class TestFakeRunFilesContract(RunFilesContract):
    @pytest.fixture
    def fake(self, tmp_path: Path) -> FakeRunFiles:
        return FakeRunFiles(tmp_path / "runs", indexed=())

    @pytest.fixture
    def files(self, fake: FakeRunFiles) -> RunFiles:
        return fake

    @pytest.fixture
    def put_index(self, fake: FakeRunFiles) -> PutIndex:
        async def put(repository_id: RepositoryId, seed: SeededIndex) -> None:
            fake.indexed = (fake.indexed or set()) | {repository_id}
            fake.graph_text = seed.graph_text
            fake.report_text = seed.report
            fake.version_label = seed.version_label
            fake.kept = seed.kept
            fake.code = seed.code
            fake.tests = seed.tests
            fake.manifest = dict(seed.manifest)
            fake.digests = seed.resolved_digests
            fake.graph_sha256 = seed.resolved_graph_sha256
            fake.file_relations = seed.relation_facts
            fake.file_nodes = seed.file_nodes
            fake.graph = seed.code_graph
            fake.file_uses = frozenset(
                (r.source_file, r.target_file)
                for r in seed.relation_facts
                if r.relation not in NOT_USES
            )

        return put


async def test_fake_run_files_freeze_fails_closed_when_digests_is_none(tmp_path: Path) -> None:
    files = FakeRunFiles(tmp_path / "runs")

    with pytest.raises(FrozenIndexMismatchError):
        await files.freeze("r1", "run_1")


async def test_fake_run_files_freeze_and_frozen_fail_closed_when_graph_sha256_invalid(
    tmp_path: Path,
) -> None:
    files = FakeRunFiles(tmp_path / "runs", digests={}, graph_sha256=None)

    with pytest.raises(FrozenIndexMismatchError):
        await files.freeze("r1", "run_1")

    valid = FakeRunFiles(tmp_path / "runs_ok", digests={})
    frozen = await valid.freeze("r1", "run_1")
    frozen.graph_file.write_text('{"changed": true}', encoding="utf-8")
    with pytest.raises(FrozenIndexMismatchError):
        await valid.frozen("r1", "run_1")
