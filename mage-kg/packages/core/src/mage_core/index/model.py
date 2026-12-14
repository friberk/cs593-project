"""The index record's types: the facts one indexing of a repository leaves behind."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, NewType

from mage_core.repositories import RepositoryId

VersionLabel = NewType("VersionLabel", str)
IndexPhase = Literal["walk", "extract", "build", "analyse", "write"]
IndexFailureType = Literal["worker-failed", "timed-out", "folder-missing", "internal-error"]


@dataclass(frozen=True)
class IndexCounts:
    files: int
    code_files: int
    nodes: int
    relations: int
    relations_dropped: int
    rationale_stripped: int
    failed_sources: int
    skipped_sources: int


@dataclass(frozen=True)
class IndexDiagnostics:
    unclassified: tuple[str, ...]
    sensitive: tuple[str, ...]
    ignored: tuple[str, ...]
    pruned_dirs: tuple[str, ...]
    walk_errors: tuple[str, ...]


@dataclass(frozen=True)
class Index:
    repository_id: RepositoryId
    version_label: VersionLabel
    graphify_version: str
    indexed_at: datetime
    counts: IndexCounts
    diagnostics: IndexDiagnostics
    kept: tuple[str, ...]  # every file the walk kept
    report_sha256: str | None = None
    manifest_sha256: str | None = None
    digests_sha256: str | None = None
    graph_sha256: str | None = None


@dataclass(frozen=True)
class IndexFailure:
    type: IndexFailureType
    detail: str


@dataclass(frozen=True)
class IndexChange:
    repository_id: RepositoryId
    attempt_id: str
    state: Literal["ready", "failed"]
    version_label: VersionLabel | None
    failure: IndexFailure | None
