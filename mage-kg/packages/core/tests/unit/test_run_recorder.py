import asyncio
import logging
from datetime import UTC, datetime

import pytest
from mage_core.events import EventType, NewEvent, RunEvent, RunEventLog
from mage_core.index import model as graphify
from mage_core.json import JsonValue
from mage_core.recorder import RunRecorder
from mage_core.runs import (
    DeriveRequest,
    Run,
    RunAlreadyActive,
    RunError,
    RunNotFound,
    RunStatus,
    StepStatus,
)
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.index.indexers import (
    Announced,
    IndexAnnouncerContract,
    ReadAnnounced,
)
from mage_core.testing.runs import FakeRunStore

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
FAILURE = RunError("commit-unreadable", "blob 0123abc is missing")
FAILURE_PAYLOAD: dict[str, JsonValue] = {
    "type": "commit-unreadable",
    "detail": "blob 0123abc is missing",
}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def runs() -> FakeRunStore:
    return FakeRunStore()


@pytest.fixture
def events() -> FakeRunEventLog:
    return FakeRunEventLog(FakeEventFeed())


@pytest.fixture
def recorder(runs: FakeRunStore, events: FakeRunEventLog, clock: FakeClock) -> RunRecorder:
    return RunRecorder(runs, events, clock)


def new_run(run_id: str = "run_1", repository_id: str = "repo_a") -> Run:
    return Run.new(run_id, repository_id, "derive", START, trigger="manual")


async def holds_key(log: RunEventLog, event: RunEvent, dedupe_key: str) -> bool:
    """Whether `event` was recorded under `dedupe_key`: appending that key again returns it."""
    probe = NewEvent(event.run_id, event.repository_id, event.type, {}, dedupe_key)
    return await log.append(probe) == event


class EngineDied(Exception):
    pass


class DyingLog(FakeRunEventLog):
    """A log whose next append dies, as if the engine stopped between saving a run and appending
    its event."""

    def __init__(self) -> None:
        super().__init__(FakeEventFeed())
        self.dies = False

    async def append(self, event: NewEvent) -> RunEvent:
        if self.dies:
            self.dies = False
            raise EngineDied
        return await super().append(event)


class VanishingRunStore(FakeRunStore):
    """A store whose runs are removed, with their repository, right after they are read."""

    def __init__(self) -> None:
        super().__init__()
        self.vanish = False

    async def get(self, run_id: str) -> Run | None:
        run = await super().get(run_id)
        if self.vanish:
            self._runs.pop(run_id, None)
        return run


class VanishingLog(FakeRunEventLog):
    """A log whose run events fail as a database's would once their run row is gone."""

    def __init__(self) -> None:
        super().__init__(FakeEventFeed())
        self.vanish = False

    async def append(self, event: NewEvent) -> RunEvent:
        if self.vanish and event.run_id is not None:
            raise RunNotFound(event.run_id)
        return await super().append(event)


async def run_through_success(recorder: RunRecorder, run_id: str = "run_1") -> None:
    await recorder.started(run_id)
    for step in (
        "system",
        "structure",
        "behavior",
        "verification",
        "requirements",
        "specification",
        "verdicts",
        "views",
    ):
        await recorder.step_started(run_id, step)
        await recorder.step_finished(run_id, step)
    await recorder.succeeded(run_id)


async def test_queued_adds_the_run_and_appends_run_queued(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog
) -> None:
    run = new_run()

    await recorder.queued(run)

    assert await runs.get("run_1") == run
    (event,) = await events.after(0)
    assert (event.run_id, event.repository_id, event.type, event.payload) == (
        "run_1",
        "repo_a",
        EventType.RUN_QUEUED,
        {"kind": "derive"},
    )
    assert await holds_key(events, event, "run.queued:run_1")


async def test_queued_raises_already_active_naming_the_existing_run(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog
) -> None:
    await recorder.queued(new_run("run_1"))

    with pytest.raises(RunAlreadyActive) as raised:
        await recorder.queued(new_run("run_2"))

    assert (raised.value.repository_id, raised.value.run_id) == ("repo_a", "run_1")
    assert await runs.get("run_2") is None
    assert [event.run_id for event in await events.after(0)] == ["run_1"]


async def test_queueing_the_same_run_twice_adds_it_once(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog
) -> None:
    run = new_run()

    await recorder.queued(run)
    await recorder.queued(run)

    assert await runs.list_all() == [run]
    assert len(await events.after(0)) == 1


def later_step_events(step: str) -> list[tuple[EventType, dict[str, JsonValue], str]]:
    """The events of a step that starts and succeeds with no progress, as the recorder writes
    them."""
    return [
        (EventType.STEP_STARTED, {"step": step}, f"step.started:run_1:{step}"),
        (
            EventType.STEP_FINISHED,
            {"step": step, "status": "succeeded", "error": None},
            f"step.finished:run_1:{step}",
        ),
    ]


async def test_each_transition_writes_one_event_with_its_dedupe_key(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")
    await recorder.progress("run_1", "system", 1, 1)
    await recorder.step_finished("run_1", "system")
    await recorder.step_started("run_1", "structure")
    await recorder.progress("run_1", "structure", 3, 7)
    await recorder.step_finished("run_1", "structure")
    for step in ("behavior", "verification", "requirements", "specification", "verdicts", "views"):
        await recorder.step_started("run_1", step)
        await recorder.step_finished("run_1", step)
    await recorder.succeeded("run_1")

    expected: list[tuple[EventType, dict[str, JsonValue], str]] = [
        (EventType.RUN_QUEUED, {"kind": "derive"}, "run.queued:run_1"),
        (EventType.RUN_STARTED, {}, "run.started:run_1"),
        (EventType.STEP_STARTED, {"step": "system"}, "step.started:run_1:system"),
        (
            EventType.STEP_PROGRESS,
            {"step": "system", "done": 1, "total": 1},
            "step.progress:run_1:system:1",
        ),
        (
            EventType.STEP_FINISHED,
            {"step": "system", "status": "succeeded", "error": None},
            "step.finished:run_1:system",
        ),
        (EventType.STEP_STARTED, {"step": "structure"}, "step.started:run_1:structure"),
        (
            EventType.STEP_PROGRESS,
            {"step": "structure", "done": 3, "total": 7},
            "step.progress:run_1:structure:3",
        ),
        (
            EventType.STEP_FINISHED,
            {"step": "structure", "status": "succeeded", "error": None},
            "step.finished:run_1:structure",
        ),
        *(
            event
            for step in (
                "behavior",
                "verification",
                "requirements",
                "specification",
                "verdicts",
                "views",
            )
            for event in later_step_events(step)
        ),
        (
            EventType.RUN_FINISHED,
            {"status": "succeeded", "error": None},
            "run.finished:run_1",
        ),
    ]
    recorded = await events.after(0)
    assert [(event.type, event.payload) for event in recorded] == [
        (event_type, payload) for event_type, payload, _ in expected
    ]
    assert {(event.run_id, event.repository_id) for event in recorded} == {("run_1", "repo_a")}
    for event, (_, _, dedupe_key) in zip(recorded, expected, strict=True):
        assert await holds_key(events, event, dedupe_key)
    finished = await runs.get("run_1")
    assert finished is not None
    assert finished.status is RunStatus.SUCCEEDED


async def test_a_failed_step_carries_its_error(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")

    await recorder.step_finished("run_1", "system", error=FAILURE)

    last = (await events.after(0))[-1]
    assert (last.type, last.payload) == (
        EventType.STEP_FINISHED,
        {"step": "system", "status": "failed", "error": FAILURE_PAYLOAD},
    )


@pytest.mark.parametrize(
    ("ending", "status", "error"),
    [
        ("failed", "failed", FAILURE_PAYLOAD),
        ("cancelled", "cancelled", None),
        ("interrupted", "interrupted", FAILURE_PAYLOAD),
    ],
)
async def test_run_finished_records_how_the_run_ended(
    recorder: RunRecorder,
    runs: FakeRunStore,
    events: FakeRunEventLog,
    ending: str,
    status: str,
    error: JsonValue,
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")

    match ending:
        case "failed":
            await recorder.failed("run_1", FAILURE)
        case "cancelled":
            await recorder.cancelled("run_1")
        case _:
            await recorder.interrupted("run_1", FAILURE)

    last = (await events.after(0))[-1]
    assert (last.type, last.payload) == (
        EventType.RUN_FINISHED,
        {"status": status, "error": error},
    )
    finished = await runs.get("run_1")
    assert finished is not None
    assert finished.status == status


async def test_replayed_transition_writes_no_second_event(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog, clock: FakeClock
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")
    await recorder.progress("run_1", "system", 3, 10)
    before = await events.after(0)

    # The engine died inside the step; on resume the step runs again from its start.
    clock.advance(1)
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")
    await recorder.progress("run_1", "system", 3, 10)

    assert await events.after(0) == before
    resumed = await runs.get("run_1")
    assert resumed is not None
    assert resumed.step("system").started_at == clock.now()


@pytest.mark.parametrize(
    ("transition", "lost"),
    [("started", EventType.RUN_STARTED), ("cancelled", EventType.RUN_FINISHED)],
)
async def test_a_replay_appends_the_event_a_crash_lost(
    runs: FakeRunStore, clock: FakeClock, transition: str, lost: EventType
) -> None:
    log = DyingLog()
    recorder = RunRecorder(runs, log, clock)
    await recorder.queued(new_run())

    async def record() -> None:
        if transition == "started":
            await recorder.started("run_1")
        else:
            await recorder.cancelled("run_1")

    log.dies = True
    with pytest.raises(EngineDied):
        await record()  # the run is saved, its event is lost
    await record()  # the step is replayed after the restart

    assert [event.type for event in await log.after(0)] == [EventType.RUN_QUEUED, lost]


async def test_progress_events_are_throttled_and_the_final_count_is_written(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog, clock: FakeClock
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")

    for done in range(1, 11):  # a report every 100 ms
        await recorder.progress("run_1", "system", done, 10)
        clock.advance(0.1)

    progress = [e for e in await events.after(0) if e.type is EventType.STEP_PROGRESS]
    assert [event.payload["done"] for event in progress] == [1, 4, 7, 10]
    run = await runs.get("run_1")
    assert run is not None
    assert run.step("system").done == 10


async def test_recording_on_a_missing_run_is_a_no_op(
    recorder: RunRecorder,
    runs: FakeRunStore,
    events: FakeRunEventLog,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="mage_core.recorder"):
        results = [
            await recorder.started("run_gone"),
            await recorder.step_started("run_gone", "system"),
            await recorder.progress("run_gone", "system", 1, 2),
            await recorder.step_finished("run_gone", "system"),
            await recorder.succeeded("run_gone"),
            await recorder.failed("run_gone", FAILURE),
            await recorder.cancelled("run_gone"),
            await recorder.interrupted("run_gone", FAILURE),
        ]

    assert results == [None] * len(results)
    assert await events.after(0) == []
    assert await runs.get("run_gone") is None
    assert len(caplog.records) == len(results)
    assert all("run_gone" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("vanishes", ["before the save", "before the append"])
async def test_a_run_removed_during_a_transition_is_a_logged_no_op(
    clock: FakeClock, caplog: pytest.LogCaptureFixture, vanishes: str
) -> None:
    runs = VanishingRunStore()
    log = VanishingLog()
    recorder = RunRecorder(runs, log, clock)
    await recorder.queued(new_run())
    await recorder.started("run_1")
    recorded = await log.after(0)

    if vanishes == "before the save":
        runs.vanish = True
    else:
        log.vanish = True
    with caplog.at_level(logging.INFO, logger="mage_core.recorder"):
        result = await recorder.step_started("run_1", "system")

    assert result is None
    assert await log.after(0) == recorded
    assert [record.levelno for record in caplog.records] == [logging.INFO]
    assert "run_1" in caplog.records[0].getMessage()


async def test_a_re_executed_step_writes_its_first_progress_report(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")
    await recorder.progress("run_1", "system", 5, 10)

    # Re-executed at once after a crash: the fresh execution's first report is not throttled.
    await recorder.step_started("run_1", "system")
    await recorder.progress("run_1", "system", 0, 10)

    progress = [e for e in await events.after(0) if e.type is EventType.STEP_PROGRESS]
    assert [event.payload["done"] for event in progress] == [5, 0]


async def test_a_finished_run_ignores_later_transitions(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog
) -> None:
    await recorder.queued(new_run())
    await run_through_success(recorder)
    finished = await runs.get("run_1")
    recorded = await events.after(0)

    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")
    await recorder.progress("run_1", "system", 1, 2)
    await recorder.step_finished("run_1", "system", error=FAILURE)
    await recorder.succeeded("run_1")
    await recorder.failed("run_1", FAILURE)
    await recorder.cancelled("run_1")
    await recorder.interrupted("run_1", FAILURE)

    assert await runs.get("run_1") == finished
    assert await events.after(0) == recorded


async def test_repository_events_have_no_run(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    await recorder.repository_added("repo_a")
    await recorder.repository_removed("repo_a")

    added, removed = await events.after(0)
    assert (added.run_id, added.repository_id, added.type, added.payload) == (
        None,
        "repo_a",
        EventType.REPOSITORY_ADDED,
        {"repository_id": "repo_a"},
    )
    assert (removed.run_id, removed.repository_id, removed.type, removed.payload) == (
        None,
        "repo_a",
        EventType.REPOSITORY_REMOVED,
        {"repository_id": "repo_a"},
    )
    assert await holds_key(events, added, "repository.added:repo_a")
    assert await holds_key(events, removed, "repository.removed:repo_a")


async def test_model_changed_records_a_repository_event(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    await recorder.model_changed("repo_a", "rev_1")
    await recorder.model_changed("repo_a", "rev_1")  # a re-executed publish announces it again

    [changed] = await events.after(0)
    assert (changed.run_id, changed.repository_id, changed.type, changed.payload) == (
        None,
        "repo_a",
        EventType.REPOSITORY_MODEL_CHANGED,
        {"repository_id": "repo_a", "version_id": "rev_1"},
    )
    assert str(EventType.REPOSITORY_MODEL_CHANGED) == "repository.model_changed"
    assert await holds_key(events, changed, "repository.model_changed:rev_1")


async def test_run_finished_carries_its_status_and_error(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    await recorder.queued(new_run())
    await run_through_success(recorder)

    finished = (await events.after(0))[-1]
    assert finished.type is EventType.RUN_FINISHED
    assert finished.payload == {"status": "succeeded", "error": None}


async def test_concurrent_transitions_never_lose_an_update(
    recorder: RunRecorder, runs: FakeRunStore
) -> None:
    await recorder.queued(new_run())
    await recorder.started("run_1")
    await recorder.step_started("run_1", "system")

    # A cancel from the API races a progress report from the running step.
    await asyncio.gather(recorder.cancelled("run_1"), recorder.progress("run_1", "system", 5, 10))

    run = await runs.get("run_1")
    assert run is not None
    assert run.status is RunStatus.CANCELLED


async def test_index_settled_is_recorded_once_per_attempt(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    change = graphify.IndexChange("repo_a", "att_1", "ready", graphify.VersionLabel("v1"), None)

    await recorder.index_settled(change)
    await recorder.index_settled(change)

    [event] = await events.after(0)
    assert (event.run_id, event.repository_id, event.type) == (
        None,
        "repo_a",
        EventType.REPOSITORY_INDEX_CHANGED,
    )
    assert event.payload == {
        "repository_id": "repo_a",
        "attempt_id": "att_1",
        "state": "ready",
        "version_label": "v1",
        "error": None,
    }
    assert await holds_key(events, event, "repository.index_changed:att_1")


async def test_index_settled_carries_the_failure_and_no_label_when_failed(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    failure = graphify.IndexFailure("folder-missing", "the repository folder is missing")

    await recorder.index_settled(graphify.IndexChange("repo_a", "att_1", "failed", None, failure))

    [event] = await events.after(0)
    assert (event.payload["state"], event.payload["version_label"], event.payload["error"]) == (
        "failed",
        None,
        {"type": "folder-missing", "detail": "the repository folder is missing"},
    )


async def test_index_progress_is_recorded_once_per_phase_of_an_attempt(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    await recorder.index_progress("repo_a", "att_1", "walk")
    await recorder.index_progress("repo_a", "att_1", "walk")
    await recorder.index_progress("repo_a", "att_1", "extract")
    await recorder.index_progress("repo_a", "att_2", "walk")

    recorded = await events.after(0)
    assert [(e.type, e.payload) for e in recorded] == [
        (
            EventType.REPOSITORY_INDEX_PROGRESS,
            {"repository_id": "repo_a", "attempt_id": attempt, "phase": phase},
        )
        for attempt, phase in (("att_1", "walk"), ("att_1", "extract"), ("att_2", "walk"))
    ]
    assert all(event.run_id is None for event in recorded)
    assert await holds_key(events, recorded[0], "repository.index_progress:att_1:walk")


class TestRunRecorderIndexAnnouncerContract(IndexAnnouncerContract):
    """`RunRecorder` is the indexers' `IndexAnnouncer`, each announcement read back from the log."""

    @pytest.fixture
    def announcer(self, recorder: RunRecorder) -> RunRecorder:
        return recorder

    @pytest.fixture
    def announced(self, events: FakeRunEventLog) -> ReadAnnounced:
        async def read() -> Announced:
            settled: list[graphify.IndexChange] = []
            progress: list[tuple[str, str, graphify.IndexPhase]] = []
            for event in await events.after(0):
                payload = event.payload
                if event.type is EventType.REPOSITORY_INDEX_CHANGED:
                    settled.append(_settled(payload))
                elif event.type is EventType.REPOSITORY_INDEX_PROGRESS:
                    progress.append(_progress(payload))
            return settled, progress

        return read


def _settled(payload: dict[str, JsonValue]) -> graphify.IndexChange:
    """The change a `repository.index_changed` payload of the graphify era announces."""
    repository_id, attempt_id = payload["repository_id"], payload["attempt_id"]
    state, label, error = payload["state"], payload["version_label"], payload["error"]
    assert isinstance(repository_id, str)
    assert isinstance(attempt_id, str)
    assert state in ("ready", "failed")
    assert label is None or isinstance(label, str)
    failure = None
    if error is not None:
        assert isinstance(error, dict)
        kind, detail = error["type"], error["detail"]
        assert kind in ("worker-failed", "timed-out", "folder-missing", "internal-error")
        assert isinstance(detail, str)
        failure = graphify.IndexFailure(kind, detail)
    version = None if label is None else graphify.VersionLabel(label)
    return graphify.IndexChange(repository_id, attempt_id, state, version, failure)


def _progress(payload: dict[str, JsonValue]) -> tuple[str, str, graphify.IndexPhase]:
    repository_id, attempt_id, phase = (
        payload["repository_id"],
        payload["attempt_id"],
        payload["phase"],
    )
    assert isinstance(repository_id, str)
    assert isinstance(attempt_id, str)
    assert phase in ("walk", "extract", "build", "analyse", "write")
    return repository_id, attempt_id, phase


async def test_queued_persists_derive_request_and_planned_steps(
    recorder: RunRecorder, runs: FakeRunStore
) -> None:
    request = DeriveRequest(until="structure", include_views=True, no_resume=True, no_cache=False)
    run = Run.new("run_1", "repo_a", "derive", START, trigger="manual", request=request)

    await recorder.queued(run)

    stored = await runs.get("run_1")
    assert stored == run
    assert stored is not None
    assert stored.request == request
    assert stored.planned_steps == ("system", "structure", "views@structure")


async def test_step_inherited_marks_step_succeeded_and_emits_step_finished(
    recorder: RunRecorder, runs: FakeRunStore, events: FakeRunEventLog
) -> None:
    run = Run.new(
        "run_1",
        "repo_a",
        "derive",
        START,
        trigger="manual",
        request=DeriveRequest(until="structure", include_views=False),
    )
    await recorder.queued(run)
    await recorder.started("run_1")

    updated = await recorder.step_inherited("run_1", "system", seed_version="ver_123")

    assert updated is not None
    step = updated.step("system")
    assert (step.status, step.inherited, step.seed_version) == (
        StepStatus.SUCCEEDED,
        True,
        "ver_123",
    )
    stored = await runs.get("run_1")
    assert stored == updated
    last = (await events.after(0))[-1]
    assert (last.type, last.payload) == (
        EventType.STEP_FINISHED,
        {"step": "system", "status": "succeeded", "error": None},
    )
    assert await holds_key(events, last, "step.finished:run_1:system")


async def test_step_inherited_metadata_survives_later_transitions_and_succeed(
    recorder: RunRecorder, runs: FakeRunStore
) -> None:
    request = DeriveRequest(until="structure", include_views=True)
    run = Run.new("run_1", "repo_a", "derive", START, trigger="manual", request=request)
    await recorder.queued(run)
    await recorder.started("run_1")
    await recorder.step_inherited("run_1", "system", seed_version="ver_seed")
    await recorder.step_started("run_1", "structure")
    await recorder.progress("run_1", "structure", 1, 2)
    await recorder.step_finished("run_1", "structure")
    await recorder.step_started("run_1", "views@structure")
    await recorder.step_finished("run_1", "views@structure")

    finished = await recorder.succeeded("run_1")

    assert finished is not None
    assert finished.status is RunStatus.SUCCEEDED
    assert finished.request == request
    assert finished.step("system").inherited is True
    assert finished.step("system").seed_version == "ver_seed"
    assert finished.step("structure").inherited is False
    assert finished.step("structure").seed_version is None
    assert await runs.get("run_1") == finished


async def test_step_inherited_replay_is_idempotent_and_repairs_lost_event(
    runs: FakeRunStore, clock: FakeClock
) -> None:
    log = DyingLog()
    recorder = RunRecorder(runs, log, clock)
    await recorder.queued(
        Run.new(
            "run_1",
            "repo_a",
            "derive",
            START,
            trigger="manual",
            request=DeriveRequest(until="structure", include_views=False),
        )
    )
    await recorder.started("run_1")

    log.dies = True
    with pytest.raises(EngineDied):
        await recorder.step_inherited("run_1", "system", seed_version="ver_1")
    clock.advance(5)
    replayed = await recorder.step_inherited("run_1", "system", seed_version="ver_2")

    assert replayed is not None
    assert replayed.step("system").seed_version == "ver_1"
    assert replayed.step("system").started_at == START
    assert [e.type for e in await log.after(0)] == [
        EventType.RUN_QUEUED,
        EventType.RUN_STARTED,
        EventType.STEP_FINISHED,
    ]


async def test_recording_step_inherited_on_missing_run_is_a_no_op(
    recorder: RunRecorder, events: FakeRunEventLog
) -> None:
    assert await recorder.step_inherited("run_gone", "system", seed_version="ver_1") is None
    assert await events.after(0) == []
