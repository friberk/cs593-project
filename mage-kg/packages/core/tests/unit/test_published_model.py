"""The published model of a repository, as the API serves it: its version, whether the code has
moved on since, the code it leaves unassigned, and its files."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

import pytest
from mage_core.modelstore import ModelVersion
from mage_core.repositories import Repository, RepositoryNotFound
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import REPOSITORY, FakeApp, fake_app
from mage_core.testing.sysml import BOOKSHOP, DOCUMENTS, with_text
from mage_core.usecases.derive import published_model

UNASSIGNED = BOOKSHOP.replace(
    "    part def Bookshop {\n",
    '    part def Bookshop {\n        @Mage::Unassigned { path = "docs/**"; }\n'
    '        @Mage::Unassigned { path = "scripts/*.py"; }\n',
)


@dataclass
class World:
    app: FakeApp
    repository: Repository

    async def index_label(self) -> str:
        index = await self.app.ports.indexes.get(self.repository.id)
        assert index is not None
        return index.version_label

    async def publish(
        self,
        run_id: str = "run_a",
        documents: Sequence[SysmlDocument] = DOCUMENTS,
        *,
        code_version: str | None = None,
    ) -> ModelVersion:
        """What a derivation does at its end: a draft of the documents, published."""
        models, repository_id = self.app.ports.models, self.repository.id
        await models.begin_run(repository_id, run_id, seed=documents)
        return await models.publish(
            repository_id,
            run_id,
            "structure",
            code_version=code_version or await self.index_label(),
        )

    async def code_changes(self) -> None:
        """A file is added: the watcher hears, and the index becomes a new version."""
        self.app.disk.write(f"{REPOSITORY}/added.py", b"x = 1\n")
        await self.app.pass_quiet_period()


@pytest.fixture
async def world() -> AsyncIterator[World]:
    async with fake_app() as app:
        yield World(app, await app.index())


async def test_there_is_no_published_model_before_any_derivation(world: World) -> None:
    assert await published_model(world.app.ports, world.repository.id) is None


async def test_a_repository_that_is_not_there_has_no_model_to_serve(world: World) -> None:
    with pytest.raises(RepositoryNotFound):
        await published_model(world.app.ports, "repo_nope")


async def test_the_published_model_is_the_latest_version_with_its_files(world: World) -> None:
    await world.publish("run_a")
    later = with_text(DOCUMENTS, "Bookshop.sysml", UNASSIGNED)
    latest = await world.publish("run_b", later)

    view = await published_model(world.app.ports, world.repository.id)

    assert view is not None
    assert view.version == latest
    assert {d.path: d.text for d in view.documents} == {d.path: d.text for d in later}


async def test_the_published_model_is_not_stale_while_the_index_is_the_one_it_came_from(
    world: World,
) -> None:
    await world.publish()

    view = await published_model(world.app.ports, world.repository.id)

    assert view is not None
    assert view.stale is False


async def test_the_published_model_is_stale_once_the_index_has_a_newer_label(world: World) -> None:
    version = await world.publish()
    await world.code_changes()

    view = await published_model(world.app.ports, world.repository.id)

    assert await world.index_label() != version.code_version
    assert view is not None
    assert view.stale is True


async def test_a_model_is_stale_when_the_repository_has_no_index_at_all(world: World) -> None:
    await world.publish()
    await world.app.ports.indexes.remove(world.repository.id)

    view = await published_model(world.app.ports, world.repository.id)

    assert view is not None
    assert view.stale is True


async def test_unassigned_patterns_are_listed(world: World) -> None:
    await world.publish(documents=with_text(DOCUMENTS, "Bookshop.sysml", UNASSIGNED))

    view = await published_model(world.app.ports, world.repository.id)

    assert view is not None
    assert view.unassigned == ("docs/**", "scripts/*.py")


async def test_a_model_that_leaves_nothing_unassigned_lists_nothing(world: World) -> None:
    await world.publish()

    view = await published_model(world.app.ports, world.repository.id)

    assert view is not None
    assert view.unassigned == ()
