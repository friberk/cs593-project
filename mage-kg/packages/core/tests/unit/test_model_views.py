"""The views of a repository's published model: which there are, and one rendered as data with
the realization patterns of the model element each node draws."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace

import pytest
from mage_core.repositories import Repository, RepositoryNotFound
from mage_core.sysml import SysmlDocument, ViewNotRendered
from mage_core.testing.app import FakeApp, fake_app
from mage_core.testing.sysml import DOCUMENTS, step_5
from mage_core.usecases import AppPorts
from mage_core.usecases.views import ModelNotPublished, model_view, model_views

VIEWS = SysmlDocument(
    "Views.sysml",
    "package BookshopViews {\n"
    "    view tree { expose Payments::**; render Views::asTreeDiagram; }\n"
    "    view table { expose Payments::Payments::*; render Views::asElementTable; }\n"
    "}\n",
)


@dataclass
class World:
    app: FakeApp
    repository: Repository

    @property
    def ports(self) -> AppPorts:
        return self.app.ports

    async def publish(self, documents: Sequence[SysmlDocument]) -> None:
        models, repository_id = self.app.ports.models, self.repository.id
        index = await self.app.ports.indexes.get(repository_id)
        assert index is not None
        await models.begin_run(repository_id, "run_a", seed=documents)
        await models.publish(
            repository_id,
            "run_a",
            "views",
            code_version=index.version_label,
        )


@pytest.fixture
async def world() -> AsyncIterator[World]:
    async with fake_app() as app:
        yield World(app, await app.index())


async def test_there_are_no_views_to_list_before_any_derivation(world: World) -> None:
    assert await model_views(world.ports, world.repository.id) is None


async def test_the_views_of_a_repository_that_is_not_there_are_not_listed(world: World) -> None:
    with pytest.raises(RepositoryNotFound):
        await model_views(world.ports, "repo_nope")


async def test_the_views_listed_are_the_published_models_views_by_qualified_name(
    world: World,
) -> None:
    await world.publish(step_5())

    assert await model_views(world.ports, world.repository.id) == ("BookshopViews::requirements",)


async def test_a_model_with_no_view_lists_none(world: World) -> None:
    await world.publish(DOCUMENTS)

    assert await model_views(world.ports, world.repository.id) == ()


async def test_a_view_is_rendered_from_the_published_model(world: World) -> None:
    await world.publish((*DOCUMENTS, VIEWS))

    rendered = await model_view(world.ports, world.repository.id, "BookshopViews::tree")

    assert (rendered.view.name, rendered.view.kind) == ("BookshopViews::tree", "tree")
    assert {node.qualified_name for node in rendered.view.nodes} >= {
        "Payments",
        "Payments::Payments",
    }


async def test_a_drawn_element_carries_the_realization_patterns_of_its_model_element(
    world: World,
) -> None:
    await world.publish((*DOCUMENTS, VIEWS))

    rendered = await model_view(world.ports, world.repository.id, "BookshopViews::tree")

    assert rendered.realizations["Payments::Payments"] == ("services/payments/**",)
    assert rendered.realizations["Payments"] == ()


async def test_a_table_view_has_its_rows_and_no_realizations_to_give(world: World) -> None:
    await world.publish((*DOCUMENTS, VIEWS))

    rendered = await model_view(world.ports, world.repository.id, "BookshopViews::table")

    assert rendered.view.columns
    assert rendered.view.rows
    assert rendered.realizations == {}


async def test_a_view_of_a_model_not_yet_published_is_not_rendered(world: World) -> None:
    with pytest.raises(ModelNotPublished) as caught:
        await model_view(world.ports, world.repository.id, "BookshopViews::tree")

    assert caught.value.repository_id == world.repository.id


async def test_a_view_of_a_repository_that_is_not_there_is_not_rendered(world: World) -> None:
    with pytest.raises(RepositoryNotFound):
        await model_view(world.ports, "repo_nope", "BookshopViews::tree")


async def test_a_name_that_is_no_view_of_the_model_is_not_rendered(world: World) -> None:
    await world.publish((*DOCUMENTS, VIEWS))

    with pytest.raises(ViewNotRendered) as caught:
        await model_view(world.ports, world.repository.id, "BookshopViews::missing")

    assert caught.value.view == "BookshopViews::missing"


class _CountingModels:
    """Wraps a `ModelStore` to count `current()` calls."""

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.current_calls = 0

    async def current(self, repository_id: str) -> object:
        self.current_calls += 1
        return await self._inner.current(repository_id)  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


async def test_model_views_reads_current_published_model_only_once(world: World) -> None:
    await world.publish((*DOCUMENTS, VIEWS))
    counting = _CountingModels(world.ports.models)
    ports = replace(world.ports, models=counting)  # type: ignore[arg-type]

    names = await model_views(ports, world.repository.id)

    assert names == ("BookshopViews::table", "BookshopViews::tree")
    assert counting.current_calls == 1


async def test_model_view_reads_current_published_model_only_once(world: World) -> None:
    await world.publish((*DOCUMENTS, VIEWS))
    counting = _CountingModels(world.ports.models)
    ports = replace(world.ports, models=counting)  # type: ignore[arg-type]

    rendered = await model_view(ports, world.repository.id, "BookshopViews::tree")

    assert rendered.view.name == "BookshopViews::tree"
    assert counting.current_calls == 1


async def test_model_views_and_model_view_with_pinned_published_make_no_current_call(
    world: World,
) -> None:
    await world.publish((*DOCUMENTS, VIEWS))
    published = await world.ports.models.current(world.repository.id)
    assert published is not None
    counting = _CountingModels(world.ports.models)
    ports = replace(world.ports, models=counting)  # type: ignore[arg-type]

    names = await model_views(ports, world.repository.id, published=published)
    rendered = await model_view(
        ports, world.repository.id, "BookshopViews::tree", published=published
    )

    assert names == ("BookshopViews::table", "BookshopViews::tree")
    assert rendered.view.name == "BookshopViews::tree"
    assert counting.current_calls == 0
