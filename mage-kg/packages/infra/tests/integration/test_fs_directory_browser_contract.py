from pathlib import Path

import pytest
from mage_core.browse import DirectoryBrowser, Place
from mage_core.testing.browse import DirectoryBrowserContract
from mage_infra.fs.browser import FsDirectoryBrowser


class TestFsDirectoryBrowserContract(DirectoryBrowserContract):
    @pytest.fixture
    def places(self, tmp_path: Path) -> tuple[Place, ...]:
        return (Place("Home", str(tmp_path)),)

    @pytest.fixture
    def link_target(self, tmp_path: Path) -> str:
        return str(tmp_path / "outside")

    @pytest.fixture
    def browser(self, tmp_path: Path, places: tuple[Place, ...]) -> DirectoryBrowser:
        start = tmp_path / "start"  # pytest's temp folders are canonical
        (start / "alpha" / ".git").mkdir(parents=True)
        (start / "alpha" / "README.md").write_text("# Alpha\n")
        (start / "beta").mkdir()
        (start / ".hidden").mkdir()
        (tmp_path / "outside").mkdir()
        (start / "link-out").symlink_to(tmp_path / "outside", target_is_directory=True)
        return FsDirectoryBrowser(start=start, places=places)
