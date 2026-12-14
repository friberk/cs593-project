"""Removing a repository, over `fake_app`'s world: its indexer stops, its runs settle, and MAGE
forgets it and its work folder while keeping the repository's `.mage/` folder and disk files."""

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.events import EventType
from mage_core.repositories import RepositoryId, RepositoryNotFound
from mage_core.testing.app import (
    PLAIN_FOLDER,
    REPOSITORY,
    WAIT_S,
    FakeApp,
    HeldJob,
    fake_app,
    start_run,
)
from mage_core.testing.folders import FakeRepositoryFolders
from mage_core.usecases import remove_repository


@pytest.fixture
async def app() -> AsyncIterator[FakeApp]:
    async with fake_app() as world:
        yield world


async def _events(app: FakeApp, repository_id: RepositoryId) -> list[EventType]:
    return [e.type for e in await app.ports.events.after(0) if e.repository_id == repository_id]


async def test_removing_a_repository_stops_its_index_and_forgets_it(app: FakeApp) -> None:
    repository = await app.index()
    app.folders.seed(repository.id)

    await remove_repository(app.ports, repository.id)

    assert await app.ports.repositories.get(repository.id) is None
    assert await app.indexes.get(repository.id) is not None
    assert await app.graphs.version(repository.id) is None
    assert not app.folders.holds(repository.id)
    assert not app.watcher.watches(Path(REPOSITORY))
    assert (await _events(app, repository.id))[-1] is EventType.REPOSITORY_REMOVED
    assert app.disk.stat(REPOSITORY) is not None  # the folder itself stays


async def test_removal_leaves_another_repository_alone(app: FakeApp) -> None:
    gone = await app.index()
    kept = await app.index(PLAIN_FOLDER)

    await remove_repository(app.ports, gone.id)

    assert await app.indexes.get(kept.id) is not None
    assert await app.graphs.version(kept.id) is not None
    assert app.watcher.watches(Path(PLAIN_FOLDER))


async def test_removal_during_an_index_stops_the_worker_and_keeps_nothing(app: FakeApp) -> None:
    app.worker.hold()
    repository = await app.store()
    await app.indexers.start(repository)
    await app.worker.until_held()

    await remove_repository(app.ports, repository.id)
    app.worker.release()
    await app.settle()

    assert app.worker.cancelled == 1
    assert await app.indexes.get(repository.id) is None
    assert await app.graphs.version(repository.id) is None
    assert EventType.REPOSITORY_INDEX_CHANGED not in await _events(app, repository.id)


async def test_removal_cancels_an_active_run_and_waits_for_it(app: FakeApp) -> None:
    held = HeldJob()
    await app.ports.jobs.define(held.definition)
    repository = await app.index()
    run = await start_run(app.ports, repository.id)
    await held.until_entered()

    removing = asyncio.create_task(remove_repository(app.ports, repository.id))
    async with asyncio.timeout(WAIT_S):
        while (recorded := await app.ports.runs.get(run.id)) is None or recorded.is_active:  # noqa: ASYNC110
            await asyncio.sleep(0)
    assert not removing.done()  # it waits for the job, which still holds its step
    held.release()
    async with asyncio.timeout(WAIT_S):
        await removing

    assert await app.ports.runs.list_all(repository_id=repository.id) == []


async def test_remove_an_unknown_repository_raises_not_found(app: FakeApp) -> None:
    with pytest.raises(RepositoryNotFound):
        await remove_repository(app.ports, "repo_missing")

    assert app.folders.removed == []
    assert await app.ports.events.after(0) == []


class FailingFolders(FakeRepositoryFolders):
    async def remove(self, repository_id: RepositoryId) -> None:
        raise OSError("the disk said no")


async def test_a_folder_that_cannot_be_removed_still_removes_and_announces_the_repository(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async with fake_app() as app:
        repository = await app.index()
        object.__setattr__(app.ports, "folders", FailingFolders())

        with caplog.at_level(logging.ERROR, logger="mage_core.usecases.repositories"):
            await remove_repository(app.ports, repository.id)

        assert await app.ports.repositories.get(repository.id) is None
        assert (await _events(app, repository.id))[-1] is EventType.REPOSITORY_REMOVED
        assert repository.id in caplog.text
