from pathlib import Path

import pytest
from mage_core.drafts import (
    DesignDraftStore,
    DraftCheckReceipt,
    DraftConflict,
    DraftScope,
    tree_sha256,
)
from mage_core.modelstore import ModelStore, ModelVersionId
from mage_core.repositories import RepositoryId
from mage_core.testing.clock import FakeClock
from mage_core.testing.drafts import DRAFT_1, NOW, DesignDraftStoreContract, FakeDesignDraftStore
from mage_core.testing.modelstore import REPO, RUN, SEED, FakeModelStore


@pytest.fixture
def fake_models(tmp_path: Path) -> FakeModelStore:
    return FakeModelStore(tmp_path / "turns", clock=FakeClock(NOW))


@pytest.fixture
def fake_drafts(tmp_path: Path, fake_models: FakeModelStore) -> FakeDesignDraftStore:
    return FakeDesignDraftStore(tmp_path / "drafts", clock=FakeClock(NOW), models=fake_models)


class TestFakeDesignDraftStoreContract(DesignDraftStoreContract):
    @pytest.fixture
    def draft_store(self, fake_drafts: FakeDesignDraftStore) -> DesignDraftStore:
        return fake_drafts

    @pytest.fixture
    def model_store(self, fake_models: FakeModelStore) -> ModelStore:
        return fake_models


async def test_fake_commit_reconcile_enforces_newest_published_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = FakeModelStore(tmp_path / "turns", clock=FakeClock(NOW))
    drafts = FakeDesignDraftStore(tmp_path / "drafts", clock=FakeClock(NOW), models=models)
    await models.begin_run(REPO, RUN, seed=[SEED])
    v1 = await models.publish(REPO, RUN, "system", code_version="cv-1")

    opened = await drafts.open_draft(
        REPO, DRAFT_1, title="Race check", seed=[SEED], base_version_id=v1.id
    )
    sha = tree_sha256(opened.tree)
    await drafts.record_draft_check(
        REPO,
        DRAFT_1,
        receipt=DraftCheckReceipt(
            tree_sha256=sha,
            valid=True,
            problems_count=0,
            tlc_violated=0,
            tlc_unchecked=0,
            checked_at=NOW,
            summary_json="{}",
        ),
        planned_scope=DraftScope(),
    )
    await drafts.approve_draft(REPO, DRAFT_1, approved_tree_sha=sha, approved_by="alice")

    # Simulate newest published version advancing ahead of `current()` (matching SQLite race)
    def _ahead_versions(_rid: RepositoryId) -> tuple[ModelVersionId, ...]:
        return (ModelVersionId("v-ahead"), v1.id)

    monkeypatch.setattr(models, "versions", _ahead_versions)
    with pytest.raises(DraftConflict):
        await drafts.commit_reconcile(
            REPO,
            DRAFT_1,
            merged_tree=opened.tree,
            code_version="cv-2",
            checked_version_id=v1.id,
        )
