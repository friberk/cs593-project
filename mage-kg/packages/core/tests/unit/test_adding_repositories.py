"""Adding a repository read in place, over `fake_app`'s world: the folder is checked, stored and
its indexer started. Git plays no part."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mage_core.browse import NotADirectory, PathNotFound
from mage_core.events import EventType
from mage_core.repositories import FolderNotAllowed, RepositoryAlreadyAdded
from mage_core.testing.app import (
    BARE_REPOSITORY,
    DATA_FOLDER,
    DATA_PARENT,
    LINK_TO_REPOSITORY,
    LOG_FOLDER,
    NOTES,
    PLAIN_FOLDER,
    REPOSITORY,
    SUBFOLDER,
    FakeApp,
    fake_app,
)
from mage_core.usecases import add_repository


@pytest.fixture
async def app() -> AsyncIterator[FakeApp]:
    async with fake_app() as world:
        yield world


async def test_adding_a_repository_starts_its_index_and_needs_no_git(app: FakeApp) -> None:
    view = await add_repository(app.ports, REPOSITORY)
    await app.settle()

    assert view.repository.path == REPOSITORY
    assert view.repository.name == "alpha"
    assert [request.folder for request in app.worker.requests] == [REPOSITORY]
    assert app.watcher.watches(Path(REPOSITORY))
    index = await app.indexes.get(view.repository.id)
    assert index is not None
    assert "app/pay.py" in index.kept


async def test_the_view_shows_the_index_starting(app: FakeApp) -> None:
    app.worker.hold()

    view = await add_repository(app.ports, PLAIN_FOLDER)

    assert view.index.index is None
    assert view.last_run is None
    app.worker.release()


@pytest.mark.parametrize("path", [SUBFOLDER, PLAIN_FOLDER, BARE_REPOSITORY])
async def test_any_folder_is_added(app: FakeApp, path: str) -> None:
    view = await add_repository(app.ports, path)

    assert view.repository.path == path


async def test_refuses_the_filesystem_root(app: FakeApp) -> None:
    with pytest.raises(FolderNotAllowed) as raised:
        await add_repository(app.ports, "/")

    assert raised.value.reason == "filesystem-root"


@pytest.mark.parametrize(
    ("path", "reason"), [(DATA_FOLDER, "own-folder"), (LOG_FOLDER, "inside-own-folder")]
)
async def test_refuses_the_data_folder_and_a_folder_inside_it(
    app: FakeApp, path: str, reason: str
) -> None:
    with pytest.raises(FolderNotAllowed) as raised:
        await add_repository(app.ports, path)

    assert raised.value.reason == reason


async def test_adds_a_folder_that_holds_the_data_folder_and_never_watches_it(
    app: FakeApp,
) -> None:
    await add_repository(app.ports, DATA_PARENT)

    assert app.watcher.started == [Path(DATA_PARENT)]
    app.disk.write(f"{DATA_FOLDER}/repositories/x/index/graph.json", b"{}")
    await app.pass_quiet_period()
    assert app.worker.runs == 1


async def test_refuses_a_folder_already_added(app: FakeApp) -> None:
    first = await add_repository(app.ports, REPOSITORY)

    with pytest.raises(RepositoryAlreadyAdded) as raised:
        await add_repository(app.ports, REPOSITORY)

    assert raised.value.repository_id == first.repository.id


async def test_compares_canonical_paths(app: FakeApp) -> None:
    await add_repository(app.ports, REPOSITORY)

    with pytest.raises(RepositoryAlreadyAdded):
        await add_repository(app.ports, LINK_TO_REPOSITORY)


async def test_refuses_what_the_browser_refuses(app: FakeApp) -> None:
    with pytest.raises(NotADirectory):
        await add_repository(app.ports, NOTES)
    with pytest.raises(PathNotFound):
        await add_repository(app.ports, "/work/nowhere")


async def test_records_repository_added_before_the_index(app: FakeApp) -> None:
    view = await add_repository(app.ports, REPOSITORY)
    await app.settle()

    events = [e.type for e in await app.ports.events.after(0)]
    assert events[:2] == [EventType.REPOSITORY_ADDED, EventType.REPOSITORY_INDEX_PROGRESS]
    assert events[-1] is EventType.REPOSITORY_INDEX_CHANGED
    assert {e.repository_id for e in await app.ports.events.after(0)} == {view.repository.id}
