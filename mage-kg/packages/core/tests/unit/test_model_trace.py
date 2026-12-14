"""The trace of a repository's published model: the text of `Specifications.trace.json` of the
published version, read through the model store's spec files."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace

import pytest
from mage_core.repositories import Repository, RepositoryNotFound
from mage_core.sysml import SysmlDocument
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.sysml import DOCUMENTS
from mage_core.usecases import AppPorts
from mage_core.usecases.trace import published_trace_text
from mage_core.usecases.views import ModelNotPublished

TRACE = SysmlDocument("Bookshop/Specifications.trace.json", '{"nodes": [], "edges": []}')


@dataclass
class World:
    app: FakeApp
    repository: Repository

    @property
    def ports(self) -> AppPorts:
        return self.app.ports

    async def publish(self, files: Sequence[SysmlDocument], run_id: str = "run_a") -> None:
        models, repository_id = self.app.ports.models, self.repository.id
        index = await self.app.ports.indexes.get(repository_id)
        assert index is not None
        await models.begin_run(repository_id, run_id, seed=files)
        await models.publish(
            repository_id,
            run_id,
            "verdicts",
            code_version=index.version_label,
        )


@pytest.fixture
async def world() -> AsyncIterator[World]:
    async with fake_app() as app:
        yield World(app, await app.index())


async def test_a_repository_that_is_not_there_has_no_trace(world: World) -> None:
    with pytest.raises(RepositoryNotFound):
        await published_trace_text(world.ports, "repo_nope")


async def test_a_trace_before_any_derivation_is_not_published(world: World) -> None:
    with pytest.raises(ModelNotPublished) as caught:
        await published_trace_text(world.ports, world.repository.id)

    assert caught.value.repository_id == world.repository.id


async def test_the_trace_is_the_text_of_the_published_trace_file(world: World) -> None:
    await world.publish((*DOCUMENTS, TRACE))

    assert await published_trace_text(world.ports, world.repository.id) == TRACE.text


async def test_a_published_model_without_a_trace_file_has_no_trace(world: World) -> None:
    await world.publish(DOCUMENTS)

    assert await published_trace_text(world.ports, world.repository.id) is None


async def test_a_trace_file_of_a_part_is_not_the_systems(world: World) -> None:
    part = SysmlDocument("Billing/Billing.base.trace.json", '{"nodes": [], "edges": []}')
    await world.publish((*DOCUMENTS, part))

    assert await published_trace_text(world.ports, world.repository.id) is None


async def test_the_trace_is_that_of_the_latest_published_version(world: World) -> None:
    newer = SysmlDocument("Bookshop/Specifications.trace.json", '{"nodes": [], "edges": [1]}')
    await world.publish((*DOCUMENTS, TRACE), "run_a")
    await world.publish((*DOCUMENTS, newer), "run_b")

    assert await published_trace_text(world.ports, world.repository.id) == newer.text


class _CountingModels:
    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.current_calls = 0

    async def current(self, repository_id: str) -> object:
        self.current_calls += 1
        return await self._inner.current(repository_id)  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


async def test_published_trace_text_reads_current_published_model_only_once(world: World) -> None:
    await world.publish((*DOCUMENTS, TRACE))
    counting = _CountingModels(world.ports.models)
    ports = replace(world.ports, models=counting)  # type: ignore[arg-type]

    text = await published_trace_text(ports, world.repository.id)

    assert text == TRACE.text
    assert counting.current_calls == 1


async def test_published_trace_text_with_pinned_published_makes_no_current_call(
    world: World,
) -> None:
    await world.publish((*DOCUMENTS, TRACE))
    published = await world.ports.models.current(world.repository.id)
    assert published is not None
    counting = _CountingModels(world.ports.models)
    ports = replace(world.ports, models=counting)  # type: ignore[arg-type]

    text = await published_trace_text(ports, world.repository.id, published=published)

    assert text == TRACE.text
    assert counting.current_calls == 0
