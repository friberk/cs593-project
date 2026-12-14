"""The indexers of the graphify era: per repository, watch the folder, wait for quiet, index through
the worker port, keep the last good index, and let the latest request win (one runs, one waits).

Every test runs over `fake_indexing()`: the fake worker answers what it is scripted to and holds a
run until released, the fake watcher reports what a test touches, and time moves only through the
fake clock. Where a test orders events, it orders them with the worker's `hold` and `release` and
waits on a condition (`until`), never on time.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
from mage_core.index.model import (
    Index,
    IndexChange,
    IndexDiagnostics,
    IndexFailure,
    IndexPhase,
    VersionLabel,
)
from mage_core.index.worker import FOLDER_MISSING, IndexRequest
from mage_core.repositories import RepositoryId
from mage_core.testing.index.graph import FakeGraphStore, GraphContent
from mage_core.testing.index.indexers import (
    FakeIndexing,
    RecordingIndexAnnouncer,
    fake_indexing,
    index_dir,
)
from mage_core.testing.index.store import FakeIndexStore
from mage_core.testing.index.worker import PHASES, an_indexed
from mage_core.testing.watching import FakeFolderWatcher
from mage_core.watching import OnNotice, Watch, WatchTarget


@pytest.fixture
async def app() -> AsyncIterator[FakeIndexing]:
    async with fake_indexing() as world:
        yield world


async def started_and_indexed(app: FakeIndexing, *labels: str) -> None:
    """Scripts an index of each of `labels` in turn, starts the repository, and waits for its
    first index to end."""
    app.worker.script(*(an_indexed(label) for label in labels))
    await app.indexers.start(app.repository)
    await app.settle()


async def test_starting_a_repository_indexes_it(app: FakeIndexing) -> None:
    app.worker.script(an_indexed("v1"))

    await app.indexers.start(app.repository)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert state.status == "ready"
    assert state.failure is None
    assert state.updates == "live"
    assert state.index is not None
    assert (state.index.version_label, state.index.kept) == ("v1", ("main.py", "README.md"))
    assert state.index.indexed_at == app.clock.now()
    assert await app.indexes.get(app.repository.id) == state.index
    assert await app.graphs.version(app.repository.id) == "v1"
    [request] = app.worker.requests
    assert request == IndexRequest(
        request.attempt_id, "repo_a", "/work/a", str(index_dir(app.repository))
    )


async def test_one_index_runs_per_repository_and_one_waits(app: FakeIndexing) -> None:
    app.worker.script(an_indexed("v1"), an_indexed("v2"))
    app.worker.hold()
    await app.indexers.start(app.repository)
    await app.until(lambda: app.worker.runs == 1)  # the first index is under way

    for _ in range(3):
        app.indexers.want(app.repository.id)
    app.worker.release()
    await app.settle()

    assert app.worker.runs == 2
    state = await app.indexers.state(app.repository.id)
    assert state.index is not None
    assert state.index.version_label == "v2"


async def test_a_notice_is_indexed_after_one_quiet_second(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1", "v2")
    app.touch(app.repository, "src/a.py")
    await app.settle()

    app.clock.advance(0.9)
    await app.settle()
    assert app.worker.runs == 1

    app.clock.advance(0.1)
    await app.settle()
    assert app.worker.runs == 2


async def test_notices_that_keep_coming_are_indexed_after_five_seconds_at_most(
    app: FakeIndexing,
) -> None:
    await started_and_indexed(app, "v1", "v2")

    for _ in range(10):  # one change every half second, each within the quiet second of the last
        app.touch(app.repository, "src/a.py")
        await app.settle()
        assert app.worker.runs == 1
        app.clock.advance(0.5)
        await app.settle()

    assert app.worker.runs == 2


async def test_two_repositories_share_the_single_worker(app: FakeIndexing) -> None:
    second = await app.add_repository("b")
    app.worker.script(an_indexed("v1"), an_indexed("v2"))
    app.worker.hold()

    await app.indexers.start(app.repository)
    await app.indexers.start(second)
    await app.until_status(app.repository, "indexing")
    await app.until_status(second, "indexing")

    assert app.worker.runs == 1  # the second waits for the worker
    app.worker.release()
    await app.settle()
    assert app.worker.runs == 2
    assert [request.repository_id for request in app.worker.requests] == ["repo_a", "repo_b"]
    assert (await app.indexers.state("repo_a")).status == "ready"
    assert (await app.indexers.state("repo_b")).status == "ready"


async def test_a_failed_index_keeps_the_last_good_one(app: FakeIndexing) -> None:
    failure = IndexFailure("worker-failed", "The index worker stopped with exit status 1.")
    await started_and_indexed(app, "v1")
    good = await app.indexes.get(app.repository.id)

    app.worker.script(failure)
    app.indexers.want(app.repository.id)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert (state.status, state.failure) == ("failed", failure)
    assert state.index == good
    assert await app.indexes.get(app.repository.id) == good
    assert await app.graphs.version(app.repository.id) == "v1"


async def test_a_worker_that_raises_fails_the_index_as_internal_error_and_the_indexer_goes_on(
    app: FakeIndexing,
) -> None:
    await started_and_indexed(app, "v1")
    good = await app.indexes.get(app.repository.id)
    app.worker.script(OSError("the output folder cannot be created"), an_indexed("v2"))

    app.indexers.want(app.repository.id)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert (state.status, state.failure) == (
        "failed",
        IndexFailure("internal-error", "the output folder cannot be created"),
    )
    assert state.index == good
    assert await app.graphs.version(app.repository.id) == "v1"

    app.indexers.want(app.repository.id)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert (state.status, state.failure) == ("ready", None)
    assert state.index is not None
    assert state.index.version_label == "v2"


async def test_each_phase_is_announced(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1")

    [request] = app.worker.requests
    assert app.announcer.progress == [
        ("repo_a", request.attempt_id, phase)
        for phase in ("walk", "extract", "build", "analyse", "write")
    ]


async def test_ready_and_failed_are_announced_once_each(app: FakeIndexing) -> None:
    failure = IndexFailure("worker-failed", "The index worker stopped with exit status 1.")
    await started_and_indexed(app, "v1")
    app.worker.script(failure)

    app.indexers.want(app.repository.id)
    await app.settle()

    first, second = app.worker.requests
    assert app.announcer.settled_calls == [
        IndexChange("repo_a", first.attempt_id, "ready", VersionLabel("v1"), None),
        IndexChange("repo_a", second.attempt_id, "failed", None, failure),
    ]


class HeldProgress(RecordingIndexAnnouncer):
    """An announcer whose phases wait for `release()`, and that keeps the order of everything it
    was given in `order`."""

    def __init__(self) -> None:
        super().__init__()
        self.order: list[str] = []
        self.arrived = asyncio.Event()
        self._gate = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def index_progress(
        self, repository_id: RepositoryId, attempt_id: str, phase: IndexPhase
    ) -> None:
        self.arrived.set()
        await self._gate.wait()
        self.order.append(f"progress {phase}")
        await super().index_progress(repository_id, attempt_id, phase)

    async def index_settled(self, change: IndexChange) -> None:
        self.order.append("settled")
        await super().index_settled(change)


async def test_the_phases_are_announced_before_the_end_of_the_attempt() -> None:
    held = HeldProgress()
    async with fake_indexing(announcer=lambda: held) as app:
        app.worker.script(an_indexed("v1"))

        await app.indexers.start(app.repository)
        await app.until(held.arrived.is_set)
        await app.until_indexed(app.repository)  # committed, with its phases still waiting
        held.release()
        await app.settle()

        assert held.order == [*(f"progress {phase}" for phase in PHASES), "settled"]


class FailingAnnouncer(RecordingIndexAnnouncer):
    """An announcer whose first phase and first end fail, as an event log's write can."""

    def __init__(self) -> None:
        super().__init__()
        self._failing = {"phase", "end"}

    async def index_progress(
        self, repository_id: RepositoryId, attempt_id: str, phase: IndexPhase
    ) -> None:
        if "phase" in self._failing:
            self._failing.remove("phase")
            raise OSError("the event log is not writable")
        await super().index_progress(repository_id, attempt_id, phase)

    async def index_settled(self, change: IndexChange) -> None:
        if "end" in self._failing:
            self._failing.remove("end")
            raise OSError("the event log is not writable")
        await super().index_settled(change)


async def test_an_announcer_that_fails_stops_neither_the_index_nor_the_indexer() -> None:
    failing = FailingAnnouncer()
    async with fake_indexing(announcer=lambda: failing) as app:
        await started_and_indexed(app, "v1", "v2")

        state = await app.indexers.state(app.repository.id)
        assert (state.status, state.failure) == ("ready", None)
        assert state.index is not None
        assert state.index.version_label == "v1"
        assert [phase for *_, phase in failing.progress] == list(PHASES[1:])  # the first was lost
        assert failing.settled == []  # the end of the first attempt was lost

        app.indexers.want(app.repository.id)
        await app.settle()

        [second] = failing.settled
        assert (second.state, second.version_label) == ("ready", "v2")


async def test_a_folder_that_is_gone_fails_as_folder_missing_and_does_not_raise(
    app: FakeIndexing,
) -> None:
    await started_and_indexed(app, "v1")
    good = await app.indexes.get(app.repository.id)
    app.worker.script(FOLDER_MISSING, an_indexed("v2"))

    app.touch(app.repository, "src/a.py")
    app.clock.advance(1.0)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert (state.status, state.failure) == ("failed", FOLDER_MISSING)
    assert state.index == good
    assert await app.graphs.version(app.repository.id) == "v1"
    assert app.announcer.settled[-1].failure == FOLDER_MISSING

    app.touch(app.repository, "src/a.py")  # the folder is back
    app.clock.advance(1.0)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert (state.status, state.failure) == ("ready", None)
    assert state.index is not None
    assert state.index.version_label == "v2"
    assert await app.graphs.version(app.repository.id) == "v2"


async def test_a_watch_that_fails_asks_for_an_index_at_once_and_says_so(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1")
    app.worker.script(FOLDER_MISSING)  # the folder is what the watch lost

    app.watcher.fail(Path(app.repository.path))
    await app.settle()  # with no time passing: a failed watch needs no quiet second

    state = await app.indexers.state(app.repository.id)
    assert app.worker.runs == 2
    assert (state.status, state.failure, state.updates) == ("failed", FOLDER_MISSING, "limited")


async def test_a_repository_that_is_not_started_has_the_state_of_its_stored_index(
    app: FakeIndexing,
) -> None:
    nothing = await app.indexers.state(app.repository.id)
    await app.seed_index(app.repository, "old")
    stored = await app.indexers.state(app.repository.id)

    assert (nothing.status, nothing.index, nothing.failure, nothing.updates) == (
        "none",
        None,
        None,
        "live",
    )
    assert (stored.status, stored.failure, stored.updates) == ("ready", None, "live")
    assert stored.index == await app.indexes.get(app.repository.id)
    assert app.worker.runs == 0  # asking for the state starts nothing


async def test_a_repository_with_a_stored_index_is_ready_at_once_and_indexed_afresh(
    app: FakeIndexing,
) -> None:
    await app.seed_index(app.repository, "old")
    app.worker.script(an_indexed("new"))
    app.worker.hold()

    await app.indexers.start(app.repository)
    before = await app.indexers.state(app.repository.id)  # the fakes never yield: not begun
    await app.until_status(app.repository, "indexing")
    during = await app.indexers.state(app.repository.id)
    app.worker.release()
    await app.settle()
    after = await app.indexers.state(app.repository.id)

    assert before.status == "ready"
    assert before.index is not None
    assert before.index.version_label == "old"
    assert during.status == "indexing"
    assert during.index == before.index  # the last good one, until the fresh one is committed
    assert after.status == "ready"
    assert after.index is not None
    assert after.index.version_label == "new"
    assert await app.graphs.version(app.repository.id) == "new"


async def test_want_for_a_repository_that_is_not_started_does_nothing(app: FakeIndexing) -> None:
    app.indexers.want(app.repository.id)
    app.indexers.want("repo_unknown")
    await app.settle()

    assert app.worker.runs == 0


async def test_a_first_index_that_fails_leaves_no_index(app: FakeIndexing) -> None:
    failure = IndexFailure("timed-out", "The index did not finish within 600 s.")
    app.worker.script(failure)

    await app.indexers.start(app.repository)
    before = await app.indexers.state(app.repository.id)
    await app.settle()
    after = await app.indexers.state(app.repository.id)

    assert (before.status, before.index) == ("none", None)
    assert (after.status, after.index, after.failure) == ("failed", None, failure)
    assert await app.graphs.version(app.repository.id) is None


async def test_stop_ends_the_watch_and_drops_the_graph(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1")

    await app.indexers.stop(app.repository.id)

    assert not app.watcher.watches(Path(app.repository.path))
    assert await app.graphs.version(app.repository.id) is None
    assert await app.indexes.get(app.repository.id) is not None  # removing it is the engine's
    app.touch(app.repository, "src/a.py")  # a stopped repository hears nothing and wants nothing
    app.indexers.want(app.repository.id)
    app.clock.advance(10.0)
    await app.settle()
    assert app.worker.runs == 1


async def test_close_stops_every_repository(app: FakeIndexing) -> None:
    second = await app.add_repository("b")
    app.worker.script(an_indexed("v1"), an_indexed("v2"))
    await app.indexers.start(app.repository)
    await app.indexers.start(second)
    await app.settle()

    await app.indexers.close()

    assert not app.watcher.watches(Path(app.repository.path))
    assert not app.watcher.watches(Path(second.path))
    app.indexers.want(app.repository.id)
    app.touch(second, "src/b.py")
    app.clock.advance(10.0)
    await app.settle()
    assert app.worker.runs == 2
    with pytest.raises(RuntimeError, match="closed"):
        await app.indexers.start(app.repository)


async def test_stop_during_a_run_stops_the_worker_and_keeps_nothing_of_it(
    app: FakeIndexing,
) -> None:
    app.worker.script(an_indexed("v1"))
    app.worker.hold()
    await app.indexers.start(app.repository)
    await app.until(lambda: app.worker.runs == 1)  # the worker is under way, held

    await app.indexers.stop(app.repository.id)

    assert app.worker.cancelled == 1  # stop returned only once the worker was stopped
    app.worker.release()
    await app.settle()
    assert await app.indexes.get(app.repository.id) is None
    assert await app.graphs.version(app.repository.id) is None
    assert app.announcer.settled == []
    assert not app.watcher.watches(Path(app.repository.path))


async def test_stop_while_a_request_waits_drops_it_with_the_run(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1")
    app.worker.script(an_indexed("v2"), an_indexed("v3"))
    app.worker.hold()
    app.indexers.want(app.repository.id)
    await app.until(lambda: app.worker.runs == 2)
    app.indexers.want(app.repository.id)  # the one that waits

    await app.indexers.stop(app.repository.id)
    app.worker.release()
    await app.settle()

    assert (app.worker.runs, app.worker.cancelled) == (2, 1)
    stored = await app.indexes.get(app.repository.id)
    assert stored is not None
    assert stored.version_label == "v1"


async def test_stop_while_waiting_for_quiet_cancels_the_wait(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1", "v2")
    app.touch(app.repository, "src/a.py")
    await app.settle()  # the indexer is waiting for the quiet second

    await app.indexers.stop(app.repository.id)
    app.clock.advance(5.0)
    await app.settle()

    assert app.worker.runs == 1


async def test_close_with_runs_in_flight_on_two_repositories_stops_both_workers() -> None:
    async with fake_indexing(workers=2) as app:
        second = await app.add_repository("b")
        app.worker.script(an_indexed("v1"), an_indexed("v2"))
        app.worker.hold()
        await app.indexers.start(app.repository)
        await app.indexers.start(second)
        await app.until(lambda: app.worker.runs == 2)

        await app.indexers.close()

        assert app.worker.cancelled == 2
        app.worker.release()
        await app.settle()
        assert await app.indexes.get(app.repository.id) is None
        assert await app.indexes.get(second.id) is None
        assert app.announcer.settled == []
        assert not app.watcher.watches(Path(app.repository.path))
        assert not app.watcher.watches(Path(second.path))


class HeldPuts(FakeIndexStore):
    """An index store whose `put` waits for `release()`: the worker has ended, and its index is
    not yet kept."""

    def __init__(self) -> None:
        super().__init__()
        self.putting = asyncio.Event()
        self._gate = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def put(self, index: Index) -> None:
        self.putting.set()
        await self._gate.wait()
        await super().put(index)


class HeldEnd(RecordingIndexAnnouncer):
    """An announcer whose `index_settled` waits for `release()`: the index is kept, and its end
    not yet announced."""

    def __init__(self) -> None:
        super().__init__()
        self.announcing = asyncio.Event()
        self._gate = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def index_settled(self, change: IndexChange) -> None:
        self.announcing.set()
        await self._gate.wait()
        await super().index_settled(change)


async def test_a_want_between_the_end_of_a_run_and_its_commit_is_indexed_after_it() -> None:
    held = HeldPuts()
    async with fake_indexing(indexes=lambda: held) as app:
        app.worker.script(an_indexed("v1"), an_indexed("v2"))
        await app.indexers.start(app.repository)
        await app.until(held.putting.is_set)  # the worker has ended; its index is not yet kept

        app.indexers.want(app.repository.id)
        held.release()
        await app.settle()

        assert app.worker.runs == 2
        state = await app.indexers.state(app.repository.id)
        assert state.index is not None
        assert (state.status, state.index.version_label) == ("ready", "v2")


async def test_a_want_between_the_commit_of_a_run_and_its_announcement_is_indexed_after_it() -> (
    None
):
    held = HeldEnd()
    async with fake_indexing(announcer=lambda: held) as app:
        app.worker.script(an_indexed("v1"), an_indexed("v2"))
        await app.indexers.start(app.repository)
        await app.until(held.announcing.is_set)  # the index is kept; its end is not yet announced

        app.indexers.want(app.repository.id)
        held.release()
        await app.settle()

        assert app.worker.runs == 2
        assert [change.version_label for change in held.settled] == ["v1", "v2"]


async def test_a_failed_run_is_followed_by_the_one_that_waited(app: FakeIndexing) -> None:
    failure = IndexFailure("worker-failed", "The index worker stopped with exit status 1.")
    app.worker.script(failure, an_indexed("v1"))
    app.worker.hold()
    await app.indexers.start(app.repository)
    await app.until(lambda: app.worker.runs == 1)
    app.indexers.want(app.repository.id)  # the one that waits

    app.worker.release()
    await app.settle()

    assert app.worker.runs == 2
    assert [(change.state, change.failure) for change in app.announcer.settled] == [
        ("failed", failure),
        ("ready", None),
    ]
    state = await app.indexers.state(app.repository.id)
    assert (state.status, state.failure) == ("ready", None)


async def test_a_change_during_a_run_is_indexed_after_it_once_quiet(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1", "v2", "v3")
    app.worker.hold()
    app.indexers.want(app.repository.id)
    await app.until(lambda: app.worker.runs == 2)

    app.touch(app.repository, "src/a.py")  # while the run is under way
    app.worker.release()
    await app.settle()
    assert app.worker.runs == 2  # its quiet second has not passed

    app.clock.advance(0.9)
    await app.settle()
    assert app.worker.runs == 2
    app.clock.advance(0.1)
    await app.settle()
    assert app.worker.runs == 3


async def test_a_change_that_was_quiet_before_its_run_ended_is_indexed_at_once(
    app: FakeIndexing,
) -> None:
    await started_and_indexed(app, "v1", "v2", "v3")
    app.worker.hold()
    app.indexers.want(app.repository.id)
    await app.until(lambda: app.worker.runs == 2)
    app.touch(app.repository, "src/a.py")
    app.clock.advance(2.0)  # the run is long: the change is quiet by the time it ends

    app.worker.release()
    await app.settle()

    assert app.worker.runs == 3


class BreakableGraphStore(FakeGraphStore):
    """A graph store whose next `load` raises once `break_next()` was called, as a graph that is
    too large or unreadable does, and keeps the graph it held."""

    def __init__(self, files: dict[Path, GraphContent]) -> None:
        super().__init__(files)
        self._broken = False

    def break_next(self) -> None:
        self._broken = True

    async def load(
        self,
        repository_id: RepositoryId,
        version_label: VersionLabel,
        graph_file: Path,
        *,
        expected_sha256: str | None = None,
    ) -> None:
        if self._broken:
            self._broken = False
            raise OSError("the graph is too large to load")
        await super().load(
            repository_id, version_label, graph_file, expected_sha256=expected_sha256
        )


class BreakablePuts(FakeIndexStore):
    """An index store whose `put` raises once, after as many as `break_after(n)` let through
    (`break_next()` is `break_after(0)`)."""

    def __init__(self) -> None:
        super().__init__()
        self._until_broken: int | None = None

    def break_after(self, puts: int) -> None:
        self._until_broken = puts

    def break_next(self) -> None:
        self.break_after(0)

    async def put(self, index: Index) -> None:
        if self._until_broken == 0:
            self._until_broken = None
            raise OSError("the index record cannot be written")
        if self._until_broken is not None:
            self._until_broken -= 1
        await super().put(index)


async def test_a_graph_that_cannot_be_loaded_fails_the_index_and_keeps_the_last_good_one() -> None:
    async with fake_indexing(graphs=BreakableGraphStore) as app:
        assert isinstance(app.graphs, BreakableGraphStore)
        await started_and_indexed(app, "v1")
        good = await app.indexes.get(app.repository.id)
        app.worker.script(an_indexed("v2"), an_indexed("v3"))
        app.graphs.break_next()

        app.indexers.want(app.repository.id)
        await app.settle()

        state = await app.indexers.state(app.repository.id)
        assert (state.status, state.failure) == (
            "failed",
            IndexFailure("internal-error", "the graph is too large to load"),
        )
        assert state.index == good  # the record of the index that could not be loaded is undone
        assert await app.indexes.get(app.repository.id) == good
        assert await app.graphs.version(app.repository.id) == "v1"
        assert app.announcer.settled[-1].state == "failed"

        app.indexers.want(app.repository.id)
        await app.settle()

        assert (await app.indexers.state(app.repository.id)).status == "ready"
        assert await app.graphs.version(app.repository.id) == "v3"


async def test_a_first_graph_that_cannot_be_loaded_leaves_no_index_record() -> None:
    async with fake_indexing(graphs=BreakableGraphStore) as app:
        assert isinstance(app.graphs, BreakableGraphStore)
        app.worker.script(an_indexed("v1"))
        app.graphs.break_next()

        await app.indexers.start(app.repository)
        await app.settle()

        state = await app.indexers.state(app.repository.id)
        assert (state.status, state.index) == ("failed", None)
        assert await app.indexes.get(app.repository.id) is None
        assert await app.graphs.version(app.repository.id) is None


async def test_an_index_record_that_cannot_be_written_keeps_the_last_good_index() -> None:
    async with fake_indexing(indexes=BreakablePuts) as app:
        assert isinstance(app.indexes, BreakablePuts)
        await started_and_indexed(app, "v1", "v2")
        good = await app.indexes.get(app.repository.id)
        app.indexes.break_next()

        app.indexers.want(app.repository.id)
        await app.settle()

        state = await app.indexers.state(app.repository.id)
        assert (state.status, state.failure) == (
            "failed",
            IndexFailure("internal-error", "the index record cannot be written"),
        )
        assert state.index == good
        assert await app.graphs.version(app.repository.id) == "v1"


async def test_a_record_that_cannot_be_put_back_does_not_hide_why_the_index_failed() -> None:
    async with fake_indexing(graphs=BreakableGraphStore, indexes=BreakablePuts) as app:
        assert isinstance(app.graphs, BreakableGraphStore)
        assert isinstance(app.indexes, BreakablePuts)
        await started_and_indexed(app, "v1", "v2")
        app.graphs.break_next()
        app.indexes.break_after(1)  # the new record is written, and the old one cannot come back

        app.indexers.want(app.repository.id)
        await app.settle()

        state = await app.indexers.state(app.repository.id)
        assert (state.status, state.failure) == (
            "failed",
            IndexFailure("internal-error", "the graph is too large to load"),
        )


LEFT_OUT = IndexDiagnostics(
    unclassified=(),
    sensitive=(),
    ignored=("dist/", "notes.txt"),  # as graphify's walk reports them: a folder ends in `/`
    pruned_dirs=("node_modules/", "packages/web/node_modules/"),
    walk_errors=(),
)
LEFT_OUT_PATHS = (
    "node_modules/left-pad/index.js",
    "packages/web/node_modules/react/index.js",
    "dist/bundle.js",
    "notes.txt",
)


async def test_after_an_index_the_watch_ignores_what_graphify_left_out(app: FakeIndexing) -> None:
    app.worker.script(replace(an_indexed("v1"), diagnostics=LEFT_OUT), an_indexed("v2"))
    await app.indexers.start(app.repository)
    await app.settle()

    assert app.watcher.ignored(Path(app.repository.path)) == {
        "dist",
        "notes.txt",
        "node_modules",
        "packages/web/node_modules",
    }  # as `Watch.ignore` takes them: no trailing `/`
    for path in LEFT_OUT_PATHS:
        app.touch(app.repository, path)
    app.clock.advance(10.0)
    await app.settle()
    assert app.worker.runs == 1  # nothing it left out wakes the indexer

    app.touch(app.repository, "src/a.py")
    app.clock.advance(1.0)
    await app.settle()
    assert app.worker.runs == 2


async def test_a_failed_index_leaves_the_ignored_paths_as_they_were(app: FakeIndexing) -> None:
    failure = IndexFailure("worker-failed", "The index worker stopped with exit status 1.")
    app.worker.script(replace(an_indexed("v1"), diagnostics=LEFT_OUT), failure)
    await app.indexers.start(app.repository)
    await app.settle()
    app.indexers.want(app.repository.id)
    await app.settle()
    assert app.worker.runs == 2

    for path in LEFT_OUT_PATHS:
        app.touch(app.repository, path)
    app.clock.advance(10.0)
    await app.settle()

    assert app.worker.runs == 2


async def test_the_next_index_replaces_the_ignored_paths(app: FakeIndexing) -> None:
    app.worker.script(replace(an_indexed("v1"), diagnostics=LEFT_OUT), an_indexed("v2"))
    await app.indexers.start(app.repository)
    await app.settle()
    app.indexers.want(app.repository.id)  # v2 left nothing out
    await app.settle()

    app.touch(app.repository, "dist/bundle.js")
    app.clock.advance(1.0)
    await app.settle()

    assert app.worker.runs == 3


async def test_the_engines_own_folders_never_wake_the_indexer() -> None:
    # the data folder, and with it the index folder, sits inside the repository (the home folder)
    async with fake_indexing(
        own_folders=(Path("/work/a/data"),), data_folder=Path("/work/a/data")
    ) as app:
        await started_and_indexed(app, "v1", "v2")

        app.touch(app.repository, "data/mage.sqlite3")
        app.touch(app.repository, "data/repo_a/index/graph.json")
        app.clock.advance(10.0)
        await app.settle()
        assert app.worker.runs == 1

        app.touch(app.repository, "src/a.py")
        app.clock.advance(1.0)
        await app.settle()
        assert app.worker.runs == 2


async def test_the_index_folder_never_wakes_the_indexer_that_writes_it() -> None:
    async with fake_indexing(data_folder=Path("/work/a/.index")) as app:
        await started_and_indexed(app, "v1", "v2")

        app.touch(app.repository, ".index/repo_a/index/graph.json")
        app.clock.advance(10.0)
        await app.settle()

        assert app.worker.runs == 1


async def test_the_repos_dot_mage_folder_never_wakes_the_indexer(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1", "v2")

    app.touch(app.repository, ".mage/model/System.sysml")
    app.touch(app.repository, ".mage/meta.json")
    app.touch(app.repository, ".mage/index/graph.json")
    app.touch(app.repository, ".mage/history.sqlite3")
    app.clock.advance(10.0)
    await app.settle()

    assert app.worker.runs == 1

    app.touch(app.repository, "vendor/x/.mage/note.txt")
    app.clock.advance(1.0)
    await app.settle()

    assert app.worker.runs == 2


async def test_open_passes_repo_dot_mage_in_watch_target_excluded() -> None:
    seen: list[WatchTarget] = []

    class RecordingWatcher(FakeFolderWatcher):
        async def start(self, target: WatchTarget, on_notice: OnNotice) -> Watch:
            seen.append(target)
            return await super().start(target, on_notice)

    async with fake_indexing(watcher=RecordingWatcher) as app:
        app.worker.script(an_indexed("v1"))
        await app.indexers.start(app.repository)
        await app.settle()

    [target] = seen
    repo_root = Path(app.repository.path)
    assert repo_root / ".mage" in target.excluded
    assert index_dir(app.repository) in target.excluded


async def test_starting_a_started_repository_changes_nothing(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1", "v2")

    await app.indexers.start(app.repository)
    await app.settle()

    assert app.watcher.started == [Path(app.repository.path)]  # one watch
    assert app.worker.runs == 1


async def test_a_repository_can_be_started_again_after_it_was_stopped(app: FakeIndexing) -> None:
    await started_and_indexed(app, "v1", "v2")
    await app.indexers.stop(app.repository.id)

    await app.indexers.start(app.repository)
    await app.settle()

    assert app.watcher.watches(Path(app.repository.path))
    state = await app.indexers.state(app.repository.id)
    assert state.index is not None
    assert (state.status, state.index.version_label) == ("ready", "v2")
    assert await app.graphs.version(app.repository.id) == "v2"


class BrokenWatcher(FakeFolderWatcher):
    """A watcher that cannot start a watch while `broken` is set (the port says it never raises:
    this is the unexpected)."""

    def __init__(self) -> None:
        super().__init__()
        self.broken = True

    async def start(self, target: WatchTarget, on_notice: OnNotice) -> Watch:
        if self.broken:
            raise OSError("the watcher cannot be started")
        return await super().start(target, on_notice)


async def test_a_watch_that_cannot_be_started_leaves_the_repository_not_started() -> None:
    broken = BrokenWatcher()
    async with fake_indexing(watcher=lambda: broken) as app:
        app.worker.script(an_indexed("v1"))

        with pytest.raises(OSError, match="cannot be started"):
            await app.indexers.start(app.repository)
        broken.broken = False
        await app.indexers.start(app.repository)
        await app.settle()

        assert (await app.indexers.state(app.repository.id)).status == "ready"


class HeldWatcher(FakeFolderWatcher):
    """A watcher whose `start` waits for `release()`."""

    def __init__(self) -> None:
        super().__init__()
        self.starting = asyncio.Event()
        self._gate = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def start(self, target: WatchTarget, on_notice: OnNotice) -> Watch:
        self.starting.set()
        await self._gate.wait()
        return await super().start(target, on_notice)


async def test_stop_while_the_watch_is_being_established_leaves_no_watch_behind() -> None:
    held = HeldWatcher()
    async with fake_indexing(watcher=lambda: held) as app:
        starting = asyncio.create_task(app.indexers.start(app.repository))
        await app.until(held.starting.is_set)

        await app.indexers.stop(app.repository.id)
        held.release()
        await starting
        await app.settle()

        assert not app.watcher.watches(Path(app.repository.path))
        assert app.worker.runs == 0


async def test_a_change_wakes_only_the_indexer_of_its_repository(app: FakeIndexing) -> None:
    second = await app.add_repository("b")
    app.worker.script(an_indexed("v1"), an_indexed("v2"), an_indexed("v3"))
    await app.indexers.start(app.repository)
    await app.indexers.start(second)
    await app.settle()

    app.touch(second, "src/b.py")
    app.clock.advance(1.0)
    await app.settle()

    assert [request.repository_id for request in app.worker.requests] == [
        "repo_a",
        "repo_b",
        "repo_b",
    ]


async def test_commit_records_artifact_digests_and_verifies_graph_sha256(
    app: FakeIndexing,
) -> None:
    graph_path = index_dir(app.repository) / "graph.json"
    app.graphs.digests[graph_path] = "4" * 64
    app.worker.script(
        replace(
            an_indexed("v1"),
            report_sha256="1" * 64,
            manifest_sha256="2" * 64,
            digests_sha256="3" * 64,
            graph_sha256="4" * 64,
        )
    )

    await app.indexers.start(app.repository)
    await app.settle()

    saved = await app.indexes.get(app.repository.id)
    assert saved is not None
    assert (
        saved.report_sha256,
        saved.manifest_sha256,
        saved.digests_sha256,
        saved.graph_sha256,
    ) == ("1" * 64, "2" * 64, "3" * 64, "4" * 64)
    assert await app.graphs.version(app.repository.id) == "v1"


async def test_commit_refuses_mismatched_graph_sha256_and_restores_previous(
    app: FakeIndexing,
) -> None:
    await started_and_indexed(app, "v1")
    good = await app.indexes.get(app.repository.id)
    graph_path = index_dir(app.repository) / "graph.json"
    app.graphs.digests[graph_path] = "a" * 64
    app.worker.script(replace(an_indexed("v2"), graph_sha256="b" * 64))

    app.indexers.want(app.repository.id)
    await app.settle()

    state = await app.indexers.state(app.repository.id)
    assert state.status == "failed"
    assert state.index == good
    assert await app.indexes.get(app.repository.id) == good
    assert await app.graphs.version(app.repository.id) == "v1"
