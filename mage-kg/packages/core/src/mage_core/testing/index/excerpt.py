"""Test support for the `FileReader` port: a fake over `FakeDisk` and the contract every reader
meets.

Each adapter's tests subclass `FileReaderContract` as `Test<Adapter>Contract` and override
`reader`, `folder` (a folder the reader may read) and `write` (writes a file below it).
"""

import hashlib
import posixpath
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import pytest

from mage_core.index.excerpt import FileReader, FileUnreadable, VerifiedText
from mage_core.testing.disk import FakeDisk

type Write = Callable[[str, bytes], None]
"""`write(relative_path, content)`: a file below the contract's folder, its folders made."""


@dataclass(frozen=True)
class FakeFileReader:
    """A `FileReader` over `FakeDisk`. It never follows a symlink: a link is no file to it."""

    disk: FakeDisk

    async def read_text(self, folder: str, relative_path: str) -> str:
        normal = posixpath.normpath(relative_path)
        if posixpath.isabs(relative_path) or normal == ".." or normal.startswith("../"):
            raise FileUnreadable(relative_path)
        try:
            content = self.disk.read(posixpath.join(folder, normal))
        except OSError:
            raise FileUnreadable(relative_path) from None
        return content.decode("utf-8", errors="replace")

    async def read_verified(
        self,
        folder: str,
        relative_path: str,
        digests: Mapping[str, str] | None,
    ) -> VerifiedText:
        if not relative_path or "\x00" in relative_path or posixpath.isabs(relative_path):
            return VerifiedText("source_unavailable")
        normal = posixpath.normpath(relative_path)
        if normal in (".", "..") or normal.startswith("../"):
            return VerifiedText("source_unavailable")
        if digests is None or normal not in digests:
            return VerifiedText("source_unavailable")
        try:
            content = self.disk.read(posixpath.join(folder, normal))
        except OSError:
            return VerifiedText("source_unavailable")
        if hashlib.sha256(content).hexdigest() != digests[normal]:
            return VerifiedText("source_changed")
        return VerifiedText("ok", content.decode("utf-8", errors="replace"))


class FileReaderContract:
    """Behaviour every `FileReader` must show."""

    @pytest.fixture
    def reader(self) -> FileReader:
        raise NotImplementedError

    @pytest.fixture
    def folder(self) -> str:
        raise NotImplementedError

    @pytest.fixture
    def write(self) -> Write:
        raise NotImplementedError

    async def test_a_file_is_read_as_utf_8(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        write("app/pay.py", "def charge():\n    return 'é'\n".encode())

        assert await reader.read_text(folder, "app/pay.py") == "def charge():\n    return 'é'\n"

    async def test_bytes_that_are_not_utf_8_are_replaced(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        write("a.txt", b"ok \xff end\n")

        assert await reader.read_text(folder, "a.txt") == "ok � end\n"

    async def test_a_missing_file_is_unreadable(self, reader: FileReader, folder: str) -> None:
        with pytest.raises(FileUnreadable):
            await reader.read_text(folder, "gone.py")

    async def test_a_folder_is_unreadable(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        write("app/pay.py", b"x\n")

        with pytest.raises(FileUnreadable):
            await reader.read_text(folder, "app")

    @pytest.mark.parametrize("path", ["../outside.txt", "app/../../outside.txt", "/etc/hosts"])
    async def test_a_path_that_leaves_the_folder_is_refused(
        self, reader: FileReader, folder: str, write: Write, path: str
    ) -> None:
        write("app/pay.py", b"x\n")

        with pytest.raises(FileUnreadable):
            await reader.read_text(folder, path)

    async def test_read_verified_returns_ok_and_text_when_digest_matches(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        raw = "def charge():\n    return 'é'\n".encode()
        write("app/pay.py", raw)
        digests = {"app/pay.py": hashlib.sha256(raw).hexdigest()}

        result = await reader.read_verified(folder, "app/pay.py", digests)

        assert result.status == "ok"
        assert result.text == "def charge():\n    return 'é'\n"

    async def test_read_verified_returns_source_changed_when_bytes_drift(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        original = b"def charge():\n    return 1\n"
        write("app/pay.py", b"def charge():\n    return 2\n")
        digests = {"app/pay.py": hashlib.sha256(original).hexdigest()}

        result = await reader.read_verified(folder, "app/pay.py", digests)

        assert result.status == "source_changed"
        assert result.text is None

    async def test_read_verified_returns_source_unavailable_when_indexed_file_missing(
        self, reader: FileReader, folder: str
    ) -> None:
        digests = {"gone.py": hashlib.sha256(b"x\n").hexdigest()}

        result = await reader.read_verified(folder, "gone.py", digests)

        assert result.status == "source_unavailable"
        assert result.text is None

    async def test_read_verified_is_non_fatal_source_unavailable_when_unindexed_or_no_digests(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        write("unindexed.py", b"x = 1\n")

        unindexed = await reader.read_verified(folder, "unindexed.py", {})
        no_digests = await reader.read_verified(folder, "unindexed.py", None)

        assert unindexed.status == "source_unavailable"
        assert unindexed.text is None
        assert no_digests.status == "source_unavailable"
        assert no_digests.text is None

    async def test_read_verified_allows_kept_dotted_path_such_as_github_ci(
        self, reader: FileReader, folder: str, write: Write
    ) -> None:
        ci = b"name: CI\non: [push]\n"
        write(".github/ci.yml", ci)
        digests = {".github/ci.yml": hashlib.sha256(ci).hexdigest()}

        result = await reader.read_verified(folder, ".github/ci.yml", digests)

        assert result.status == "ok"
        assert result.text == "name: CI\non: [push]\n"

    @pytest.mark.parametrize("path", ["../outside.txt", "app/../../outside.txt", "/etc/hosts"])
    async def test_read_verified_refuses_path_leaving_folder(
        self, reader: FileReader, folder: str, write: Write, path: str
    ) -> None:
        write("app/pay.py", b"x\n")
        digests = {path: hashlib.sha256(b"secret\n").hexdigest()}

        result = await reader.read_verified(folder, path, digests)

        assert result.status == "source_unavailable"
        assert result.text is None
