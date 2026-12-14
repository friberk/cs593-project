"""Test support for the use cases: every fake wired into `AppPorts`, with the `Indexers` over
`IndexPorts`, over a small world of folders.

The world:

- `IN_PLACE_ROOT` (`/work`) holds `REPOSITORY`, a git repository whose files are `FILES` (the
  small repository's code, which `SMALL_GRAPH` is the graph of), with `SUBFOLDER` inside it and
  `LINK_TO_REPOSITORY`, a symlink to it; `PLAIN_FOLDER`, a folder without git holding
  `PLAIN_FILES`; `BARE_REPOSITORY`; and `LINK_OUT`, a symlink to `DATA_PARENT`.
  `IN_PLACE_ROOT` is the browser's start folder and its one place.
- `DATA_PARENT` (`/data`) holds MAGE's own folders, `DATA_FOLDER` with `LOG_FOLDER` inside it
  (`OWN_FOLDERS`), beside the file `NOTES`. A repository's index lives in
  `<repository>/.mage/index` (`index_dir`).

The world's worker (`WorldIndexWorker`) indexes a folder of the world's disk: its version is a
digest of the folder's files, it keeps every file but those under `.git` (and those the test
says the walk leaves out), and its graph is `WorldIndexWorker.graph`, written where the graph
store loads it from. Every change to the disk reaches the fake watcher, as a real watcher would
hear of it. Time moves only when a test advances the clock.
"""

import asyncio
import hashlib
import posixpath
import shutil
import tempfile
from collections import deque
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from mage_core.browse import Place
from mage_core.index.indexers import IndexAnnouncer, Indexers, IndexPorts
from mage_core.index.model import (
    IndexChange,
    IndexCounts,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
    VersionLabel,
)
from mage_core.index.worker import FOLDER_MISSING, GRAPH_FILE, Indexed, IndexRequest
from mage_core.jobs import JobDefinition, JobRunner, Step, StepContext
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository, RepositoryId
from mage_core.runs import DECLARED_STEPS, Run
from mage_core.testing.browse import (
    FakeDirectory,
    FakeDirectoryBrowser,
    FakeFile,
    FakeNode,
    FakeSymlink,
)
from mage_core.testing.clock import FakeClock
from mage_core.testing.disk import FakeDisk
from mage_core.testing.drafts import FakeDesignDraftStore
from mage_core.testing.drift import FakeDriftCheck
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.folders import FakeRepositoryFolders
from mage_core.testing.ids import FakeIds
from mage_core.testing.index.excerpt import FakeFileReader
from mage_core.testing.index.graph import (
    SMALL_GRAPH,
    SMALL_REPOSITORY,
    FakeGraphStore,
    GraphContent,
)
from mage_core.testing.index.store import FakeIndexStore
from mage_core.testing.index.worker import PHASES
from mage_core.testing.jobs import FakeJobRunner
from mage_core.testing.modelstore import FakeModelStore
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.testing.runfiles import FakeRunFiles
from mage_core.testing.runs import FakeRunStore
from mage_core.testing.specs import FakeSpecChecker
from mage_core.testing.sysml import FakeSysmlTool
from mage_core.testing.viewstate import FakeCodeMapViewStore
from mage_core.testing.watching import FakeFolderWatcher
from mage_core.usecases import AppPorts

WAIT_S = 5.0
"""The deadline for anything a test waits for: generous, since a passing test never waits it out."""

QUIET_S = 1.0
"""The indexers' quiet period in this world (the engine's)."""

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)

IN_PLACE_ROOT = "/work"
REPOSITORY = f"{IN_PLACE_ROOT}/alpha"
SUBFOLDER = f"{REPOSITORY}/app"
LINK_TO_REPOSITORY = f"{IN_PLACE_ROOT}/alpha-link"
PLAIN_FOLDER = f"{IN_PLACE_ROOT}/plain"
LINK_OUT = f"{IN_PLACE_ROOT}/elsewhere"
BARE_REPOSITORY = f"{IN_PLACE_ROOT}/bare.git"
DATA_PARENT = "/data"
DATA_FOLDER = f"{DATA_PARENT}/mage"
LOG_FOLDER = f"{DATA_FOLDER}/logs"
OWN_FOLDERS = (DATA_FOLDER, LOG_FOLDER)
NOTES = f"{DATA_PARENT}/notes.md"
GRAPHIFY_VERSION = "0.9.105"

FILES: Mapping[str, bytes] = {
    "README.md": b"# alpha\n",
    **{
        path: text.encode()
        for path, text in SMALL_REPOSITORY.items()
        if path in {"app/main.py", "app/pay.py", "web/view.ts"}
    },
}
"""The repository's files: those `SMALL_GRAPH` holds nodes of, and a README."""
PLAIN_FILES: Mapping[str, bytes] = {"notes.txt": b"plain notes\n"}


def index_dir(repository: Repository) -> Path:
    """Where the world keeps the index of `repository`."""
    return Path(repository.path) / ".mage" / "index"


def world_disk(clock: FakeClock) -> FakeDisk:
    """The world's files."""
    disk = FakeDisk(clock)
    files = {
        f"{REPOSITORY}/.git/HEAD": b"ref: refs/heads/main\n",
        **{posixpath.join(REPOSITORY, path): content for path, content in FILES.items()},
        **{posixpath.join(PLAIN_FOLDER, path): content for path, content in PLAIN_FILES.items()},
        f"{BARE_REPOSITORY}/HEAD": b"ref: refs/heads/main\n",
        f"{DATA_FOLDER}/mage.sqlite3": b"the engine's database",
        f"{LOG_FOLDER}/engine.log": b"the engine's log",
        NOTES: b"# notes\n",
    }
    for path, content in files.items():
        disk.write(path, content)
    return disk


def world_folders() -> dict[str, FakeNode]:
    """The world as the folder browser sees it."""
    folder = FakeDirectory()
    return {
        IN_PLACE_ROOT: folder,
        REPOSITORY: folder,
        f"{REPOSITORY}/.git": folder,
        SUBFOLDER: folder,
        LINK_TO_REPOSITORY: FakeSymlink(REPOSITORY),
        PLAIN_FOLDER: folder,
        BARE_REPOSITORY: folder,
        LINK_OUT: FakeSymlink(DATA_PARENT),
        DATA_PARENT: folder,
        DATA_FOLDER: folder,
        LOG_FOLDER: folder,
        NOTES: FakeFile(),
    }


def _open_gate() -> asyncio.Event:
    gate = asyncio.Event()
    gate.set()
    return gate


@dataclass
class WorldIndexWorker:
    """The world's `IndexWorker`: it indexes a folder of the world's disk, as graphify would
    from outside. Its version is a digest of the folder's paths and bytes, it keeps every file but
    those under `.git` and those in `left_out`, and it writes `graph` to the attempt's
    `graph.json` in `graph_files`; a folder not on the disk is `folder-missing`.

    `script` queues outcomes to answer instead, one per run (a failure, or an exception to
    raise); `hold` makes a run wait after its first phase until `release`.
    """

    disk: FakeDisk
    graph_files: dict[Path, GraphContent]
    graph: GraphContent = SMALL_GRAPH
    left_out: frozenset[str] = frozenset()
    requests: list[IndexRequest] = field(default_factory=list[IndexRequest])
    cancelled: int = 0
    _scripted: deque[IndexFailure | Exception] = field(
        default_factory=deque[IndexFailure | Exception]
    )
    _gate: asyncio.Event = field(default_factory=_open_gate)
    _held: int = 0
    _changed: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def runs(self) -> int:
        return len(self.requests)

    def script(self, *outcomes: IndexFailure | Exception) -> None:
        self._scripted.extend(outcomes)

    def hold(self) -> None:
        self._gate.clear()

    def release(self) -> None:
        self._gate.set()

    async def until_held(self) -> None:
        """Waits, at most `WAIT_S`, until a run is held."""
        async with asyncio.timeout(WAIT_S):
            while not self._held:
                self._changed.clear()
                await self._changed.wait()

    async def run(
        self, request: IndexRequest, *, on_phase: Callable[[IndexPhase], None]
    ) -> Indexed | IndexFailure:
        self.requests.append(request)
        on_phase(PHASES[0])
        self._held += 1
        self._changed.set()
        try:
            await self._gate.wait()
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self._held -= 1
        for phase in PHASES[1:]:
            on_phase(phase)
        if self._scripted:
            scripted = self._scripted.popleft()
            if isinstance(scripted, Exception):
                raise scripted
            return scripted
        stat = self.disk.stat(request.folder)
        if stat is None or stat.kind != "dir":
            return FOLDER_MISSING
        files = self._files(request.folder)
        self.graph_files[Path(request.out_dir) / GRAPH_FILE] = self.graph
        return Indexed(
            version_label=_digest(self.disk, request.folder, files),
            graphify_version=GRAPHIFY_VERSION,
            counts=IndexCounts(
                files=len(files),
                code_files=len(files),
                nodes=len(self.graph[0]),
                relations=len(self.graph[1]),
                relations_dropped=0,
                rationale_stripped=0,
                failed_sources=0,
                skipped_sources=0,
            ),
            diagnostics=IndexDiagnostics(
                unclassified=(), sensitive=(), ignored=(), pruned_dirs=(), walk_errors=()
            ),
            kept=tuple(path for path in files if path not in self.left_out),
        )

    def _files(self, folder: str) -> tuple[str, ...]:
        found: list[str] = []

        def walk(relative: str) -> None:
            path = posixpath.join(folder, relative) if relative else folder
            for name in self.disk.children(path):
                child = posixpath.join(relative, name) if relative else name
                stat = self.disk.stat(posixpath.join(folder, child))
                if name == ".git" or stat is None:
                    continue
                if stat.kind == "dir":
                    walk(child)
                elif stat.kind == "file":
                    found.append(child)

        walk("")
        return tuple(sorted(found))


def _digest(disk: FakeDisk, folder: str, files: tuple[str, ...]) -> VersionLabel:
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.encode() + b"\0" + disk.read(posixpath.join(folder, path)) + b"\0")
    return VersionLabel(digest.hexdigest()[:16])


class HeldJob:
    """A `derive` job for tests of runs: its first step enters (`entered`), waits until
    `release()`, then reports, so a run cancelled meanwhile stops there; its other steps pass.
    Define it on the app's runner (`await app.ports.jobs.define(held.definition)`)."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self._gate = asyncio.Event()

    @property
    def definition(self) -> JobDefinition:
        first, *rest = DECLARED_STEPS["derive"]
        return JobDefinition(
            "derive", (Step(first, self._held), *(Step(name, _passes) for name in rest))
        )

    def release(self) -> None:
        self._gate.set()

    async def until_entered(self) -> None:
        async with asyncio.timeout(WAIT_S):
            await self.entered.wait()

    async def _held(self, context: StepContext, value: JsonValue) -> JsonValue:
        self.entered.set()
        await self._gate.wait()
        await context.report(1, 1)
        return value


async def _passes(_context: StepContext, value: JsonValue) -> JsonValue:
    return value


async def start_run(ports: AppPorts, repository_id: RepositoryId) -> Run:
    """Queues a manual `derive` run of the repository and submits its job, as a use case that
    starts a run does."""
    run = Run.new(
        ports.ids.new("run"), repository_id, "derive", ports.clock.now(), trigger="manual"
    )
    await ports.recorder.queued(run)
    await ports.jobs.submit(
        run.id, "derive", partition_key=repository_id, argument={"run_id": run.id}
    )
    return run


class _TrackedAnnouncer:
    """The recorder as the indexers' announcer, counting the announcements under way: the
    indexers are idle a moment before an attempt's end is recorded, so `settle` waits for both."""

    def __init__(self, inner: IndexAnnouncer) -> None:
        self._inner = inner
        self.in_flight = 0

    async def index_settled(self, change: IndexChange) -> None:
        self.in_flight += 1
        try:
            await self._inner.index_settled(change)
        finally:
            self.in_flight -= 1

    async def index_progress(
        self, repository_id: RepositoryId, attempt_id: str, phase: IndexPhase
    ) -> None:
        self.in_flight += 1
        try:
            await self._inner.index_progress(repository_id, attempt_id, phase)
        finally:
            self.in_flight -= 1


class _CascadingRepositoryStore:
    """A `RepositoryStore` whose `remove` also drops what the SQLite schema's `ON DELETE CASCADE`
    drops: the repository's runs (with their steps) and those runs' events, and its code map
    view."""

    def __init__(
        self,
        repositories: FakeRepositoryStore,
        runs: FakeRunStore,
        events: FakeRunEventLog,
        code_map_views: FakeCodeMapViewStore,
    ) -> None:
        self._repositories = repositories
        self._runs = runs
        self._events = events
        self._code_map_views = code_map_views

    async def add(self, repository: Repository) -> None:
        await self._repositories.add(repository)

    async def get(self, repository_id: RepositoryId) -> Repository | None:
        return await self._repositories.get(repository_id)

    async def get_by_path(self, path: str) -> Repository | None:
        return await self._repositories.get_by_path(path)

    async def list_all(self) -> list[Repository]:
        return await self._repositories.list_all()

    async def remove(self, repository_id: RepositoryId) -> None:
        await self._repositories.remove(repository_id)
        run_ids = self._runs.remove_repository_runs(repository_id)
        self._events.remove_run_events(run_ids)
        self._code_map_views.remove_repository(repository_id)


@dataclass(frozen=True)
class Stores:
    """What outlives an engine: its database, the index folders (records and graph files), the
    disk it reads, its clock and its ids."""

    repositories: FakeRepositoryStore
    runs: FakeRunStore
    feed: FakeEventFeed
    events: FakeRunEventLog
    indexes: FakeIndexStore
    code_map_views: FakeCodeMapViewStore
    folders: FakeRepositoryFolders
    models: FakeModelStore
    models_folder: Path
    drafts: FakeDesignDraftStore
    drafts_folder: Path
    runfiles: FakeRunFiles
    runfiles_folder: Path
    graph_files: dict[Path, GraphContent]
    disk: FakeDisk
    clock: FakeClock
    ids: FakeIds


@dataclass(frozen=True)
class FakeApp:
    """The world, wired: `ports` holds every fake, and `indexers` (also `ports.indexers`) indexes
    the repositories a test starts with `worker`."""

    ports: AppPorts
    index_ports: IndexPorts
    indexers: Indexers
    indexes: FakeIndexStore
    graphs: FakeGraphStore
    worker: WorldIndexWorker
    folders: FakeRepositoryFolders
    disk: FakeDisk
    watcher: FakeFolderWatcher
    clock: FakeClock
    stores: Stores
    """What outlives this engine: another `fake_app(after=…)` opens them again."""
    announcer: _TrackedAnnouncer

    async def settle(self) -> None:
        """Wait, at most `WAIT_S`, until the indexers are idle (no attempt runs, and none is due
        before the clock moves on) and every attempt's end is recorded."""
        await self.until(lambda: self.indexers.idle and not self.announcer.in_flight)

    async def until(self, condition: Callable[[], bool]) -> None:
        """Wait, at most `WAIT_S`, until `condition()` holds."""
        async with asyncio.timeout(WAIT_S):
            # a state to poll, not an event: yield until it holds, within the deadline
            while not condition():  # noqa: ASYNC110
                await asyncio.sleep(0)

    async def pass_quiet_period(self) -> None:
        """Let the quiet period pass, then wait until the indexers are idle."""
        self.clock.advance(QUIET_S)
        await self.settle()

    async def store(self, path: str = REPOSITORY) -> Repository:
        """Store a repository at `path`, as added before this engine started: no indexer yet."""
        repository = Repository(
            self.ports.ids.new("repo"), posixpath.basename(path), path, self.clock.now()
        )
        await self.ports.repositories.add(repository)
        return repository

    async def index(self, path: str = REPOSITORY) -> Repository:
        """Store a repository at `path` and start its indexer; return once it is idle."""
        repository = await self.store(path)
        await self.indexers.start(repository)
        await self.settle()
        return repository


@asynccontextmanager
async def fake_app(
    *,
    after: FakeApp | None = None,
    watcher: FakeFolderWatcher | None = None,
    make_jobs: Callable[[RunRecorder], JobRunner] = FakeJobRunner,
    runs: FakeRunStore | None = None,
    graphs: Callable[[dict[Path, GraphContent]], FakeGraphStore] = FakeGraphStore,
    drift_check: FakeDriftCheck | None = None,
) -> AsyncGenerator[FakeApp]:
    """The world wired into `AppPorts` and `IndexPorts`, with `Indexers` (the recorder announces
    their indexes) and the runner started. On exit the runner stops, then the indexers close, as
    in the engine.

    `after` is an app that ran before: this one opens its stores, as an engine restarted on the
    same data folder (its graph store is new and empty, as the engine's memory is). The clock is
    `FakeClock(START)`: it moves only when the test advances it. Pass a port to replace its fake
    (`runs` for a new world's run store, `graphs` for a graph store made over the graph files).
    """
    stores = after.stores if after is not None else _new_stores(runs)
    watcher = watcher or FakeFolderWatcher()
    stores.disk.on_change = watcher.emit
    recorder = RunRecorder(stores.runs, stores.events, stores.clock)
    repositories = _CascadingRepositoryStore(
        stores.repositories, stores.runs, stores.events, stores.code_map_views
    )
    graph_store = graphs(stores.graph_files)
    worker = WorldIndexWorker(stores.disk, stores.graph_files)
    announcer = _TrackedAnnouncer(recorder)
    index_ports = IndexPorts(
        repositories=repositories,
        indexes=stores.indexes,
        graphs=graph_store,
        worker=worker,
        watcher=watcher,
        announcer=announcer,
        clock=stores.clock,
        ids=stores.ids,
        index_dir=index_dir,
        own_folders=tuple(Path(folder) for folder in OWN_FOLDERS),
    )
    indexers = Indexers(index_ports, quiet_s=QUIET_S)
    ports = AppPorts(
        repositories=repositories,
        runs=stores.runs,
        events=stores.events,
        feed=stores.feed,
        jobs=make_jobs(recorder),
        browser=FakeDirectoryBrowser(
            start=IN_PLACE_ROOT, places=(Place("Home", IN_PLACE_ROOT),), tree=world_folders()
        ),
        recorder=recorder,
        clock=stores.clock,
        ids=stores.ids,
        models=stores.models,
        drafts=stores.drafts,
        sysml=FakeSysmlTool(),
        derive_waiting={},
        indexers=indexers,
        indexes=stores.indexes,
        graphs=graph_store,
        files=FakeFileReader(stores.disk),
        folders=stores.folders,
        code_map_views=stores.code_map_views,
        runfiles=stores.runfiles,
        specs=FakeSpecChecker(),
        drift_check=FakeDriftCheck() if drift_check is None else drift_check,
    )
    await ports.jobs.start()
    try:
        yield FakeApp(
            ports=ports,
            index_ports=index_ports,
            indexers=indexers,
            indexes=stores.indexes,
            graphs=graph_store,
            worker=worker,
            folders=stores.folders,
            disk=stores.disk,
            watcher=watcher,
            clock=stores.clock,
            stores=stores,
            announcer=announcer,
        )
    finally:
        await ports.jobs.stop()
        async with asyncio.timeout(WAIT_S):
            await indexers.close()
        if after is None:
            shutil.rmtree(stores.models_folder, ignore_errors=True)
            shutil.rmtree(stores.drafts_folder, ignore_errors=True)
            shutil.rmtree(stores.runfiles_folder, ignore_errors=True)


def _new_stores(runs: FakeRunStore | None) -> Stores:
    clock = FakeClock(START)
    repositories = FakeRepositoryStore()
    feed = FakeEventFeed()
    models_folder = Path(tempfile.mkdtemp(prefix="mage-fake-models-"))
    drafts_folder = Path(tempfile.mkdtemp(prefix="mage-fake-drafts-"))
    runfiles_folder = Path(tempfile.mkdtemp(prefix="mage-fake-runfiles-"))
    models = FakeModelStore(models_folder, clock=clock)
    return Stores(
        repositories=repositories,
        runs=runs or FakeRunStore(),
        feed=feed,
        events=FakeRunEventLog(feed),
        indexes=FakeIndexStore(),
        code_map_views=FakeCodeMapViewStore(repositories),
        folders=FakeRepositoryFolders(),
        models=models,
        models_folder=models_folder,
        drafts=FakeDesignDraftStore(drafts_folder, clock=clock, models=models),
        drafts_folder=drafts_folder,
        runfiles=FakeRunFiles(runfiles_folder, digests={}),
        runfiles_folder=runfiles_folder,
        graph_files={},
        disk=world_disk(clock),
        clock=clock,
        ids=FakeIds(),
    )
