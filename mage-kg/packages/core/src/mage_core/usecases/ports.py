"""The ports every use case reaches the world through. No IO."""

from dataclasses import dataclass
from typing import Protocol

from mage_core.browse import DirectoryBrowser
from mage_core.clock import Clock
from mage_core.drafts import DesignDraftStore
from mage_core.events import EventFeed, RunEventLog
from mage_core.ids import Ids
from mage_core.index.excerpt import FileReader
from mage_core.index.graph import GraphStore
from mage_core.index.indexers import Indexers
from mage_core.index.store import IndexStore
from mage_core.jobs import JobRunner
from mage_core.modelstore import ModelStore, ModelVersion
from mage_core.recorder import RunRecorder
from mage_core.repositories import RepositoryFolders, RepositoryId, RepositoryStore
from mage_core.runfiles import RunFiles
from mage_core.runs import DeriveRequest, RunStore
from mage_core.specs import SpecChecker
from mage_core.sysml import SysmlTool
from mage_core.viewstate import CodeMapViewStore


@dataclass(frozen=True)
class DriftSummary:
    """IO-free pre-queue drift summary used by `start_derive` for `scope="drifted"`."""

    drifted_parts: tuple[str, ...] = ()
    requires_full: bool = False


class DriftCheck(Protocol):
    """Port computing working-tree drift against a candidate baseline model version."""

    async def check_drift(
        self, repository_id: RepositoryId, baseline: ModelVersion
    ) -> DriftSummary: ...


@dataclass(frozen=True)
class AppPorts:
    """One adapter per port, wired by the composition root (or by `fake_app` in tests).

    `recorder` writes over `runs` and `events`; the use cases change run state only through it.
    `indexers` keep every repository's graphify index current; `indexes` holds each repository's
    index record and `graphs` its graph, served by version label. `files` reads a file the index
    kept, for an excerpt. `folders` holds what MAGE keeps on disk per repository.
    `models` holds each repository's published model versions and a derivation's draft, `drafts`
    persists model-first design drafts and atomic reconciliations, and `sysml` reads a model's
    facts. `derive_waiting` maps each waiting repository to its coalesced
    "Derive models" request while an active run finishes; it lives in memory, so an engine
    started again has none.
    `code_map_views` keeps each repository's saved code map view, `runfiles` reads each run's
    frozen index snapshot, and `specs` checks TLA+ specifications.
    """

    repositories: RepositoryStore
    runs: RunStore
    events: RunEventLog
    feed: EventFeed
    jobs: JobRunner
    browser: DirectoryBrowser
    recorder: RunRecorder
    clock: Clock
    ids: Ids
    models: ModelStore
    drafts: DesignDraftStore
    sysml: SysmlTool
    derive_waiting: dict[RepositoryId, DeriveRequest]
    indexers: Indexers
    indexes: IndexStore
    graphs: GraphStore
    files: FileReader
    folders: RepositoryFolders
    code_map_views: CodeMapViewStore
    runfiles: RunFiles
    specs: SpecChecker
    drift_check: DriftCheck
