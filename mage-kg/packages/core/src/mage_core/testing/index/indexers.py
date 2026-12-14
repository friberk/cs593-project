"""Test support for the graphify-era indexers: `RecordingIndexAnnouncer` (the `IndexAnnouncer`
port's fake) with the contract every announcer meets, and `fake_indexing()`, which wires
`IndexPorts` over every fake and a `FakeClock`, with `Indexers` on them.

Each announcer's tests subclass `IndexAnnouncerContract` as `Test<Adapter>Contract` and override
`announcer` and `announced`.

Time moves only through `FakeClock.advance`; the fake worker answers what it was scripted to, and
holds a run until released; every wait polls with a deadline (`WAIT_S`).
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest

from mage_core.index.indexers import IndexAnnouncer, Indexers, IndexPorts, IndexStatus
from mage_core.index.model import IndexChange, IndexFailure, IndexPhase, VersionLabel
from mage_core.index.worker import GRAPH_FILE
from mage_core.repositories import Repository, RepositoryId
from mage_core.testing.clock import FakeClock
from mage_core.testing.ids import FakeIds
from mage_core.testing.index.graph import SMALL_GRAPH, FakeGraphStore, GraphContent
from mage_core.testing.index.store import FakeIndexStore, an_index
from mage_core.testing.index.worker import FakeIndexWorker
from mage_core.testing.repositories import FakeRepositoryStore
from mage_core.testing.watching import FakeFolderWatcher

WAIT_S: Final = 5.0
"""The deadline for anything a test waits for: generous, since a passing test never waits it out."""

START: Final = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)

DATA_FOLDER: Final = Path("/data/repositories")
"""Where the world's index folders are: `<this>/<repository id>/index`."""

type Announced = tuple[Sequence[IndexChange], Sequence[tuple[RepositoryId, str, IndexPhase]]]
"""Every settled change and every phase announced, each in order."""

type ReadAnnounced = Callable[[], Awaitable[Announced]]
"""`announced()`: what the announcer recorded, read back the adapter's way."""


class RecordingIndexAnnouncer:
    """An `IndexAnnouncer` that keeps what it was given, once per attempt for an end and once per
    phase of an attempt for a phase, as `RunRecorder` deduplicates. `settled_calls` holds every
    call of `index_settled`, repeats included, for a test of how often the indexers announce."""

    def __init__(self) -> None:
        self.settled: list[IndexChange] = []
        self.settled_calls: list[IndexChange] = []
        self.progress: list[tuple[RepositoryId, str, IndexPhase]] = []

    async def index_settled(self, change: IndexChange) -> None:
        self.settled_calls.append(change)
        if all(seen.attempt_id != change.attempt_id for seen in self.settled):
            self.settled.append(change)

    async def index_progress(
        self, repository_id: RepositoryId, attempt_id: str, phase: IndexPhase
    ) -> None:
        announced = (repository_id, attempt_id, phase)
        if announced not in self.progress:
            self.progress.append(announced)


class IndexAnnouncerContract:
    """Behaviour every `IndexAnnouncer` must show."""

    @pytest.fixture
    def announcer(self) -> IndexAnnouncer:
        raise NotImplementedError("override with the announcer under test")

    @pytest.fixture
    def announced(self) -> ReadAnnounced:
        raise NotImplementedError("override with how the adapter's announcements are read back")

    async def test_an_end_is_recorded_once_per_attempt(
        self, announcer: IndexAnnouncer, announced: ReadAnnounced
    ) -> None:
        first = IndexChange("repo_a", "att_1", "ready", VersionLabel("v1"), None)
        second = IndexChange("repo_a", "att_2", "ready", VersionLabel("v2"), None)

        await announcer.index_settled(first)
        await announcer.index_settled(first)
        await announcer.index_settled(second)

        settled, _ = await announced()
        assert list(settled) == [first, second]

    async def test_a_failed_end_carries_its_failure_and_no_label(
        self, announcer: IndexAnnouncer, announced: ReadAnnounced
    ) -> None:
        failure = IndexFailure("timed-out", "The index did not finish within 600 s.")
        change = IndexChange("repo_a", "att_1", "failed", None, failure)

        await announcer.index_settled(change)

        settled, _ = await announced()
        assert list(settled) == [change]

    async def test_a_phase_is_recorded_once_per_attempt_in_order(
        self, announcer: IndexAnnouncer, announced: ReadAnnounced
    ) -> None:
        await announcer.index_progress("repo_a", "att_1", "walk")
        await announcer.index_progress("repo_a", "att_1", "walk")
        await announcer.index_progress("repo_a", "att_1", "extract")
        await announcer.index_progress("repo_a", "att_2", "walk")

        _, progress = await announced()
        assert list(progress) == [
            ("repo_a", "att_1", "walk"),
            ("repo_a", "att_1", "extract"),
            ("repo_a", "att_2", "walk"),
        ]


def index_dir(repository: Repository, data_folder: Path = DATA_FOLDER) -> Path:
    """Where the world's repository keeps its index."""
    return data_folder / repository.id / "index"


@dataclass(frozen=True)
class FakeIndexing:
    """The world, wired: `ports` holds every fake below, and `indexers` runs over them.

    The repositories are at `/work/<name>` and no such folder is on disk: the fake worker answers
    what it is scripted to (`worker.script(an_indexed("v1"))`), and a run nothing was scripted for
    fails as `folder-missing`. Every repository's graph file is known to the graph store.
    """

    ports: IndexPorts
    indexers: Indexers
    repositories: FakeRepositoryStore
    indexes: FakeIndexStore
    graphs: FakeGraphStore
    worker: FakeIndexWorker
    watcher: FakeFolderWatcher
    announcer: RecordingIndexAnnouncer
    clock: FakeClock
    repository: Repository
    """`repo_a`, at `/work/a`, added to the store and not started."""
    graph_files: dict[Path, GraphContent]

    async def add_repository(self, name: str) -> Repository:
        """Adds the repository `repo_<name>` at `/work/<name>`, and its graph file to the store."""
        repository = Repository(f"repo_{name}", name, f"/work/{name}", self.clock.now())
        await self.repositories.add(repository)
        self.graph_files[self.ports.index_dir(repository) / GRAPH_FILE] = SMALL_GRAPH
        return repository

    async def seed_index(self, repository: Repository, label: str) -> None:
        """Stores an index of `label`, as an earlier engine left it."""
        await self.indexes.put(an_index(repository.id, label))

    def touch(self, repository: Repository, relative: str) -> None:
        """A change at `relative`, a path in the repository's folder, reported by its watch."""
        self.watcher.emit(str(Path(repository.path) / relative))

    async def settle(self) -> None:
        """Waits, at most `WAIT_S`, until the indexers are idle: no attempt runs, and none is due
        before the clock moves on."""
        await self.until(lambda: self.indexers.idle)

    async def until_status(self, repository: Repository, status: IndexStatus) -> None:
        """Waits, at most `WAIT_S`, until the repository's state says `status`."""
        async with asyncio.timeout(WAIT_S):
            # a state to poll, not an event: yield until it holds, within the deadline
            while (await self.indexers.state(repository.id)).status != status:  # noqa: ASYNC110
                await asyncio.sleep(0)

    async def until_indexed(self, repository: Repository) -> None:
        """Waits, at most `WAIT_S`, until the index store holds an index of the repository."""
        async with asyncio.timeout(WAIT_S):
            # a state to poll, not an event: yield until it holds, within the deadline
            while await self.indexes.get(repository.id) is None:  # noqa: ASYNC110
                await asyncio.sleep(0)

    async def until(self, condition: Callable[[], bool]) -> None:
        """Waits, at most `WAIT_S`, until `condition()` holds."""
        async with asyncio.timeout(WAIT_S):
            # a state to poll, not an event: yield until it holds, within the deadline
            while not condition():  # noqa: ASYNC110
                await asyncio.sleep(0)


@asynccontextmanager
async def fake_indexing(
    *,
    workers: int = 1,
    quiet_s: float = 1.0,
    at_most_s: float = 5.0,
    own_folders: tuple[Path, ...] = (),
    data_folder: Path = DATA_FOLDER,
    watcher: Callable[[], FakeFolderWatcher] = FakeFolderWatcher,
    graphs: Callable[[dict[Path, GraphContent]], FakeGraphStore] = FakeGraphStore,
    indexes: Callable[[], FakeIndexStore] = FakeIndexStore,
    worker: Callable[[], FakeIndexWorker] = FakeIndexWorker,
    announcer: Callable[[], RecordingIndexAnnouncer] = RecordingIndexAnnouncer,
) -> AsyncGenerator[FakeIndexing]:
    """The world wired into `IndexPorts`, with `Indexers` of `workers` workers on them, closed on
    exit. The clock is `FakeClock(START)`: it moves only when the test advances it. Pass a subclass
    of a fake to replace it (a store that fails, a watcher that waits)."""
    clock = FakeClock(START)
    repositories = FakeRepositoryStore()
    graph_files: dict[Path, GraphContent] = {}
    world_indexes = indexes()
    world_graphs = graphs(graph_files)
    world_worker = worker()
    world_watcher = watcher()
    world_announcer = announcer()
    ports = IndexPorts(
        repositories=repositories,
        indexes=world_indexes,
        graphs=world_graphs,
        worker=world_worker,
        watcher=world_watcher,
        announcer=world_announcer,
        clock=clock,
        ids=FakeIds(),
        index_dir=lambda repository: index_dir(repository, data_folder),
        own_folders=own_folders,
    )
    indexers = Indexers(ports, workers=workers, quiet_s=quiet_s, at_most_s=at_most_s)
    repository = Repository("repo_a", "a", "/work/a", START)
    await repositories.add(repository)
    graph_files[ports.index_dir(repository) / GRAPH_FILE] = SMALL_GRAPH
    try:
        yield FakeIndexing(
            ports=ports,
            indexers=indexers,
            repositories=repositories,
            indexes=world_indexes,
            graphs=world_graphs,
            worker=world_worker,
            watcher=world_watcher,
            announcer=world_announcer,
            clock=clock,
            repository=repository,
            graph_files=graph_files,
        )
    finally:
        async with asyncio.timeout(WAIT_S):
            await indexers.close()
