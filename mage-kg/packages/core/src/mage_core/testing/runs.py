"""Test support for the `RunStore` port: an in-memory fake and the contract every store meets.

Each adapter's tests subclass `RunStoreContract` as `Test<Adapter>Contract` and override the
`store` and `seed_repository` fixtures.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest

from mage_core.runs import (
    DECLARED_STEPS,
    DeriveRequest,
    Run,
    RunAlreadyActive,
    RunAlreadyExists,
    RunError,
    RunNotFound,
    RunStatus,
    RunStep,
    RunStore,
    StepStatus,
)

# Microseconds included, so a store that rounds its times fails the read-back comparisons.
_T0 = datetime(2026, 10, 28, 9, 0, 0, 123456, tzinfo=UTC)


def _at(seconds: int) -> datetime:
    return _T0 + timedelta(seconds=seconds)


class FakeRunStore:
    """A `RunStore` that keeps runs in a dict, with the one-active-run-per-repository rule.

    Every call yields to the event loop before it touches the dict, as a real adapter's IO does, so
    a caller's read-modify-write race shows up against the fake too.
    """

    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}

    async def add(self, run: Run) -> None:
        await asyncio.sleep(0)
        if run.is_active:
            for existing in self._runs.values():
                if existing.repository_id == run.repository_id and existing.is_active:
                    raise RunAlreadyActive(run.repository_id, existing.id)
        if run.id in self._runs:
            raise RunAlreadyExists(run.id)
        self._runs[run.id] = run

    async def get(self, run_id: str) -> Run | None:
        await asyncio.sleep(0)
        return self._runs.get(run_id)

    async def list_all(self, *, repository_id: str | None = None, limit: int = 50) -> list[Run]:
        await asyncio.sleep(0)
        runs = [
            run
            for run in self._runs.values()
            if repository_id is None or run.repository_id == repository_id
        ]
        runs.sort(key=lambda run: (run.created_at, run.id), reverse=True)
        return runs[:limit]

    async def active(self) -> list[Run]:
        await asyncio.sleep(0)
        return [run for run in self._runs.values() if run.is_active]

    async def latest_succeeded(self, repository_id: str) -> Run | None:
        runs = await self.list_all(repository_id=repository_id, limit=len(self._runs))
        return next((run for run in runs if run.status is RunStatus.SUCCEEDED), None)

    async def save(self, run: Run) -> None:
        await asyncio.sleep(0)
        if run.id not in self._runs:
            raise RunNotFound(run.id)
        self._runs[run.id] = run

    def remove_repository_runs(self, repository_id: str) -> list[str]:
        """What the database's cascade does when a repository row is deleted: drop its runs (and
        so their steps) at once, returning their ids. Not part of the port."""
        removed = [run.id for run in self._runs.values() if run.repository_id == repository_id]
        for run_id in removed:
            del self._runs[run_id]
        return removed


async def _add_finished(store: RunStore, run_id: str, repository_id: str, second: int) -> Run:
    run = Run.new(run_id, repository_id, "derive", _at(second), trigger="manual")
    await store.add(run)
    finished = run.cancel(_at(second))
    await store.save(finished)
    return finished


async def _add_succeeded(store: RunStore, run_id: str, repository_id: str, second: int) -> Run:
    run = Run.new(run_id, repository_id, "derive", _at(second), trigger="manual")
    await store.add(run)
    succeeded = run.start(_at(second))
    for step in DECLARED_STEPS["derive"]:
        succeeded = succeeded.start_step(step, _at(second)).finish_step(step, _at(second))
    succeeded = succeeded.succeed(_at(second))
    await store.save(succeeded)
    return succeeded


class RunStoreContract:
    """Behaviour every `RunStore` must show.

    A run belongs to a repository, so a store backed by a database needs the parent row first:
    `seed_repository` creates it. An in-memory store makes it a no-op.
    """

    @pytest.fixture
    def store(self) -> RunStore:
        raise NotImplementedError("override with an empty store")

    @pytest.fixture
    def seed_repository(self) -> Callable[[str], Awaitable[None]]:
        raise NotImplementedError("override with a function that creates a repository by id")

    async def test_added_run_reads_back_with_its_steps(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        run = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual")

        await store.add(run)

        assert await store.get("run_1") == run

    async def test_trigger_reads_back(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        run = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual")
        await store.add(run)
        assert await store.get("run_1") == run

        started = run.start(_at(1))
        await store.save(started)

        read = await store.get("run_1")
        assert read == started
        assert read is not None
        assert read.trigger == "manual"

    async def test_an_unknown_run_is_none(self, store: RunStore) -> None:
        assert await store.get("run_missing") is None

    @pytest.mark.parametrize("started", [False, True], ids=["queued", "running"])
    async def test_second_active_run_for_a_repository_raises_already_active_naming_the_first(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]], started: bool
    ) -> None:
        await seed_repository("repo_a")
        first = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual")
        await store.add(first)
        if started:
            await store.save(first.start(_at(1)))

        with pytest.raises(RunAlreadyActive) as raised:
            await store.add(Run.new("run_2", "repo_a", "derive", _at(2), trigger="manual"))

        assert (raised.value.repository_id, raised.value.run_id) == ("repo_a", "run_1")
        assert await store.get("run_2") is None

    async def test_adding_an_active_run_again_raises_already_active_naming_it(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        run = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual")
        await store.add(run)

        with pytest.raises(RunAlreadyActive) as raised:
            await store.add(run)

        assert (raised.value.repository_id, raised.value.run_id) == ("repo_a", "run_1")
        assert await store.list_all() == [run]

    async def test_adding_a_finished_run_id_again_raises_already_exists(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        finished = await _add_finished(store, "run_1", "repo_a", 0)

        with pytest.raises(RunAlreadyExists) as raised:
            await store.add(Run.new("run_1", "repo_a", "derive", _at(1), trigger="manual"))

        assert raised.value.run_id == "run_1"
        assert await store.list_all() == [finished]

    async def test_a_finished_run_frees_the_repository(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        await _add_finished(store, "run_1", "repo_a", 0)
        second = Run.new("run_2", "repo_a", "derive", _at(1), trigger="manual")

        await store.add(second)

        assert await store.get("run_2") == second

    async def test_lists_runs_newest_first_and_filters_by_repository(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        await seed_repository("repo_b")
        # ids sort differently from the order created, so ordering by id would fail
        oldest = await _add_finished(store, "run_c", "repo_a", 0)
        middle = await _add_finished(store, "run_a", "repo_b", 1)
        newest = Run.new("run_b", "repo_a", "derive", _at(2), trigger="manual")
        await store.add(newest)

        assert await store.list_all() == [newest, middle, oldest]
        assert await store.list_all(repository_id="repo_a") == [newest, oldest]

    async def test_list_all_honours_the_limit(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        await _add_finished(store, "run_1", "repo_a", 0)
        second = await _add_finished(store, "run_2", "repo_a", 1)
        third = await _add_finished(store, "run_3", "repo_a", 2)

        assert await store.list_all(limit=2) == [third, second]

    async def test_active_lists_queued_and_running_runs(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        for repository_id in ("repo_a", "repo_b", "repo_c"):
            await seed_repository(repository_id)
        queued = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual")
        await store.add(queued)
        running = Run.new("run_2", "repo_b", "derive", _at(1), trigger="manual")
        await store.add(running)
        running = running.start(_at(2))
        await store.save(running)
        await _add_finished(store, "run_3", "repo_c", 3)

        active = await store.active()

        assert sorted(active, key=lambda run: run.id) == [queued, running]

    async def test_save_persists_transitions(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        run = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual")
        await store.add(run)
        error = RunError("commit-unreadable", "blob 0123abc is missing")

        progressed = (
            run.start(_at(1))
            .start_step("system", _at(2))
            .finish_step("system", _at(3))
            .start_step("structure", _at(3))
            .report("structure", 3, 7)
        )
        await store.save(progressed)
        assert await store.get("run_1") == progressed

        failed = progressed.finish_step("structure", _at(4), error=error).fail(_at(5), error)
        await store.save(failed)
        assert await store.get("run_1") == failed

    async def test_latest_succeeded_is_the_newest_succeeded_run_of_the_repository(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        await seed_repository("repo_b")
        # ids sort differently from the order created, so ordering by id would fail
        await _add_succeeded(store, "run_c", "repo_a", 0)
        newer = await _add_succeeded(store, "run_a", "repo_a", 1)
        await _add_finished(store, "run_d", "repo_a", 2)  # cancelled after it
        await store.add(
            Run.new("run_e", "repo_a", "derive", _at(3), trigger="manual")
        )  # and one still queued
        await _add_succeeded(store, "run_b", "repo_b", 4)  # newer, but another repository's

        assert await store.latest_succeeded("repo_a") == newer

    async def test_latest_succeeded_without_a_succeeded_run_is_none(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        await _add_finished(store, "run_1", "repo_a", 0)

        assert await store.latest_succeeded("repo_a") is None
        assert await store.latest_succeeded("repo_missing") is None

    async def test_saving_an_unknown_run_raises_not_found(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")

        with pytest.raises(RunNotFound) as raised:
            await store.save(Run.new("run_missing", "repo_a", "derive", _at(0), trigger="manual"))

        assert raised.value.run_id == "run_missing"
        assert await store.get("run_missing") is None

    async def test_derive_request_and_planned_steps_round_trip(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        request = DeriveRequest(
            until="structure", include_views=True, no_resume=True, no_cache=True
        )
        run = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual", request=request)

        await store.add(run)

        read = await store.get("run_1")
        assert read == run
        assert read is not None
        assert read.request == request
        assert read.planned_steps == ("system", "structure", "views@structure")
        assert await store.list_all(repository_id="repo_a") == [run]

    async def test_drifted_derive_request_with_parts_round_trips(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        request = DeriveRequest(
            scope="drifted",
            parts=("Bookshop::Billing", "Bookshop::Payments"),
        )
        run = Run.new("run_drifted", "repo_a", "derive", _at(0), trigger="manual", request=request)

        await store.add(run)

        read = await store.get("run_drifted")
        assert read == run
        assert read is not None
        assert read.request == request
        assert read.request.scope == "drifted"
        assert read.request.parts == ("Bookshop::Billing", "Bookshop::Payments")

    async def test_inherited_step_metadata_persists_across_later_saves(
        self, store: RunStore, seed_repository: Callable[[str], Awaitable[None]]
    ) -> None:
        await seed_repository("repo_a")
        request = DeriveRequest(until="structure", include_views=False)
        run = Run.new("run_1", "repo_a", "derive", _at(0), trigger="manual", request=request)
        await store.add(run)

        inherited = run.start(_at(1)).inherit_step("system", _at(2), seed_version="seed_ver_1")
        await store.save(inherited)
        mid = await store.get("run_1")
        assert mid == inherited

        done = (
            inherited.start_step("structure", _at(3))
            .finish_step("structure", _at(4))
            .succeed(_at(5))
        )
        await store.save(done)

        final = await store.get("run_1")
        assert final == done
        assert final is not None
        assert final.step("system") == RunStep(
            "system",
            StepStatus.SUCCEEDED,
            None,
            None,
            _at(2),
            _at(2),
            None,
            inherited=True,
            seed_version="seed_ver_1",
        )
        assert final.step("structure").inherited is False
        assert final.step("structure").seed_version is None
