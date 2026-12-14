from pathlib import Path

import pytest
from mage_core.repositories import RepositoryFolders
from mage_core.testing.folders import Holds, RepositoryFoldersContract, Seed
from mage_infra.fs.layout import FsRepositoryFolders, WorkLayout


class TestFsRepositoryFoldersContract(RepositoryFoldersContract):
    @pytest.fixture
    def folders(self, tmp_path: Path) -> RepositoryFolders:
        return FsRepositoryFolders(tmp_path)

    @pytest.fixture
    def seed(self, tmp_path: Path) -> Seed:
        def seed(repository_id: str) -> None:
            layout = WorkLayout(tmp_path, repository_id)
            run = layout.run("run_1")
            run.index.mkdir(parents=True)
            (run.index / "graph.json").write_text("{}", encoding="utf-8")
            run.memory.mkdir()

        return seed

    @pytest.fixture
    def holds(self, tmp_path: Path) -> Holds:
        return lambda repository_id: WorkLayout(tmp_path, repository_id).root.exists()


async def test_a_symlink_in_the_folder_is_removed_and_never_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("kept\n", encoding="utf-8")
    root = WorkLayout(tmp_path / "work", "r1").root
    root.mkdir(parents=True)
    (root / "link").symlink_to(outside, target_is_directory=True)

    await FsRepositoryFolders(tmp_path / "work").remove("r1")

    assert not root.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "kept\n"
