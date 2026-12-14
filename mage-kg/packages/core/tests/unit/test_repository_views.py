"""Viewing repositories, over `fake_app`'s world: each with its index state and newest run."""

from collections.abc import AsyncIterator

import pytest
from mage_core.index.model import IndexFailure
from mage_core.repositories import RepositoryNotFound
from mage_core.testing.app import PLAIN_FOLDER, FakeApp, HeldJob, fake_app, start_run
from mage_core.usecases import get_repository, list_repositories


@pytest.fixture
async def app() -> AsyncIterator[FakeApp]:
    async with fake_app() as world:
        yield world


async def test_a_repository_shows_its_index_and_updates(app: FakeApp) -> None:
    repository = await app.index()

    view = await get_repository(app.ports, repository.id)

    assert view.repository == repository
    assert view.index.status == "ready"
    assert view.index.index == await app.indexes.get(repository.id)
    assert view.updates == "live"
    assert view.last_run is None


async def test_a_failed_index_shows_its_failure_and_the_last_good_index(app: FakeApp) -> None:
    repository = await app.index()
    good = await app.indexes.get(repository.id)
    app.worker.script(IndexFailure("worker-failed", "the index worker stopped"))
    app.ports.indexers.want(repository.id)
    await app.settle()

    view = await get_repository(app.ports, repository.id)

    assert view.index.status == "failed"
    assert view.index.failure == IndexFailure("worker-failed", "the index worker stopped")
    assert view.index.index == good


async def test_a_repository_shows_its_newest_run(app: FakeApp) -> None:
    held = HeldJob()
    await app.ports.jobs.define(held.definition)
    repository = await app.index()
    run = await start_run(app.ports, repository.id)

    view = await get_repository(app.ports, repository.id)

    assert view.last_run is not None
    assert view.last_run.id == run.id
    held.release()


async def test_viewing_never_starts_an_index(app: FakeApp) -> None:
    repository = await app.index()

    await list_repositories(app.ports)
    await get_repository(app.ports, repository.id)
    await app.settle()

    assert app.worker.runs == 1


async def test_the_list_is_in_the_order_added(app: FakeApp) -> None:
    first = await app.index()
    second = await app.index(PLAIN_FOLDER)

    views = await list_repositories(app.ports)

    assert [view.repository.id for view in views] == [first.id, second.id]


async def test_an_unknown_repository_is_not_found(app: FakeApp) -> None:
    with pytest.raises(RepositoryNotFound):
        await get_repository(app.ports, "repo_missing")
