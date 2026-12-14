"""`FsFileReader`: a `FileReader` that reads one file inside a repository's folder, as text.

The path is resolved (symlinks and `..` included) and must stay inside the folder as resolved,
so neither `../secret` nor a symlink out of the folder is read. The resolved file is opened with
`O_NOFOLLOW|O_NONBLOCK` (a symlink swapped in after the check is refused, and a FIFO never blocks
the read) and read only if `fstat` shows a regular file.
"""

import os
import stat
from collections.abc import Mapping
from pathlib import Path

from mage_core.index.excerpt import FileUnreadable, VerifiedText

from mage_infra.code_graph import verify_digest_entry
from mage_infra.fs.threads import in_thread

_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class FsFileReader:
    async def read_text(self, folder: str, relative_path: str) -> str:
        return await in_thread(_read_text, folder, relative_path)

    async def read_verified(
        self,
        folder: str,
        relative_path: str,
        digests: Mapping[str, str] | None,
    ) -> VerifiedText:
        checked = await in_thread(verify_digest_entry, Path(folder), digests, relative_path)
        return VerifiedText(checked.status, checked.text)


def _read_text(folder: str, relative_path: str) -> str:
    root = Path(os.path.realpath(folder))
    path = Path(os.path.realpath(root / relative_path))
    if Path(relative_path).is_absolute() or not path.is_relative_to(root) or path == root:
        raise FileUnreadable(relative_path)
    try:
        descriptor = os.open(path, _FLAGS)
    except OSError:
        raise FileUnreadable(relative_path) from None
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise FileUnreadable(relative_path)
    with os.fdopen(descriptor, "rb") as file:
        try:
            content = file.read()
        except OSError:
            raise FileUnreadable(relative_path) from None
    return content.decode("utf-8", errors="replace")
