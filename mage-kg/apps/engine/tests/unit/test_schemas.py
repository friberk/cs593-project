"""The API models stay in step with the domain they describe."""

from datetime import UTC, datetime
from typing import get_args

from mage_core.events import EventType, RunEvent
from mage_core.index.graph import NodeKind
from mage_core.index.indexers import IndexStatus
from mage_core.index.model import (
    IndexChange,
    IndexFailure,
    IndexFailureType,
    IndexPhase,
    VersionLabel,
)
from mage_core.recorder import RunRecorder
from mage_core.runs import (
    DECLARED_STEPS,
    DeriveRequest,
    DeriveScope,
    Run,
    RunKind,
    RunStatus,
    RunTrigger,
    StepStatus,
)
from mage_core.testing.clock import FakeClock
from mage_core.testing.events import FakeEventFeed, FakeRunEventLog
from mage_core.testing.runs import FakeRunStore
from mage_core.watching import Updates
from mage_engine.api.schemas import (
    GraphNodeOut,
    IndexErrorOut,
    IndexOut,
    IndexProgressPayload,
    RepositoryIndexChangedEvent,
    RepositoryIndexProgressEvent,
    RepositoryModelChangedEvent,
    RepositoryOut,
    RunEventOut,
    RunFinishedEvent,
    RunFinishedPayload,
    RunOut,
    RunQueuedPayload,
    RunStatusOut,
    StartDerive,
    StepStatusOut,
    TraceEdgeOut,
    TraceNodeOut,
    event_out,
    run_out,
)
from mage_modeling.specs.trace import NodeKind as TraceNodeKind
from mage_modeling.specs.trace import Relation as TraceRelation

START = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)


def test_status_unions_name_every_domain_status() -> None:
    assert get_args(RunStatusOut) == tuple(status.value for status in RunStatus)
    assert get_args(StepStatusOut) == tuple(status.value for status in StepStatus)


def test_every_event_type_has_a_member_of_run_event_out() -> None:
    schema = RunEventOut.model_json_schema()

    assert set(schema["discriminator"]["mapping"]) == {event_type.value for event_type in EventType}


def test_run_kinds_match_the_domain() -> None:
    assert get_args(RunOut.model_fields["kind"].annotation) == get_args(RunKind)
    assert get_args(RunQueuedPayload.model_fields["kind"].annotation) == get_args(RunKind)


async def test_index_changed_events_serialise_with_their_error() -> None:
    events = FakeRunEventLog(FakeEventFeed())
    recorder = RunRecorder(FakeRunStore(), events, FakeClock(START))
    failure = IndexFailure("timed-out", "The index did not finish within 600 s.")

    await recorder.index_settled(IndexChange("repo_a", "att_1", "failed", None, failure))
    await recorder.index_settled(IndexChange("repo_a", "att_2", "ready", VersionLabel("v2"), None))

    failed, ready = [event_out(event) for event in await events.after(0)]
    assert isinstance(failed.root, RepositoryIndexChangedEvent)
    assert failed.model_dump(mode="json", exclude={"at"}) == {
        "id": 1,
        "type": "repository.index_changed",
        "run_id": None,
        "repository_id": "repo_a",
        "payload": {
            "repository_id": "repo_a",
            "attempt_id": "att_1",
            "state": "failed",
            "version_label": None,
            "error": {"type": "timed-out", "detail": "The index did not finish within 600 s."},
        },
    }
    assert isinstance(ready.root, RepositoryIndexChangedEvent)
    payload = ready.root.payload
    assert (payload.state, payload.version_label, payload.error) == ("ready", "v2", None)
    assert get_args(IndexErrorOut.model_fields["type"].annotation) == get_args(IndexFailureType)


async def test_index_progress_events_serialise_with_their_phase() -> None:
    events = FakeRunEventLog(FakeEventFeed())
    recorder = RunRecorder(FakeRunStore(), events, FakeClock(START))

    await recorder.index_progress("repo_a", "att_1", "extract")

    [progress] = [event_out(event) for event in await events.after(0)]
    assert isinstance(progress.root, RepositoryIndexProgressEvent)
    assert progress.model_dump(mode="json", exclude={"at"}) == {
        "id": 1,
        "type": "repository.index_progress",
        "run_id": None,
        "repository_id": "repo_a",
        "payload": {"repository_id": "repo_a", "attempt_id": "att_1", "phase": "extract"},
    }
    assert get_args(IndexProgressPayload.model_fields["phase"].annotation) == get_args(IndexPhase)


async def test_model_changed_events_serialise_with_their_version() -> None:
    events = FakeRunEventLog(FakeEventFeed())
    recorder = RunRecorder(FakeRunStore(), events, FakeClock(START))

    await recorder.model_changed("repo_a", "rev_1")

    [changed] = [event_out(event) for event in await events.after(0)]
    assert isinstance(changed.root, RepositoryModelChangedEvent)
    assert changed.model_dump(mode="json", exclude={"at"}) == {
        "id": 1,
        "type": "repository.model_changed",
        "run_id": None,
        "repository_id": "repo_a",
        "payload": {"repository_id": "repo_a", "version_id": "rev_1"},
    }


def test_a_derive_run_maps_its_kind() -> None:
    run = Run.new("run_1", "repo_a", "derive", START, trigger="manual")

    out = run_out(run)

    assert (out.kind, [step.name for step in out.steps]) == (
        "derive",
        [
            "system",
            "structure",
            "behavior",
            "verification",
            "requirements",
            "specification",
            "verdicts",
            "views",
        ],
    )
    assert RunQueuedPayload.model_validate({"kind": "derive"}).kind == "derive"


def test_literal_unions_match_the_domain() -> None:
    assert get_args(RepositoryOut.model_fields["updates"].annotation) == get_args(Updates.__value__)
    assert get_args(RunOut.model_fields["trigger"].annotation) == get_args(RunTrigger)


def test_code_graph_unions_match_the_domain() -> None:
    assert get_args(GraphNodeOut.model_fields["kind"].annotation) == get_args(NodeKind)
    statuses = get_args(IndexOut.model_fields["status"].annotation)
    assert set(statuses) == set(get_args(IndexStatus.__value__)) - {"none"}


def test_a_run_finished_payload_names_a_status_and_an_error_and_no_tree() -> None:
    assert set(RunFinishedPayload.model_fields) == {"status", "error"}
    finished = RunEvent(
        1,
        "run_1",
        "repo_a",
        EventType.RUN_FINISHED,
        {"status": "succeeded", "error": None},
        START,
    )

    out = event_out(finished).root

    assert isinstance(out, RunFinishedEvent)
    assert out.payload == RunFinishedPayload(status="succeeded", error=None)


def test_trace_unions_match_the_trace() -> None:
    assert get_args(TraceNodeOut.model_fields["kind"].annotation) == get_args(
        TraceNodeKind.__value__
    )
    assert get_args(TraceEdgeOut.model_fields["relation"].annotation) == get_args(
        TraceRelation.__value__
    )


def test_start_derive_and_run_out_expose_until_target_and_options() -> None:
    assert get_args(StartDerive.model_fields["until"].annotation) == DECLARED_STEPS["derive"]
    assert get_args(StartDerive.model_fields["scope"].annotation) == get_args(DeriveScope)
    assert get_args(RunOut.model_fields["until"].annotation) == DECLARED_STEPS["derive"]
    default_start = StartDerive()
    assert (default_start.scope, default_start.parts) == ("full", [])
    drifted_start = StartDerive(scope="drifted", parts=["Payments::Payments"])
    assert (drifted_start.scope, drifted_start.parts) == ("drifted", ["Payments::Payments"])
    partial = Run.new(
        "run_p",
        "repo_a",
        "derive",
        START,
        trigger="manual",
        request=DeriveRequest(until="structure", include_views=True, no_resume=True, no_cache=True),
    )
    out = run_out(partial)
    assert (out.until, out.include_views) == ("structure", True)
    assert [step.name for step in out.steps] == ["system", "structure", "views@structure"]
