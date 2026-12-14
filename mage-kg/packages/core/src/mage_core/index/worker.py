"""The `IndexWorker` port: indexes one repository's folder away from the engine. No IO.

An attempt indexes the folder into `out_dir` (`graph.json`, the report, the manifest and the
indexer's per-file cache) and ends with `Indexed`, or with an `IndexFailure`. A failed attempt never
replaces what an earlier one left in `out_dir`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from mage_core.index.model import (
    IndexCounts,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
    VersionLabel,
)
from mage_core.repositories import RepositoryId

GRAPH_FILE = "graph.json"
"""The file a worker leaves in an attempt's `out_dir`, and the engine loads."""

FOLDER_MISSING = IndexFailure("folder-missing", "the repository folder is missing")
"""What a worker answers when the folder it was asked to index is not a folder."""


@dataclass(frozen=True)
class IndexRequest:
    """What one attempt indexes: `folder` (read in place, never written) into `out_dir`."""

    attempt_id: str
    repository_id: RepositoryId
    folder: str
    out_dir: str


@dataclass(frozen=True)
class Indexed:
    """What an index found, as the worker reports it. The files are in the request's `out_dir`."""

    version_label: VersionLabel
    graphify_version: str
    counts: IndexCounts
    diagnostics: IndexDiagnostics
    kept: tuple[str, ...]
    """Every file the walk kept, relative to the folder, in POSIX form, sorted."""
    report_sha256: str | None = None
    manifest_sha256: str | None = None
    digests_sha256: str | None = None
    graph_sha256: str | None = None


class IndexWorker(Protocol):
    async def run(
        self, request: IndexRequest, *, on_phase: Callable[[IndexPhase], None]
    ) -> Indexed | IndexFailure:
        """Indexes the request's folder. `on_phase` is called, in order, as each phase starts; it
        must not raise. A cancellation stops the work and waits for it before it propagates."""
        ...
