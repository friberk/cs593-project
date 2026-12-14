"""Starting a derivation, the request that waits for it, and what happens when it ends.

The derive job here is a flow of one durable task per run that holds until the test opens its
gate and then ends as the test scripts (`Derivations`): the real job is the engine's.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime

import pytest
from mage_core.events import EventType, RunEvent
from mage_core.jobs import JobState
from mage_core.json import JsonValue
from mage_core.modelstore import (
    INCREMENTAL_MIN_WORKFLOW_REVISION,
    CheckpointMetadata,
    ModelStore,
    ModelVersion,
    ModelVersionId,
    select_drifted_baseline,
)
from mage_core.recorder import RunRecorder
from mage_core.repositories import Repository, RepositoryNotFound, RepositoryNotIndexed
from mage_core.runs import (
    DECLARED_STEPS,
    DeriveRequest,
    Run,
    RunError,
    RunStatus,
)
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import WAIT_S, FakeApp, fake_app
from mage_core.testing.derive import Derivations, define_derivation
from mage_core.testing.drift import FakeDriftCheck
from mage_core.testing.events import FakeEventFeed
from mage_core.testing.jobs import FakeJobRunner
from mage_core.testing.runs import FakeRunStore
from mage_core.testing.sysml import BOOKSHOP, DOCUMENTS
from mage_core.usecases import cancel_run, reconcile_runs, remove_repository
from mage_core.usecases.derive import (
    DeriveBaselineUnavailable,
    DeriveNoDrift,
    DeriveRequestInvalid,
    derive_finished,
    follow_derive_endings,
    start_derive,
    start_derive_without_waiting,
)
from mage_core.usecases.ports import AppPorts

AT = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


@dataclass
class Derived:
    app: FakeApp
    repository: Repository
    derivations: Derivations

    @property
    def ports(self) -> AppPorts:
        return self.app.ports

    async def runs(self) -> list[Run]:
        """Every run of the repository, oldest first."""
        return list(reversed(await self.ports.runs.list_all(repository_id=self.repository.id)))

    async def until_status(self, run_id: str, status: RunStatus) -> Run:
        async with asyncio.timeout(WAIT_S):
            while True:
                run = await self.ports.runs.get(run_id)
                assert run is not None
                if run.status is status:
                    return run
                await asyncio.sleep(0)


@pytest.fixture
async def derived() -> AsyncIterator[Derived]:
    async with fake_app() as app:
        derivations = Derivations()
        await define_derivation(app, derivations)
        yield Derived(app, await app.index(), derivations)


@pytest.fixture
async def with_parts() -> AsyncIterator[Derived]:
    async with fake_app() as app:
        derivations = Derivations(parts=("billing", "payments"))
        await define_derivation(app, derivations)
        yield Derived(app, await app.index(), derivations)


async def test_deriving_starts_a_run_with_one_step_per_pass(derived: Derived) -> None:
    run = await start_derive(derived.ports, derived.repository.id)

    await derived.derivations.until_entered(run.id)
    assert (run.kind, run.trigger, run.repository_id) == ("derive", "manual", derived.repository.id)
    assert [step.name for step in run.steps] == list(DECLARED_STEPS["derive"])
    assert derived.derivations.arguments == {
        run.id: {
            "repository_id": derived.repository.id,
            "request": {
                "until": "views",
                "include_views": True,
                "no_resume": False,
                "no_cache": False,
                "scope": "full",
                "parts": [],
            },
        }
    }
    recorded = await derived.ports.runs.get(run.id)
    assert recorded is not None
    assert recorded.status is RunStatus.RUNNING


async def test_a_repository_without_an_index_cannot_be_derived() -> None:
    async with fake_app() as app:
        await define_derivation(app, Derivations())
        repository = await app.store()  # stored, but its indexer never ran

        with pytest.raises(RepositoryNotIndexed) as raised:
            await start_derive(app.ports, repository.id)

        assert raised.value.repository_id == repository.id
        assert await app.ports.runs.list_all() == []


async def test_a_repository_that_is_not_there_cannot_be_derived(derived: Derived) -> None:
    with pytest.raises(RepositoryNotFound):
        await start_derive(derived.ports, "repo_nope")


async def test_start_derive_asks_for_no_key(derived: Derived) -> None:
    """The work runs in a coding agent's sessions, signed in as the agent is: the engine holds no
    model provider's key, so nothing in its ports says whether one is set, and a run starts."""
    run = await start_derive(derived.ports, derived.repository.id)

    assert [f.name for f in fields(AppPorts) if "key" in f.name] == []
    await derived.derivations.until_entered(run.id)
    assert derived.derivations.arguments == {
        run.id: {
            "repository_id": derived.repository.id,
            "request": {
                "until": "views",
                "include_views": True,
                "no_resume": False,
                "no_cache": False,
                "scope": "full",
                "parts": [],
            },
        }
    }


async def test_a_request_while_a_run_is_active_waits_and_returns_the_active_run(
    derived: Derived,
) -> None:
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)

    second = await start_derive(derived.ports, derived.repository.id)

    assert second.id == first.id
    assert [run.id for run in await derived.runs()] == [first.id]
    assert derived.ports.derive_waiting == {derived.repository.id: DeriveRequest()}


async def test_a_request_that_does_not_wait_names_the_active_run_and_keeps_nothing(
    derived: Derived,
) -> None:
    first = await start_derive_without_waiting(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.run.id)

    second = await start_derive_without_waiting(derived.ports, derived.repository.id)

    assert (first.started, second.started) == (True, False)
    assert second.run.id == first.run.id
    assert [run.id for run in await derived.runs()] == [first.run.id]
    assert derived.ports.derive_waiting == {}


async def test_two_requests_that_do_not_wait_made_at_once_start_one_run(derived: Derived) -> None:
    both = await asyncio.gather(
        start_derive_without_waiting(derived.ports, derived.repository.id),
        start_derive_without_waiting(derived.ports, derived.repository.id),
    )

    assert sorted(start.started for start in both) == [False, True]
    assert both[0].run.id == both[1].run.id
    assert len(await derived.runs()) == 1
    assert derived.ports.derive_waiting == {}


async def test_three_requests_while_one_runs_start_exactly_one_more(derived: Derived) -> None:
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)
    for _ in range(3):
        await start_derive(derived.ports, derived.repository.id)
    derived.derivations.release(first.id)
    await derived.until_status(first.id, RunStatus.SUCCEEDED)

    started = await derive_finished(derived.ports, derived.repository.id)
    again = await derive_finished(derived.ports, derived.repository.id)

    assert started is not None
    assert started.id != first.id
    assert again is None
    assert [run.id for run in await derived.runs()] == [first.id, started.id]
    assert derived.ports.derive_waiting == {}


async def test_nothing_waits_so_the_end_of_a_run_starts_nothing(derived: Derived) -> None:
    run = await start_derive(derived.ports, derived.repository.id)
    derived.derivations.release(run.id)
    await derived.until_status(run.id, RunStatus.SUCCEEDED)

    assert await derive_finished(derived.ports, derived.repository.id) is None
    assert [r.id for r in await derived.runs()] == [run.id]


async def test_the_waiting_request_waits_on_while_a_run_is_still_active(derived: Derived) -> None:
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)
    await start_derive(derived.ports, derived.repository.id)

    assert await derive_finished(derived.ports, derived.repository.id) is None

    assert [run.id for run in await derived.runs()] == [first.id]
    assert derived.ports.derive_waiting == {derived.repository.id: DeriveRequest()}


async def test_a_request_made_as_the_active_run_ends_is_not_lost() -> None:
    """The active run ends between the refusal and the request being kept: the request starts a
    run itself, once."""

    class EndsWhenAsked(FakeRunStore):
        def __init__(self) -> None:
            super().__init__()
            self.ends: str | None = None

        async def get(self, run_id: str) -> Run | None:
            run = await super().get(run_id)
            if run is not None and run_id == self.ends:
                self.ends = None
                run = run.cancel(AT)
                await self.save(run)
            return run

    runs = EndsWhenAsked()
    async with fake_app(runs=runs) as app:
        derivations = Derivations()
        await define_derivation(app, derivations)
        repository = await app.index()
        first = await start_derive(app.ports, repository.id)
        await derivations.until_entered(first.id)
        runs.ends = first.id

        second = await start_derive(app.ports, repository.id)

        assert second.id != first.id
        assert second.status in {RunStatus.QUEUED, RunStatus.RUNNING}
        assert [run.id for run in await runs.list_all()] == [second.id, first.id]
        assert app.ports.derive_waiting == {}


async def test_a_waiting_request_for_a_repository_that_is_gone_is_dropped(derived: Derived) -> None:
    derived.ports.derive_waiting["repo_gone"] = DeriveRequest()

    assert await derive_finished(derived.ports, "repo_gone") is None
    assert derived.ports.derive_waiting == {}


async def test_removing_a_repository_forgets_its_waiting_request() -> None:
    """Removal cancels the active run; that cancel must not start the request that waited."""

    class Submits(FakeJobRunner):
        submitted: list[str] = []  # noqa: RUF012  (one runner per test)

        async def submit(
            self, run_id: str, kind: str, *, partition_key: str, argument: JsonValue
        ) -> None:
            self.submitted.append(run_id)
            await super().submit(run_id, kind, partition_key=partition_key, argument=argument)

    runner: list[Submits] = []

    def make_jobs(recorder: RunRecorder) -> Submits:
        runner.append(Submits(recorder))
        return runner[0]

    async with fake_app(make_jobs=make_jobs) as app:
        derivations = Derivations()
        await define_derivation(app, derivations)
        repository = await app.index()
        first = await start_derive(app.ports, repository.id)
        await derivations.until_entered(first.id)
        await start_derive(app.ports, repository.id)

        await remove_repository(app.ports, repository.id)

        assert app.ports.derive_waiting == {}
        assert runner[0].submitted == [first.id]
        assert await app.ports.runs.list_all() == []


async def test_cancelling_a_derivation_stops_it_and_keeps_its_draft(derived: Derived) -> None:
    run = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(run.id)
    models: ModelStore = derived.ports.models
    draft = SysmlDocument("Bookshop.sysml", BOOKSHOP)
    await models.begin_run(derived.repository.id, run.id, seed=[draft])

    cancelled = await cancel_run(derived.ports, run.id)

    assert cancelled.status is RunStatus.CANCELLED
    async with asyncio.timeout(WAIT_S):
        await derived.derivations.cut_off(run.id).wait()
    assert (await derived.ports.jobs.status(run.id)).state is JobState.CANCELLED
    assert await models.documents(derived.repository.id, run.id) == (draft,)
    assert await models.current(derived.repository.id) is None


async def test_cancelling_a_derivation_stops_its_part_jobs_too(with_parts: Derived) -> None:
    run = await start_derive(with_parts.ports, with_parts.repository.id)
    with_parts.derivations.release(run.id)
    for part in with_parts.derivations.parts:
        await with_parts.derivations.until_entered(f"{run.id}/{part}")

    await cancel_run(with_parts.ports, run.id)

    for part in with_parts.derivations.parts:
        async with asyncio.timeout(WAIT_S):
            await with_parts.derivations.cut_off(f"{run.id}/{part}").wait()
    assert await with_parts.ports.jobs.child_states(run.id) == {
        "billing": JobState.CANCELLED,
        "payments": JobState.CANCELLED,
    }


async def test_cancelling_the_active_run_starts_the_waiting_request(derived: Derived) -> None:
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)
    await start_derive(derived.ports, derived.repository.id)

    await cancel_run(derived.ports, first.id)

    runs = await derived.runs()
    assert [run.status for run in runs] == [RunStatus.CANCELLED, runs[1].status]
    assert len(runs) == 2
    assert runs[1].is_active
    assert derived.ports.derive_waiting == {}
    await derived.derivations.until_entered(runs[1].id)


async def test_cancelling_a_run_nobody_waits_for_starts_nothing(derived: Derived) -> None:
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)

    await cancel_run(derived.ports, first.id)

    assert [run.id for run in await derived.runs()] == [first.id]


@pytest.fixture
async def following(derived: Derived) -> AsyncIterator[Derived]:
    follower = asyncio.create_task(follow_derive_endings(derived.ports))
    yield derived
    follower.cancel()
    await asyncio.gather(follower, return_exceptions=True)


async def request_while_running(derived: Derived) -> Run:
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)
    await start_derive(derived.ports, derived.repository.id)
    return first


async def until_runs(derived: Derived, count: int) -> list[Run]:
    """The repository's runs once there are `count` of them (a state to poll, within a deadline)."""
    async with asyncio.timeout(WAIT_S):
        while len(runs := await derived.runs()) < count:  # noqa: ASYNC110
            await asyncio.sleep(0)
    return runs


async def until_a_second_run(derived: Derived) -> Run:
    return (await until_runs(derived, 2))[1]


async def test_the_waiting_request_starts_when_the_run_succeeds(following: Derived) -> None:
    first = await request_while_running(following)

    following.derivations.release(first.id)

    second = await until_a_second_run(following)
    assert second.id != first.id
    assert (await following.until_status(first.id, RunStatus.SUCCEEDED)).id == first.id
    assert following.ports.derive_waiting == {}


async def test_the_waiting_request_starts_when_the_run_fails(following: Derived) -> None:
    first = await request_while_running(following)

    following.derivations.failing.add(first.id)
    following.derivations.release(first.id)

    second = await until_a_second_run(following)
    failed = await following.until_status(first.id, RunStatus.FAILED)
    assert failed.error is not None
    assert failed.error.type == "derive-stopped"
    assert second.id != first.id


async def test_the_waiting_request_starts_when_the_run_is_cancelled(following: Derived) -> None:
    first = await request_while_running(following)

    await cancel_run(following.ports, first.id)

    await until_a_second_run(following)
    runs = await following.runs()
    assert runs[0].status is RunStatus.CANCELLED
    assert len(runs) == 2  # the canceller and the follower together started one run


async def test_the_waiting_request_starts_when_the_run_ends_after_a_restart_of_its_job(
    following: Derived,
) -> None:
    """The job's workflow is killed and resumed (as DBOS does after an engine restart): the run
    ends once, and the request waiting at that moment starts once."""
    first = await request_while_running(following)
    runner = following.ports.jobs
    assert hasattr(runner, "restart")  # the fake's stand-in for DBOS resuming the job
    await runner.kill(first.id)  # type: ignore[attr-defined]
    await runner.restart(first.id)  # type: ignore[attr-defined]
    following.derivations.release(first.id)

    await until_a_second_run(following)
    assert (await following.until_status(first.id, RunStatus.SUCCEEDED)).id == first.id
    assert len(await following.runs()) == 2


async def test_the_waiting_request_starts_when_a_run_is_interrupted_at_start_up(
    following: Derived,
) -> None:
    first = await request_while_running(following)

    await following.ports.recorder.interrupted(first.id, RunError("interrupted", "stopped"))

    await until_a_second_run(following)
    assert len(await following.runs()) == 2


async def test_a_waiting_request_does_not_survive_a_restart() -> None:
    """The waiting set is in memory: an engine started again has none, so the run it finds
    ended (here interrupted by start-up reconciliation) starts nothing. The user asks again."""
    async with fake_app() as before:
        derivations = Derivations()
        await define_derivation(before, derivations)
        repository = await before.index()
        first = await start_derive(before.ports, repository.id)
        await derivations.until_entered(first.id)
        await start_derive(before.ports, repository.id)
        assert before.ports.derive_waiting == {repository.id: DeriveRequest()}

        async with fake_app(after=before) as after:
            await define_derivation(after, Derivations())
            assert after.ports.derive_waiting == {}

            await reconcile_runs(after.ports)

            interrupted = await after.ports.runs.get(first.id)
            assert interrupted is not None
            assert interrupted.status is RunStatus.INTERRUPTED
            assert await derive_finished(after.ports, repository.id) is None
            assert [run.id for run in await after.ports.runs.list_all()] == [first.id]


async def test_a_request_the_follower_never_heard_the_end_of_is_started_when_its_feed_lags(
    derived: Derived,
) -> None:
    """The feed drops events for a subscriber that falls behind. Then the follower looks for the
    requests that wait with nothing running, and starts them."""
    ports = replace(derived.ports, feed=FakeEventFeed(buffer=1))
    follower = asyncio.create_task(follow_derive_endings(ports))
    try:
        await asyncio.sleep(0)  # the follower subscribes and finds nothing to start
        ports.derive_waiting[derived.repository.id] = DeriveRequest()  # a run ended, unheard
        for id_ in (1, 2):  # two events at once into a buffer of one
            ports.feed.publish(RunEvent(id_, None, "x", EventType.REPOSITORY_ADDED, {}, AT))

        await until_runs(derived, 1)
    finally:
        follower.cancel()
        await asyncio.gather(follower, return_exceptions=True)
    assert ports.derive_waiting == {}


async def test_a_failure_hearing_an_ending_does_not_stop_the_follower_or_lose_the_request() -> None:
    """The store cannot be read once, as the follower looks at the run that ended: it is logged,
    and the follower looks again for the requests that wait with nothing running."""

    class FailsOnce(FakeRunStore):
        def __init__(self) -> None:
            super().__init__()
            self.fails = False

        async def get(self, run_id: str) -> Run | None:
            run = await super().get(run_id)
            if self.fails and run is not None and run.is_terminal:  # the follower's look
                self.fails = False
                raise OSError("the database is busy")
            return run

    runs = FailsOnce()
    async with fake_app(runs=runs) as app:
        derivations = Derivations()
        await define_derivation(app, derivations)
        repository = await app.index()
        follower = asyncio.create_task(follow_derive_endings(app.ports))
        try:
            first = await start_derive(app.ports, repository.id)
            await derivations.until_entered(first.id)
            await start_derive(app.ports, repository.id)

            runs.fails = True
            derivations.release(first.id)

            async with asyncio.timeout(WAIT_S):
                while len(await app.ports.runs.list_all()) < 2:  # noqa: ASYNC110
                    await asyncio.sleep(0)
            assert not follower.done()
        finally:
            follower.cancel()
            await asyncio.gather(follower, return_exceptions=True)


async def test_waiting_derive_requests_coalesce_to_the_superset(derived: Derived) -> None:
    first = await start_derive(
        derived.ports,
        derived.repository.id,
        DeriveRequest(until="system", include_views=False, no_resume=False, no_cache=False),
    )
    await derived.derivations.until_entered(first.id)
    assert [step.name for step in first.steps] == ["system"]

    await start_derive(
        derived.ports,
        derived.repository.id,
        DeriveRequest(until="structure", include_views=False, no_resume=False, no_cache=True),
    )
    await start_derive(
        derived.ports,
        derived.repository.id,
        DeriveRequest(until="behavior", include_views=True, no_resume=False, no_cache=False),
    )
    expected = DeriveRequest(until="behavior", include_views=True, no_resume=False, no_cache=True)
    assert derived.ports.derive_waiting == {derived.repository.id: expected}

    derived.derivations.release(first.id)
    await derived.until_status(first.id, RunStatus.SUCCEEDED)
    queued = await derive_finished(derived.ports, derived.repository.id)
    assert queued is not None
    await derived.derivations.until_entered(queued.id)
    assert queued.request == expected
    assert [step.name for step in queued.steps] == [
        "system",
        "structure",
        "behavior",
        "views@behavior",
    ]
    assert derived.derivations.arguments[queued.id] == {
        "repository_id": derived.repository.id,
        "request": {
            "until": "behavior",
            "include_views": True,
            "no_resume": False,
            "no_cache": True,
            "scope": "full",
            "parts": [],
        },
    }
    assert derived.ports.derive_waiting == {}


async def test_start_derive_without_waiting_threads_request_and_keeps_active_until(
    derived: Derived,
) -> None:
    req = DeriveRequest(until="structure", include_views=False, no_resume=True, no_cache=False)
    started = await start_derive_without_waiting(derived.ports, derived.repository.id, req)
    assert started.started is True
    assert started.run.request == req
    await derived.derivations.until_entered(started.run.id)

    busy = await start_derive_without_waiting(
        derived.ports, derived.repository.id, DeriveRequest(until="verdicts")
    )
    assert busy.started is False
    assert busy.run.id == started.run.id
    assert busy.run.request.until == "structure"
    assert derived.ports.derive_waiting == {}


_FULL_SEMANTIC = (
    "system",
    "structure",
    "behavior",
    "verification",
    "requirements",
    "specification",
    "verdicts",
)


def _checkpoint(
    *,
    completed: tuple[str, ...] = _FULL_SEMANTIC,
    revision: int = INCREMENTAL_MIN_WORKFLOW_REVISION,
    digests_sha256: str = "d" * 64,
    graph_sha256: str = "g" * 64,
    code_version: str = "v1",
) -> CheckpointMetadata:
    return CheckpointMetadata(
        last_semantic_stage=completed[-1],
        completed_stages=completed,
        code_version=code_version,
        digests_sha256=digests_sha256,
        graph_sha256=graph_sha256,
        workflow_revision=revision,
        effective_policies={"review": "behavior-specification"},
    )


async def _publish_baseline(
    derived: Derived,
    *,
    run_id: str = "run_seed",
    pass_name: str = "verdicts",
    checkpoint: CheckpointMetadata | None = None,
) -> ModelVersion:
    await derived.ports.models.begin_run(derived.repository.id, run_id, seed=DOCUMENTS)
    return await derived.ports.models.publish(
        derived.repository.id,
        run_id,
        pass_name,
        code_version="cv-seed",
        checkpoint=checkpoint,
    )


def test_select_drifted_baseline_picks_newest_full_semantic_wf25_ignoring_digests() -> None:
    assert INCREMENTAL_MIN_WORKFLOW_REVISION == 25
    versions = (
        ModelVersion(
            id=ModelVersionId("v_proj"),
            repository_id="repo_1",
            run_id="run_4",
            pass_name="views",
            code_version="cv-4",
            published_at=AT,
            checkpoint=None,
        ),
        ModelVersion(
            id=ModelVersionId("v_partial"),
            repository_id="repo_1",
            run_id="run_3",
            pass_name="structure",
            code_version="cv-3",
            published_at=AT,
            checkpoint=_checkpoint(completed=("system", "structure"), revision=25),
        ),
        ModelVersion(
            id=ModelVersionId("v_no_cp"),
            repository_id="repo_1",
            run_id="run_2",
            pass_name="verdicts",
            code_version="cv-2",
            published_at=AT,
            checkpoint=None,
        ),
        ModelVersion(
            id=ModelVersionId("v_new_mismatch_digest"),
            repository_id="repo_1",
            run_id="run_2",
            pass_name="verdicts",
            code_version="cv-different",
            published_at=AT,
            checkpoint=_checkpoint(
                revision=25, digests_sha256="x" * 64, graph_sha256="y" * 64, code_version="cv-other"
            ),
        ),
        ModelVersion(
            id=ModelVersionId("v_old_wf24"),
            repository_id="repo_1",
            run_id="run_1",
            pass_name="verdicts",
            code_version="cv-1",
            published_at=AT,
            checkpoint=_checkpoint(revision=24),
        ),
    )

    selected = select_drifted_baseline(versions)
    assert selected is not None
    assert selected.id == ModelVersionId("v_new_mismatch_digest")

    assert select_drifted_baseline((versions[0], versions[1], versions[2], versions[4])) is None


@pytest.mark.parametrize("without_waiting", [False, True], ids=["start", "without_waiting"])
@pytest.mark.parametrize(
    ("request_factory", "expected_reason"),
    [
        (lambda: DeriveRequest(scope="full", parts=("Payments::Payments",)), "parts-with-full"),
        (
            lambda: DeriveRequest(scope="drifted", until="verdicts", include_views=True),
            "partial-with-drifted",
        ),
        (
            lambda: DeriveRequest(scope="drifted", until="views", include_views=False),
            "partial-with-drifted",
        ),
        (lambda: DeriveRequest(scope="drifted", no_resume=True), "no-resume-with-drifted"),
    ],
    ids=["parts-with-full", "until-not-views", "include-views-false", "no-resume"],
)
async def test_start_derive_refuses_invalid_scope_and_request_combinations(
    derived: Derived,
    without_waiting: bool,
    request_factory: object,
    expected_reason: str,
) -> None:
    req = request_factory()  # type: ignore[operator]
    assert isinstance(req, DeriveRequest)
    starter = start_derive_without_waiting if without_waiting else start_derive

    with pytest.raises(DeriveRequestInvalid) as raised:
        await starter(derived.ports, derived.repository.id, req)

    assert raised.value.reason == expected_reason
    assert await derived.runs() == []


@pytest.mark.parametrize("without_waiting", [False, True], ids=["start", "without_waiting"])
@pytest.mark.parametrize(
    "checkpoint",
    [
        None,
        _checkpoint(completed=("system", "structure"), revision=25),
        _checkpoint(completed=_FULL_SEMANTIC, revision=24),
    ],
    ids=["no-published-version", "partial-checkpoint", "pre-wf25-checkpoint"],
)
async def test_start_derive_drifted_refuses_missing_or_ineligible_baseline(
    derived: Derived,
    without_waiting: bool,
    checkpoint: CheckpointMetadata | None,
) -> None:
    if checkpoint is not None:
        await _publish_baseline(derived, checkpoint=checkpoint)
    starter = start_derive_without_waiting if without_waiting else start_derive

    with pytest.raises(DeriveBaselineUnavailable) as raised:
        await starter(derived.ports, derived.repository.id, DeriveRequest(scope="drifted"))

    assert raised.value.repository_id == derived.repository.id
    assert await derived.runs() == []


@pytest.mark.parametrize("without_waiting", [False, True], ids=["start", "without_waiting"])
async def test_start_derive_drifted_refuses_unknown_parts_before_queuing(
    derived: Derived,
    without_waiting: bool,
) -> None:
    await _publish_baseline(derived, checkpoint=_checkpoint())
    starter = start_derive_without_waiting if without_waiting else start_derive

    with pytest.raises(DeriveRequestInvalid) as raised:
        await starter(
            derived.ports,
            derived.repository.id,
            DeriveRequest(scope="drifted", parts=("Payments::Payments", "DoesNot::Exist")),
        )

    assert raised.value.reason == "unknown-parts"
    assert "DoesNot::Exist" in raised.value.detail
    assert await derived.runs() == []


@pytest.mark.parametrize("without_waiting", [False, True], ids=["start", "without_waiting"])
async def test_start_derive_drifted_raises_no_drift_when_impacted_is_empty(
    derived: Derived,
    without_waiting: bool,
) -> None:
    baseline = await _publish_baseline(derived, checkpoint=_checkpoint())
    drift_check = derived.ports.drift_check
    assert isinstance(drift_check, FakeDriftCheck)
    drift_check.drifted_parts = ()
    drift_check.requires_full = False
    starter = start_derive_without_waiting if without_waiting else start_derive

    with pytest.raises(DeriveNoDrift) as raised:
        await starter(derived.ports, derived.repository.id, DeriveRequest(scope="drifted"))

    assert raised.value.repository_id == derived.repository.id
    assert drift_check.calls == [(derived.repository.id, baseline)]
    assert await derived.runs() == []
    assert derived.ports.derive_waiting == {}


async def test_start_derive_drifted_queues_on_drift_explicit_parts_or_requires_full(
    derived: Derived,
) -> None:
    await _publish_baseline(derived, checkpoint=_checkpoint())
    drift_check = derived.ports.drift_check
    assert isinstance(drift_check, FakeDriftCheck)

    # Case 1: explicit parts even with zero detected drift
    drift_check.drifted_parts = ()
    drift_check.requires_full = False
    req1 = DeriveRequest(scope="drifted", parts=("Payments::Payments",))
    run1 = await start_derive(derived.ports, derived.repository.id, req1)
    await derived.derivations.until_entered(run1.id)
    assert run1.request == req1
    assert derived.derivations.arguments[run1.id] == {
        "repository_id": derived.repository.id,
        "request": {
            "until": "views",
            "include_views": True,
            "no_resume": False,
            "no_cache": False,
            "scope": "drifted",
            "parts": ["Payments::Payments"],
        },
    }
    derived.derivations.release(run1.id)
    await derived.until_status(run1.id, RunStatus.SUCCEEDED)

    # Case 2: detected drift with empty explicit parts
    drift_check.drifted_parts = ("Payments::Payments",)
    req2 = DeriveRequest(scope="drifted")
    run2 = await start_derive_without_waiting(derived.ports, derived.repository.id, req2)
    assert run2.started is True
    assert run2.run.request == req2
    derived.derivations.release(run2.run.id)
    await derived.until_status(run2.run.id, RunStatus.SUCCEEDED)

    # Case 3: requires_full with empty impacted parts
    drift_check.drifted_parts = ()
    drift_check.requires_full = True
    req3 = DeriveRequest(scope="drifted")
    run3 = await start_derive(derived.ports, derived.repository.id, req3)
    assert run3.request == req3


async def test_waiting_drifted_requests_coalesce_union_of_parts_and_drop_when_drift_clears(
    derived: Derived,
) -> None:
    await _publish_baseline(derived, checkpoint=_checkpoint())
    drift_check = derived.ports.drift_check
    assert isinstance(drift_check, FakeDriftCheck)
    drift_check.drifted_parts = ("Payments::Payments",)

    first = await start_derive(derived.ports, derived.repository.id, DeriveRequest(scope="drifted"))
    await derived.derivations.until_entered(first.id)

    await start_derive(
        derived.ports,
        derived.repository.id,
        DeriveRequest(scope="drifted", parts=("Payments::Payments",)),
    )
    await start_derive(
        derived.ports,
        derived.repository.id,
        DeriveRequest(scope="drifted", parts=("Bookshop::Bookshop",)),
    )
    assert derived.ports.derive_waiting == {
        derived.repository.id: DeriveRequest(
            scope="drifted", parts=("Bookshop::Bookshop", "Payments::Payments")
        )
    }

    derived.derivations.release(first.id)
    await derived.until_status(first.id, RunStatus.SUCCEEDED)
    second = await derive_finished(derived.ports, derived.repository.id)
    assert second is not None
    assert second.request == DeriveRequest(
        scope="drifted", parts=("Bookshop::Bookshop", "Payments::Payments")
    )
    derived.derivations.release(second.id)
    await derived.until_status(second.id, RunStatus.SUCCEEDED)

    # Now queue a drifted request with parts=(), then clear drift before derive_finished runs
    third = await start_derive(derived.ports, derived.repository.id, DeriveRequest(scope="drifted"))
    await derived.derivations.until_entered(third.id)
    await start_derive(derived.ports, derived.repository.id, DeriveRequest(scope="drifted"))
    drift_check.drifted_parts = ()
    drift_check.requires_full = False
    derived.derivations.release(third.id)
    await derived.until_status(third.id, RunStatus.SUCCEEDED)

    assert await derive_finished(derived.ports, derived.repository.id) is None
    assert derived.ports.derive_waiting == {}


def test_select_drifted_baseline_returns_none_when_reconcile_is_newest_non_projection() -> None:
    wf25 = ModelVersion(
        id=ModelVersionId("v_wf25"),
        repository_id="repo_1",
        run_id="run_1",
        pass_name="verdicts",
        code_version="cv-1",
        published_at=AT,
        checkpoint=_checkpoint(revision=INCREMENTAL_MIN_WORKFLOW_REVISION),
    )
    reconcile = ModelVersion(
        id=ModelVersionId("v_reconcile"),
        repository_id="repo_1",
        run_id="run_reconcile",
        pass_name="reconcile",
        code_version="cv-2",
        published_at=AT,
        checkpoint=None,
    )
    views_after_reconcile = ModelVersion(
        id=ModelVersionId("v_views_reconcile"),
        repository_id="repo_1",
        run_id="run_reconcile",
        pass_name="views",
        code_version="cv-2",
        published_at=AT,
        checkpoint=None,
    )
    interrupted_structure = ModelVersion(
        id=ModelVersionId("v_interrupted"),
        repository_id="repo_1",
        run_id="run_3",
        pass_name="structure",
        code_version="cv-3",
        published_at=AT,
        checkpoint=None,
    )

    assert select_drifted_baseline((reconcile, wf25)) is None
    assert select_drifted_baseline((views_after_reconcile, reconcile, wf25)) is None
    assert select_drifted_baseline((interrupted_structure, wf25)) == wf25


@pytest.mark.parametrize("without_waiting", [False, True], ids=["start", "without_waiting"])
async def test_start_derive_drifted_refuses_when_reconcile_precedes_wf25_baseline(
    derived: Derived,
    without_waiting: bool,
) -> None:
    await _publish_baseline(
        derived, run_id="run_full", pass_name="verdicts", checkpoint=_checkpoint()
    )
    await _publish_baseline(derived, run_id="run_reconcile", pass_name="reconcile", checkpoint=None)
    starter = start_derive_without_waiting if without_waiting else start_derive

    with pytest.raises(DeriveBaselineUnavailable) as raised:
        await starter(derived.ports, derived.repository.id, DeriveRequest(scope="drifted"))

    assert raised.value.repository_id == derived.repository.id
    assert await derived.runs() == []


@pytest.mark.parametrize("without_waiting", [False, True], ids=["start", "without_waiting"])
async def test_start_derive_drifted_excludes_context_part_defs_from_known_parts(
    derived: Derived,
    without_waiting: bool,
) -> None:
    context_doc = SysmlDocument(
        "Bookshop/Context.sysml",
        "package BookshopContext {\n    part def Customer;\n}\n",
    )
    await derived.ports.models.begin_run(
        derived.repository.id, "run_seed", seed=(*DOCUMENTS, context_doc)
    )
    await derived.ports.models.publish(
        derived.repository.id,
        "run_seed",
        "verdicts",
        code_version="cv-seed",
        checkpoint=_checkpoint(),
    )
    starter = start_derive_without_waiting if without_waiting else start_derive

    with pytest.raises(DeriveRequestInvalid) as raised:
        await starter(
            derived.ports,
            derived.repository.id,
            DeriveRequest(scope="drifted", parts=("BookshopContext::Customer",)),
        )

    assert raised.value.reason == "unknown-parts"
    assert "BookshopContext::Customer" in raised.value.detail
    assert await derived.runs() == []


async def test_derive_finished_drops_ineligible_baseline_and_invalid_request_at_info(
    derived: Derived,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 1. DeriveBaselineUnavailable when waiting request runs after reconcile or missing baseline
    first = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(first.id)
    derived.ports.derive_waiting[derived.repository.id] = DeriveRequest(scope="drifted")
    derived.derivations.release(first.id)
    await derived.until_status(first.id, RunStatus.SUCCEEDED)

    with caplog.at_level(logging.INFO, logger="mage_core.usecases.derive"):
        assert await derive_finished(derived.ports, derived.repository.id) is None

    assert derived.ports.derive_waiting == {}
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert any(
        r.levelno == logging.INFO and "dropped: it cannot start" in r.getMessage()
        for r in caplog.records
    )

    # 2. DeriveRequestInvalid when waiting drifted request names an unknown/context part
    caplog.clear()
    await _publish_baseline(derived, checkpoint=_checkpoint())
    second = await start_derive(derived.ports, derived.repository.id)
    await derived.derivations.until_entered(second.id)
    derived.ports.derive_waiting[derived.repository.id] = DeriveRequest(
        scope="drifted", parts=("Unknown::Part",)
    )
    derived.derivations.release(second.id)
    await derived.until_status(second.id, RunStatus.SUCCEEDED)

    with caplog.at_level(logging.INFO, logger="mage_core.usecases.derive"):
        assert await derive_finished(derived.ports, derived.repository.id) is None

    assert derived.ports.derive_waiting == {}
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert any(
        r.levelno == logging.INFO and "dropped: it cannot start" in r.getMessage()
        for r in caplog.records
    )
