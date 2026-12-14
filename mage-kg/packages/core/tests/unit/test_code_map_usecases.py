"""The code map's views, by repository and version label, over `fake_app`'s world: the map, a
node, a search and an excerpt. They read only: viewing never starts an index."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from mage_core.index.model import VersionLabel
from mage_core.repositories import Repository, RepositoryNotFound, RepositoryNotIndexed
from mage_core.testing.app import FILES, FakeApp, fake_app
from mage_core.usecases.codemap import (
    IndexSuperseded,
    NodeNotFound,
    code_map,
    excerpt,
    node_details,
    search_nodes,
)
from mage_core.usecases.ports import AppPorts

OLD = VersionLabel("0" * 16)


@dataclass(frozen=True)
class World:
    app: FakeApp
    repository: Repository
    current_label: VersionLabel

    @property
    def ports(self) -> AppPorts:
        return self.app.ports


@pytest.fixture
async def app() -> AsyncIterator[World]:
    """The world's repository, indexed once."""
    async with fake_app() as world:
        repository = await world.index()
        index = await world.indexes.get(repository.id)
        assert index is not None
        yield World(world, repository, index.version_label)


async def test_the_code_map_of_the_current_version_is_returned(app: World) -> None:
    found = await code_map(app.ports, app.repository.id, app.current_label)

    assert found.version_label == app.current_label
    assert {node.file for node in found.nodes if node.kind == "file"} == {
        "app/main.py",
        "app/pay.py",
        "web/view.ts",
    }


async def test_an_older_version_is_superseded_and_names_the_current_one(app: World) -> None:
    with pytest.raises(IndexSuperseded) as error:
        await code_map(app.ports, app.repository.id, OLD)

    assert error.value.current == app.current_label
    assert error.value.asked == OLD


async def test_a_repository_without_an_index_is_not_indexed() -> None:
    async with fake_app() as world:
        repository = await world.store()

        with pytest.raises(RepositoryNotIndexed):
            await code_map(world.ports, repository.id, OLD)


async def test_an_unknown_repository_is_not_found(app: World) -> None:
    with pytest.raises(RepositoryNotFound):
        await code_map(app.ports, "repo_gone", app.current_label)


async def test_viewing_starts_no_index(app: World) -> None:
    runs = app.app.worker.runs

    await code_map(app.ports, app.repository.id, app.current_label)
    await node_details(app.ports, app.repository.id, app.current_label, "app_pay")
    await search_nodes(app.ports, app.repository.id, app.current_label, "charge", 5)
    await excerpt(app.ports, app.repository.id, app.current_label, "app_pay")
    await app.app.settle()

    assert app.app.worker.runs == runs


async def test_a_node_lists_what_it_contains(app: World) -> None:
    details = await node_details(app.ports, app.repository.id, app.current_label, "app_pay")

    assert [node.id for node in details.contains] == ["app_pay_card", "app_pay_charge"]


async def test_an_unknown_node_is_not_found(app: World) -> None:
    with pytest.raises(NodeNotFound) as error:
        await node_details(app.ports, app.repository.id, app.current_label, "nowhere")

    assert error.value.reason == "unknown"


async def test_a_node_of_an_older_version_is_superseded(app: World) -> None:
    with pytest.raises(IndexSuperseded):
        await node_details(app.ports, app.repository.id, OLD, "app_pay")


async def test_a_search_finds_the_nodes_whose_label_holds_the_text(app: World) -> None:
    found = await search_nodes(app.ports, app.repository.id, app.current_label, "charge", 5)

    assert [node.id for node in found] == ["app_pay_charge"]


async def test_a_search_of_an_older_version_is_superseded(app: World) -> None:
    with pytest.raises(IndexSuperseded):
        await search_nodes(app.ports, app.repository.id, OLD, "charge", 5)


async def test_an_excerpt_starts_at_the_nodes_line_and_has_at_most_the_asked_lines(
    app: World,
) -> None:
    found = await excerpt(app.ports, app.repository.id, app.current_label, "app_pay_card", lines=2)

    assert found.file == "app/pay.py"
    assert found.start_line == 5
    assert found.text == "class Card:\n    def valid(self):\n"


async def test_an_excerpt_of_a_file_starts_at_its_first_line(app: World) -> None:
    found = await excerpt(app.ports, app.repository.id, app.current_label, "app_main")

    assert found.start_line == 1
    assert found.text == FILES["app/main.py"].decode()


async def test_an_excerpt_of_a_file_the_walk_did_not_keep_is_refused() -> None:
    async with fake_app() as world:
        world.worker.left_out = frozenset({"app/pay.py"})
        repository = await world.index()
        index = await world.indexes.get(repository.id)
        assert index is not None
        reads = world.disk.reads

        with pytest.raises(NodeNotFound) as error:
            await excerpt(world.ports, repository.id, index.version_label, "app_pay_charge")

        assert error.value.reason == "no-source"
        assert world.disk.reads == reads


async def test_an_excerpt_of_a_file_gone_since_the_index_has_no_source(app: World) -> None:
    app.app.disk.remove(f"{app.repository.path}/app/pay.py")

    with pytest.raises(NodeNotFound) as error:
        await excerpt(app.ports, app.repository.id, app.current_label, "app_pay_charge")

    assert error.value.reason == "no-source"


async def test_an_excerpt_of_an_older_version_is_superseded(app: World) -> None:
    with pytest.raises(IndexSuperseded):
        await excerpt(app.ports, app.repository.id, OLD, "app_pay_charge")


async def test_an_edit_gives_a_new_current_version(app: World) -> None:
    app.app.disk.write(f"{app.repository.path}/app/pay.py", b"def charge():\n    return 3\n")
    await app.app.pass_quiet_period()

    with pytest.raises(IndexSuperseded) as error:
        await code_map(app.ports, app.repository.id, app.current_label)

    assert error.value.current != app.current_label
    found = await code_map(app.ports, app.repository.id, error.value.current)
    assert found.version_label == error.value.current
