"""Start-up and Rescan, over `fake_app`'s world: an engine restarted on the same stores serves the
last index at once and asks for a fresh one; a record without its graph is no index."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.index.worker import GRAPH_FILE
from mage_core.repositories import Repository, RepositoryNotFound, RepositoryNotIndexed
from mage_core.testing.app import PLAIN_FOLDER, FakeApp, fake_app, index_dir
from mage_core.usecases.codemap import code_map
from mage_core.usecases.repositories import index_repository, start_repositories


def graph_file(repository: Repository) -> Path:
    return index_dir(repository) / GRAPH_FILE


@pytest.fixture
async def app() -> AsyncIterator[FakeApp]:
    async with fake_app() as world:
        yield world


async def test_a_restarted_engine_serves_the_last_index_before_its_fresh_one(app: FakeApp) -> None:
    repository = await app.index()
    index = await app.indexes.get(repository.id)
    assert index is not None

    async with fake_app(after=app) as restarted:
        restarted.worker.hold()
        await start_repositories(restarted.ports, graph_file)
        await restarted.worker.until_held()

        found = await code_map(restarted.ports, repository.id, index.version_label)
        assert found.version_label == index.version_label
        restarted.worker.release()
        await restarted.settle()
        assert restarted.worker.runs == 1


async def test_every_stored_repository_is_started(app: FakeApp) -> None:
    first = await app.store()
    second = await app.store(PLAIN_FOLDER)

    await start_repositories(app.ports, graph_file)
    await app.settle()

    assert [request.repository_id for request in app.worker.requests] == [first.id, second.id]


async def test_a_record_without_its_graph_is_no_index_and_is_indexed_again(app: FakeApp) -> None:
    repository = await app.index()
    index = await app.indexes.get(repository.id)
    assert index is not None
    del app.stores.graph_files[graph_file(repository)]

    async with fake_app(after=app) as restarted:
        restarted.worker.hold()
        await start_repositories(restarted.ports, graph_file)
        await restarted.worker.until_held()

        assert await restarted.indexes.get(repository.id) is None
        with pytest.raises(RepositoryNotIndexed):
            await code_map(restarted.ports, repository.id, index.version_label)
        restarted.worker.release()
        await restarted.settle()
        assert await restarted.indexes.get(repository.id) is not None


async def test_rescan_asks_for_a_fresh_index(app: FakeApp) -> None:
    repository = await app.index()

    await index_repository(app.ports, repository.id)
    await app.settle()

    assert app.worker.runs == 2


async def test_rescan_of_an_unknown_repository_is_not_found(app: FakeApp) -> None:
    with pytest.raises(RepositoryNotFound):
        await index_repository(app.ports, "repo_missing")


async def test_a_record_whose_graph_sha256_mismatches_is_removed_and_indexed_again(
    app: FakeApp,
) -> None:
    from dataclasses import replace

    repository = await app.index()
    index = await app.indexes.get(repository.id)
    assert index is not None
    await app.indexes.put(replace(index, graph_sha256="f" * 64))

    async with fake_app(after=app) as restarted:
        restarted.worker.hold()
        await start_repositories(restarted.ports, graph_file)
        await restarted.worker.until_held()

        assert await restarted.indexes.get(repository.id) is None
        with pytest.raises(RepositoryNotIndexed):
            await code_map(restarted.ports, repository.id, index.version_label)
        restarted.worker.release()
        await restarted.settle()
        assert await restarted.indexes.get(repository.id) is not None
