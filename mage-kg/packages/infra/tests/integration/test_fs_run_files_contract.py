from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from mage_core.repositories import RepositoryId
from mage_core.runfiles import RunFiles
from mage_core.testing.runfiles import PutIndex, RunFilesContract, SeededIndex
from mage_infra.index.store import FsIndexStore
from mage_infra.runfiles.fs import FsRunFiles

type SeedIndex = Callable[[Path, str, SeededIndex], Awaitable[None]]


class TestFsRunFilesContract(RunFilesContract):
    @staticmethod
    def _repo_dir(tmp_path: Path) -> Callable[[RepositoryId], Awaitable[Path]]:
        async def resolve(repository_id: RepositoryId) -> Path:
            return tmp_path / "repos" / repository_id

        return resolve

    @pytest.fixture
    def files(self, tmp_path: Path) -> RunFiles:
        repo_dir = self._repo_dir(tmp_path)
        return FsRunFiles(tmp_path / "work", FsIndexStore(repo_dir), repo_dir=repo_dir)

    @pytest.fixture
    def put_index(self, tmp_path: Path, seed_index: SeedIndex) -> PutIndex:
        async def put(repository_id: RepositoryId, seed: SeededIndex) -> None:
            await seed_index(tmp_path / "repos" / repository_id, repository_id, seed)

        return put
