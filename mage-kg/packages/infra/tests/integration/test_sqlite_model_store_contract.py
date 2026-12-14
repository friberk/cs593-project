from pathlib import Path

import pytest
from mage_core.modelstore import ModelStore, ModelVersionId
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.testing.clock import FakeClock
from mage_core.testing.modelstore import NOW, ModelStoreContract, PublishedVersions
from mage_infra.fs.layout import RepoMageLayout
from mage_infra.modelstore import SqliteModelStore
from mage_infra.modelstore.sqlite import versions


class TestSqliteModelStoreContract(ModelStoreContract):
    @pytest.fixture
    def store(self, tmp_path: Path) -> ModelStore:
        repos_root = tmp_path / "repos"
        work_root = tmp_path / "work"

        async def resolve_repo(repository_id: RepositoryId) -> Path:
            if repository_id == "missing":
                raise RepositoryNotFound(repository_id)
            folder = repos_root / repository_id
            folder.mkdir(parents=True, exist_ok=True)
            return folder

        return SqliteModelStore(
            repo_dir=resolve_repo,
            work_dir=lambda repository_id: work_root / repository_id,
            clock=FakeClock(NOW),
        )

    @pytest.fixture
    def published_versions(self, tmp_path: Path) -> PublishedVersions:
        def listed(repository_id: RepositoryId) -> tuple[ModelVersionId, ...]:
            history = RepoMageLayout(tmp_path / "repos" / repository_id).history
            return tuple(ModelVersionId(version_id) for version_id, _, _ in versions(history))

        return listed
