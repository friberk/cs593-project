"""Repositories read in place: adding, viewing, indexing and removing them. No IO beyond the ports.

MAGE writes only inside `<repo>/.mage/` (index data, published models, and model history) and never
modifies any other file of the repository, so removing deletes only MAGE's derived work folder and
leaves the repository and `<repo>/.mage/` untouched. Each repository's indexer (`AppPorts.indexers`)
keeps its graphify index current.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath

from mage_core.index.indexers import IndexState
from mage_core.repositories import Repository, RepositoryId, RepositoryNotFound, check_addable
from mage_core.runs import Run
from mage_core.usecases.ports import AppPorts
from mage_core.usecases.runs import cancel_and_settle
from mage_core.watching import Updates

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RepositoryView:
    """A repository with its index (whether an attempt runs, its last good index and its latest
    failure), whether its changes are seen as they happen, and its newest run, if any."""

    repository: Repository
    index: IndexState
    updates: Updates
    last_run: Run | None


async def list_repositories(ports: AppPorts) -> list[RepositoryView]:
    """Every repository, in the order added, each with its state; one removed meanwhile is left
    out. Reads only: it never starts an index."""
    views: list[RepositoryView] = []
    for repository in await ports.repositories.list_all():
        views.append(await _view(ports, repository))
    return views


async def get_repository(ports: AppPorts, repository_id: RepositoryId) -> RepositoryView:
    """Raises `RepositoryNotFound`. Reads only."""
    return await _view(ports, await _repository(ports, repository_id))


async def add_repository(ports: AppPorts, path: str) -> RepositoryView:
    """Adds the folder at `path`, read in place: any folder, with or without git. Starts its
    indexer (the watcher first, then its first index).

    `path` is canonicalised first, and every later check compares canonical paths. Raises what
    `DirectoryBrowser.resolve` raises, `FolderNotAllowed` (the filesystem root, MAGE's own folders
    and anything inside them) or `RepositoryAlreadyAdded`.
    """
    canonical = await ports.browser.resolve(path)
    check_addable(canonical, [str(folder) for folder in ports.indexers.own_folders])
    repository = Repository(
        id=ports.ids.new("repo"),
        name=PurePath(canonical).name,
        path=canonical,
        added_at=ports.clock.now(),
    )
    await ports.repositories.add(repository)  # raises `RepositoryAlreadyAdded`
    await ports.recorder.repository_added(repository.id)
    await ports.indexers.start(repository)
    return await _view(ports, repository)


async def index_repository(ports: AppPorts, repository_id: RepositoryId) -> None:
    """Asks for a fresh index of the repository (Rescan); it runs once the one running, if any,
    has ended. Raises `RepositoryNotFound`."""
    await _repository(ports, repository_id)
    ports.indexers.want(repository_id)


async def remove_repository(ports: AppPorts, repository_id: RepositoryId) -> None:
    """Forgets the repository, in this order: stops its indexer (its worker is stopped and
    awaited, its watch ends and its graph is dropped); cancels its active runs and waits for them
    to settle (`cancel_and_settle`); deletes its rows, which cascade to its runs, their events and
    its code map view; drops its in-memory graph; removes its derived work folder
    (`RepositoryFolders`); records `repository.removed`. The repository's own folder and `.mage/`
    are never touched.

    What MAGE keeps in the work folder is derived data: a removal that fails is logged with its
    traceback and the repository is forgotten all the same, so the removal is always announced.

    Raises `RepositoryNotFound` before anything is changed.
    """
    await _repository(ports, repository_id)
    ports.derive_waiting.pop(repository_id, None)  # the cancel below must not start it
    await ports.indexers.stop(repository_id)
    await cancel_and_settle(ports, repository_id)
    await ports.repositories.remove(repository_id)
    await ports.graphs.drop(repository_id)
    try:
        await ports.folders.remove(repository_id)
    except Exception:
        logger.exception("could not remove the work folder of removed repository %s", repository_id)
    await ports.recorder.repository_removed(repository_id)


async def start_repositories(ports: AppPorts, graph_file: Callable[[Repository], Path]) -> None:
    """Start-up: for every stored repository, loads the graph its index record names (from
    `graph_file(repository)`), then starts its indexer, which asks for a fresh index.

    A record whose graph cannot be loaded (it is missing, or unreadable) is no index: the record
    is removed, logged at WARNING, and the fresh index makes a new one. Nothing but the graph file
    itself is ever read, so a temporary file an attempt cut short left beside it is not.
    """
    for repository in await ports.repositories.list_all():
        index = await ports.indexes.get(repository.id)
        if index is not None:
            try:
                await ports.graphs.load(
                    repository.id,
                    index.version_label,
                    graph_file(repository),
                    expected_sha256=index.graph_sha256,
                )
            except Exception:
                logger.warning(
                    "the graph of repository %s (version %s) could not be loaded; it is "
                    "indexed again",
                    repository.id,
                    index.version_label,
                    exc_info=True,
                )
                await ports.indexes.remove(repository.id)
        await ports.indexers.start(repository)


async def _repository(ports: AppPorts, repository_id: RepositoryId) -> Repository:
    repository = await ports.repositories.get(repository_id)
    if repository is None:
        raise RepositoryNotFound(repository_id)
    return repository


async def _view(ports: AppPorts, repository: Repository) -> RepositoryView:
    state = await ports.indexers.state(repository.id)
    runs = await ports.runs.list_all(repository_id=repository.id, limit=1)
    return RepositoryView(repository, state, state.updates, runs[0] if runs else None)
