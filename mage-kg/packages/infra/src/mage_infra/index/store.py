"""`FsIndexStore`: the index record as JSON in `<repo>/.mage/index/index.json`."""

import json
import os
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from mage_core.index.model import Index, IndexCounts, IndexDiagnostics, VersionLabel
from mage_core.repositories import RepositoryId

from mage_infra.fs.layout import RepoMageLayout, ensure_mage_gitignore
from mage_infra.fs.threads import in_thread


@dataclass(frozen=True)
class FsIndexStore:
    """Writes each record to a unique temporary file and renames it atomically into
    `<repo>/.mage/index/index.json`."""

    repo_dir: Callable[[RepositoryId], Awaitable[Path]]

    async def get(self, repository_id: RepositoryId) -> Index | None:
        repo_root = await self.repo_dir(repository_id)
        return await in_thread(self._read, repository_id, repo_root)

    async def put(self, index: Index) -> None:
        repo_root = await self.repo_dir(index.repository_id)
        await in_thread(self._write, repo_root, index)

    async def remove(self, repository_id: RepositoryId) -> None:
        repo_root = await self.repo_dir(repository_id)
        await in_thread(self._remove, repo_root)

    def _read(self, repository_id: RepositoryId, repo_root: Path) -> Index | None:
        try:
            text = RepoMageLayout(repo_root).record.read_text("utf-8")
        except FileNotFoundError:
            return None
        return _decode(repository_id, json.loads(text))

    def _write(self, repo_root: Path, index: Index) -> None:
        layout = RepoMageLayout(repo_root)
        layout.root.mkdir(exist_ok=True)
        ensure_mage_gitignore(layout.root)
        layout.index.mkdir(exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=layout.index,
            prefix=f".{layout.record.name}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            tmp_path.unlink(missing_ok=True)
            raise
        try:
            with handle:
                handle.write(json.dumps(_encode(index)))
            os.replace(tmp_path, layout.record)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    def _remove(self, repo_root: Path) -> None:
        RepoMageLayout(repo_root).record.unlink(missing_ok=True)


def _encode(index: Index) -> dict[str, Any]:
    payload = asdict(index)
    payload.pop("repository_id", None)
    payload["indexed_at"] = index.indexed_at.isoformat()
    return payload


def _decode(repository_id: RepositoryId, data: dict[str, Any]) -> Index:
    diagnostics = data["diagnostics"]
    return Index(
        repository_id=repository_id,
        version_label=VersionLabel(data["version_label"]),
        graphify_version=data["graphify_version"],
        indexed_at=datetime.fromisoformat(data["indexed_at"]),
        counts=IndexCounts(**data["counts"]),
        diagnostics=IndexDiagnostics(**{k: tuple(v) for k, v in diagnostics.items()}),
        kept=tuple(data["kept"]),
        report_sha256=data.get("report_sha256"),
        manifest_sha256=data.get("manifest_sha256"),
        digests_sha256=data.get("digests_sha256"),
        graph_sha256=data.get("graph_sha256"),
    )
