import hashlib
import os
from pathlib import Path

import pytest
from mage_core.index.excerpt import FileReader, FileUnreadable
from mage_core.testing.index.excerpt import FileReaderContract, Write
from mage_infra.fs.reading import FsFileReader


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "outside.txt").write_text("secret\n", encoding="utf-8")
    repository = tmp_path / "repo"
    repository.mkdir()
    return repository


class TestFsFileReaderContract(FileReaderContract):
    @pytest.fixture
    def reader(self) -> FileReader:
        return FsFileReader()

    @pytest.fixture
    def folder(self, folder: Path) -> str:
        return str(folder)

    @pytest.fixture
    def write(self, folder: str) -> Write:
        def write(relative: str, content: bytes) -> None:
            path = Path(folder, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

        return write


async def test_a_symlink_out_of_the_folder_is_refused(folder: Path) -> None:
    (folder / "link.txt").symlink_to(folder.parent / "outside.txt")

    with pytest.raises(FileUnreadable):
        await FsFileReader().read_text(str(folder), "link.txt")


async def test_a_folder_symlinked_out_of_the_folder_is_refused(folder: Path) -> None:
    (folder / "elsewhere").symlink_to(folder.parent)

    with pytest.raises(FileUnreadable):
        await FsFileReader().read_text(str(folder), "elsewhere/outside.txt")


async def test_a_symlink_that_stays_in_the_folder_is_read(folder: Path) -> None:
    (folder / "real.py").write_text("x = 1\n", encoding="utf-8")
    (folder / "alias.py").symlink_to("real.py")

    assert await FsFileReader().read_text(str(folder), "alias.py") == "x = 1\n"


async def test_a_fifo_is_unreadable_and_never_waited_on(folder: Path) -> None:
    os.mkfifo(folder / "pipe")

    with pytest.raises(FileUnreadable):
        await FsFileReader().read_text(str(folder), "pipe")


async def test_read_verified_refuses_symlink_out_of_folder_and_fifo(folder: Path) -> None:
    (folder / "link.txt").symlink_to(folder.parent / "outside.txt")
    (folder / "elsewhere").symlink_to(folder.parent)
    os.mkfifo(folder / "pipe")
    digests = {
        "link.txt": hashlib.sha256(b"secret\n").hexdigest(),
        "elsewhere/outside.txt": hashlib.sha256(b"secret\n").hexdigest(),
        "pipe": hashlib.sha256(b"").hexdigest(),
    }

    assert (await FsFileReader().read_verified(str(folder), "link.txt", digests)).status == (
        "source_unavailable"
    )
    assert (
        await FsFileReader().read_verified(str(folder), "elsewhere/outside.txt", digests)
    ).status == "source_unavailable"
    assert (await FsFileReader().read_verified(str(folder), "pipe", digests)).status == (
        "source_unavailable"
    )


async def test_read_verified_allows_symlink_staying_in_folder(folder: Path) -> None:
    content = b"x = 1\n"
    (folder / "real.py").write_bytes(content)
    (folder / "alias.py").symlink_to("real.py")
    digests = {"alias.py": hashlib.sha256(content).hexdigest()}

    result = await FsFileReader().read_verified(str(folder), "alias.py", digests)

    assert result.status == "ok"
    assert result.text == "x = 1\n"
