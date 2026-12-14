import posixpath

import pytest
from mage_core.index.excerpt import FileReader
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.index.excerpt import FakeFileReader, FileReaderContract, Write
from mage_core.testing.index.indexers import START

FOLDER = "/work/repo"


@pytest.fixture
def disk() -> FakeDisk:
    disk = FakeDisk(FakeClock(START))
    disk.write("/work/outside.txt", b"secret\n")
    disk.mkdir(FOLDER)
    return disk


class TestFakeFileReaderContract(FileReaderContract):
    @pytest.fixture
    def reader(self, disk: FakeDisk) -> FileReader:
        return FakeFileReader(disk)

    @pytest.fixture
    def folder(self) -> str:
        return FOLDER

    @pytest.fixture
    def write(self, disk: FakeDisk) -> Write:
        return lambda relative, content: disk.write(posixpath.join(FOLDER, relative), content)
