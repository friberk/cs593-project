"""The indexers: one per repository, keeping its graphify index current. No IO beyond the ports.

A repository's indexer watches its folder, waits for quiet, and indexes through the worker port.
One attempt runs per repository and one request waits; the latest request wins. One worker
runs at a time across every repository (`workers`). Indexing is not a run: nothing here is a job,
and nothing waits for a derivation.
"""

import asyncio
import logging
import math
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from mage_core.clock import Clock
from mage_core.ids import Ids
from mage_core.index.graph import GraphStore
from mage_core.index.model import (
    Index,
    IndexChange,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
)
from mage_core.index.store import IndexStore
from mage_core.index.worker import GRAPH_FILE, Indexed, IndexRequest, IndexWorker
from mage_core.repositories import Repository, RepositoryId, RepositoryStore
from mage_core.watching import FolderWatcher, Updates, Watch, WatchNotice, WatchTarget

logger = logging.getLogger(__name__)


class IndexAnnouncer(Protocol):
    """Where the indexers announce an attempt's phases and its end (`RunRecorder`)."""

    async def index_settled(self, change: IndexChange) -> None: ...

    async def index_progress(
        self, repository_id: RepositoryId, attempt_id: str, phase: IndexPhase
    ) -> None: ...


@dataclass(frozen=True)
class IndexPorts:
    """The ports the indexers reach the world through. `own_folders` are MAGE's own folders
    (canonical, absolute): never watched, so the engine's writes never wake an indexer."""

    repositories: RepositoryStore
    indexes: IndexStore
    graphs: GraphStore
    worker: IndexWorker
    watcher: FolderWatcher
    announcer: IndexAnnouncer
    clock: Clock
    ids: Ids
    index_dir: Callable[[Repository], Path]
    own_folders: tuple[Path, ...] = ()


type IndexStatus = Literal["none", "indexing", "ready", "failed"]


@dataclass(frozen=True)
class IndexState:
    """A repository as its indexer keeps it: whether an attempt runs (`indexing`), its last good
    index (`index`, also while indexing or after a failure), its latest attempt's failure (`None`
    when that attempt succeeded) and whether changes are seen as they happen."""

    status: IndexStatus
    index: Index | None
    failure: IndexFailure | None
    updates: Updates


class Indexers:
    """The indexers of every repository the engine keeps, over `IndexPorts`.

    At most `workers` attempts run the worker at a time across every repository.
    """

    def __init__(
        self, ports: IndexPorts, *, workers: int = 1, quiet_s: float = 1.0, at_most_s: float = 5.0
    ) -> None:
        self._ports = ports
        self._delays = _Delays(quiet_s, at_most_s)
        self._slots = asyncio.Semaphore(workers)
        self._indexers: dict[RepositoryId, _Indexer] = {}
        self._closed = False

    @property
    def own_folders(self) -> tuple[Path, ...]:
        """MAGE's own folders (canonical, absolute): never watched, and never added."""
        return self._ports.own_folders

    @property
    def idle(self) -> bool:
        """Whether every indexer is waiting: none runs an attempt, and none has one due before
        the clock moves on. Test support waits on it; the engine needs nothing of the kind."""
        now = self._ports.clock.monotonic()
        return all(indexer.idle(now) for indexer in self._indexers.values())

    async def start(self, repository: Repository) -> None:
        """Watches the repository's folder and asks for an index; does nothing for a repository
        that is started already. Raises `RuntimeError` once the indexers are closed."""
        if self._closed:
            raise RuntimeError("the indexers are closed")
        if repository.id in self._indexers:
            return
        indexer = _Indexer(repository, self._ports, self._delays, self._slots)
        self._indexers[repository.id] = indexer
        try:
            await indexer.open()
        except BaseException:
            self._indexers.pop(repository.id, None)
            raise
        indexer.request()

    def want(self, repository_id: RepositoryId) -> None:
        """Asks for an index; never raises and never waits. A repository that is not started is
        left alone."""
        indexer = self._indexers.get(repository_id)
        if indexer is not None:
            indexer.request()

    async def state(self, repository_id: RepositoryId) -> IndexState:
        """The repository's last good index, whether an attempt runs, and how the latest one
        ended. A repository that is not started has the index its store holds. Starts nothing."""
        index = await self._ports.indexes.get(repository_id)
        indexer = self._indexers.get(repository_id)
        if indexer is None:
            return IndexState("none" if index is None else "ready", index, None, "live")
        status: IndexStatus = "ready" if index is not None else "none"
        if indexer.busy:
            status = "indexing"
        elif indexer.failure is not None:
            status = "failed"
        return IndexState(status, index, indexer.failure, indexer.updates)

    async def stop(self, repository_id: RepositoryId) -> None:
        """Stops the repository's indexer for good: cancels its attempt (its worker is stopped),
        stops its watch and drops its graph. Its index record stays: removing it is the engine's.
        A repository that is not started is left alone."""
        indexer = self._indexers.get(repository_id)
        if indexer is None:
            return
        await indexer.stop()
        self._indexers.pop(repository_id, None)
        await self._ports.graphs.drop(repository_id)

    async def close(self) -> None:
        """Stops every repository's indexer, concurrently, as `stop` does but leaving the graphs
        to the graph store's own close, and starts no more."""
        self._closed = True
        await asyncio.gather(*(indexer.stop() for indexer in self._indexers.values()))
        self._indexers.clear()


@dataclass(frozen=True)
class _Delays:
    quiet_s: float
    at_most_s: float


class _Indexer:
    """Keeps one repository's index current.

    It holds what the task waits on: a request (`want`, start-up) that is due at once, and the
    notices of a burst of changes, due once none has come for `quiet_s`, and at the latest
    `at_most_s` after the first of the burst. An attempt clears both when it takes the worker, so
    it covers every change marked before; a change marked during an attempt causes one more
    attempt after it. So one attempt runs and one request waits, however many arrive.
    """

    def __init__(
        self,
        repository: Repository,
        ports: IndexPorts,
        delays: _Delays,
        slots: asyncio.Semaphore,
    ) -> None:
        self.repository = repository
        self._ports = ports
        self._delays = delays
        self._slots = slots
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._watch: Watch | None = None
        self._immediate = False
        self._first_notice: float | None = None
        self._last_notice: float | None = None
        self._stopped = False
        self.busy = False
        self.failure: IndexFailure | None = None
        """The failure of the latest attempt that ended; `None` when it succeeded."""

    @property
    def updates(self) -> Updates:
        return "live" if self._watch is None else self._watch.updates

    def idle(self, now: float) -> bool:
        if self.busy or self._wake.is_set():
            return False
        due = self._due_at()
        return due is None or due > now

    async def open(self) -> None:
        """Watches first, then starts the task, so a change made after this returns is seen."""
        excluded = (
            *self._ports.own_folders,
            self._ports.index_dir(self.repository),
            Path(self.repository.path) / ".mage",
        )
        target = WatchTarget(Path(self.repository.path), excluded)
        watch = await self._ports.watcher.start(target, self._on_notice)
        if self._stopped:  # stopped while the watch was being established
            await watch.stop()
            return
        self._watch = watch
        self._task = asyncio.create_task(self._keep(), name=f"indexer {self.repository.id}")

    def request(self) -> None:
        if not self._stopped:
            self._immediate = True
            self._wake.set()

    async def stop(self) -> None:
        """Cancels the task, waiting for the worker to be stopped, then stops the watch. Asking
        again waits for the first stop."""
        self._stopped = True
        if self._task is not None:
            if not self._task.cancelling():
                self._task.cancel()
            await asyncio.wait([self._task])
        if self._watch is not None:
            await self._watch.stop()

    def _on_notice(self, notice: WatchNotice) -> None:
        if self._stopped:
            return
        if notice.updates == "limited":
            self.request()  # the watch failed: no more changes will be heard, so index at once
            return
        now = self._ports.clock.monotonic()
        if self._first_notice is None:
            self._first_notice = now
        self._last_notice = now
        self._wake.set()

    def _due_at(self) -> float | None:
        """When the next attempt is due, in `clock.monotonic()` time, or `None`."""
        if self._immediate:
            return -math.inf
        if self._first_notice is None or self._last_notice is None:
            return None
        return min(
            self._last_notice + self._delays.quiet_s, self._first_notice + self._delays.at_most_s
        )

    async def _keep(self) -> None:
        while True:
            await self._until_due()
            await self._attempt()

    async def _until_due(self) -> None:
        clock = self._ports.clock
        while True:
            self._wake.clear()
            due = self._due_at()
            if due is not None and due <= clock.monotonic():
                return
            if due is None:
                await self._wake.wait()
            else:
                await _first_of(_sleep_until(clock, due), self._wake.wait())

    async def _attempt(self) -> None:
        ports = self._ports
        attempt_id = ports.ids.new("att")
        self.busy = True
        try:
            async with _forwarding(self._announce_phase(attempt_id)) as on_phase, self._slots:
                self._immediate = False
                self._first_notice = self._last_notice = None
                change = await self._index(attempt_id, on_phase)
                self.failure = change.failure
        finally:
            self.busy = False
        await self._announced(
            ports.announcer.index_settled(change), f"the end of attempt {attempt_id}"
        )

    async def _index(self, attempt_id: str, on_phase: Callable[[IndexPhase], None]) -> IndexChange:
        """One attempt: the worker's run, then its index kept. A failure keeps what was there."""
        ports = self._ports
        request = IndexRequest(
            attempt_id,
            self.repository.id,
            self.repository.path,
            str(ports.index_dir(self.repository)),
        )
        try:
            outcome = await ports.worker.run(request, on_phase=on_phase)
        except Exception as error:
            logger.exception(
                "the index of repository %s failed with an error; its indexer goes on",
                self.repository.id,
            )
            outcome = IndexFailure("internal-error", str(error))
        if isinstance(outcome, IndexFailure):
            return IndexChange(self.repository.id, attempt_id, "failed", None, outcome)
        try:
            await self._commit(outcome)
        except Exception as error:
            logger.exception(
                "the index %s of repository %s could not be kept; its indexer goes on",
                outcome.version_label,
                self.repository.id,
            )
            failure = IndexFailure("internal-error", str(error))
            return IndexChange(self.repository.id, attempt_id, "failed", None, failure)
        self._ignore_what_was_left_out(outcome.diagnostics)
        return IndexChange(self.repository.id, attempt_id, "ready", outcome.version_label, None)

    def _ignore_what_was_left_out(self, diagnostics: IndexDiagnostics) -> None:
        """Tells the watch what graphify's walk left out, so a change there wakes nothing: the
        folders it pruned and the files and folders an ignore rule dropped. The walk writes a
        folder with a trailing `/`; `Watch.ignore` takes it without."""
        if self._watch is not None:
            self._watch.ignore(
                [
                    path.removesuffix("/")
                    for path in (*diagnostics.pruned_dirs, *diagnostics.ignored)
                ]
            )

    def _announce_phase(self, attempt_id: str) -> Callable[[IndexPhase], Awaitable[None]]:
        async def announce(phase: IndexPhase) -> None:
            await self._announced(
                self._ports.announcer.index_progress(self.repository.id, attempt_id, phase),
                f"the {phase} phase of attempt {attempt_id}",
            )

        return announce

    async def _announced(self, announcement: Awaitable[None], what: str) -> None:
        """An announcement that fails is logged, and the indexer goes on: the index, its failure
        and the other announcements stand."""
        try:
            await announcement
        except Exception:
            logger.exception("%s of repository %s could not be announced", what, self.repository.id)

    async def _commit(self, indexed: Indexed) -> None:
        """Keeps the record, then loads the graph. When either fails, what was there stays: the
        record is put back as it was, and a failed load keeps the graph it held."""
        ports = self._ports
        index = Index(
            repository_id=self.repository.id,
            version_label=indexed.version_label,
            graphify_version=indexed.graphify_version,
            indexed_at=ports.clock.now(),
            counts=indexed.counts,
            diagnostics=indexed.diagnostics,
            kept=indexed.kept,
            report_sha256=indexed.report_sha256,
            manifest_sha256=indexed.manifest_sha256,
            digests_sha256=indexed.digests_sha256,
            graph_sha256=indexed.graph_sha256,
        )
        previous = await ports.indexes.get(self.repository.id)
        await ports.indexes.put(index)
        try:
            await ports.graphs.load(
                self.repository.id,
                indexed.version_label,
                ports.index_dir(self.repository) / GRAPH_FILE,
                expected_sha256=indexed.graph_sha256,
            )
        except Exception:
            await self._restore(previous)
            raise

    async def _restore(self, previous: Index | None) -> None:
        """Puts the index record back as it was before an index that could not be loaded. A
        failure is logged: the load's own failure is what the attempt reports."""
        try:
            if previous is None:
                await self._ports.indexes.remove(self.repository.id)
            else:
                await self._ports.indexes.put(previous)
        except Exception:
            logger.exception(
                "the index record of repository %s could not be put back", self.repository.id
            )


@asynccontextmanager
async def _forwarding(
    announce: Callable[[IndexPhase], Awaitable[None]],
) -> AsyncGenerator[Callable[[IndexPhase], None]]:
    """The worker's `on_phase`, which is a plain call, with each phase it is given announced in
    order from a task of its own. Leaving normally waits for every phase to be announced; leaving
    by an exception, a cancellation included, drops the ones still waiting."""
    queue = asyncio.Queue[IndexPhase | None]()

    async def forward() -> None:
        while (phase := await queue.get()) is not None:
            await announce(phase)

    forwarder = asyncio.create_task(forward())
    try:
        yield queue.put_nowait
        queue.put_nowait(None)
        await forwarder
    except BaseException:
        forwarder.cancel()
        await asyncio.gather(forwarder, return_exceptions=True)
        raise


async def _sleep_until(clock: Clock, deadline: float) -> None:
    """Returns once `clock.monotonic()` reaches `deadline`. What is left is measured when the
    sleep begins, which may be a little after it was asked for."""
    while (left := deadline - clock.monotonic()) > 0:
        await clock.sleep(left)


async def _first_of(*waits: Awaitable[object]) -> None:
    """Returns once the first of `waits` is done, cancelling the others."""
    tasks = [asyncio.ensure_future(wait) for wait in waits]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
