"""Saving and reading a repository's code map view, over `fake_app`'s world."""

import json
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from mage_core.json import JsonValue
from mage_core.repositories import RepositoryNotFound
from mage_core.testing.app import START, FakeApp, fake_app
from mage_core.usecases import code_map_view, save_code_map_view
from mage_core.viewstate import CODE_MAP_VIEW_MAX_BYTES, CodeMapViewTooLarge


@pytest.fixture
async def world() -> AsyncIterator[FakeApp]:
    async with fake_app() as world:
        yield world


def _padded_to(size: int) -> dict[str, JsonValue]:
    """A document whose compact UTF-8 encoding is exactly `size` bytes, its padding made of
    two-byte characters, so bytes and characters differ."""
    padding = size - len(b'{"version":1,"pad":""}')
    return {"version": 1, "pad": "é" * (padding // 2) + "x" * (padding % 2)}


async def test_saving_stamps_the_view_with_the_clock(world: FakeApp) -> None:
    repository = await world.store()
    world.clock.advance(90)

    await save_code_map_view(world.ports, repository.id, {"version": 1})

    view = await code_map_view(world.ports, repository.id)
    assert view is not None
    assert view.repository_id == repository.id
    assert view.updated_at == START + timedelta(seconds=90)


async def test_the_document_is_stored_as_compact_utf8_json_in_key_order(world: FakeApp) -> None:
    repository = await world.store()
    document: dict[str, JsonValue] = {
        "version": 1,
        "positions": {"py:mod:café": [12, 32.5]},
        "expanded": ["dir:src"],
        "viewport": {"zoom": 0.85, "x": -40},
    }

    await save_code_map_view(world.ports, repository.id, document)

    view = await code_map_view(world.ports, repository.id)
    assert view is not None
    assert view.document == (
        '{"version":1,"positions":{"py:mod:café":[12,32.5]},"expanded":["dir:src"],'
        '"viewport":{"zoom":0.85,"x":-40}}'
    )
    assert json.loads(view.document) == document


async def test_a_document_of_exactly_the_limit_is_saved(world: FakeApp) -> None:
    repository = await world.store()
    document = _padded_to(CODE_MAP_VIEW_MAX_BYTES)

    await save_code_map_view(world.ports, repository.id, document)

    view = await code_map_view(world.ports, repository.id)
    assert view is not None
    assert len(view.document.encode()) == CODE_MAP_VIEW_MAX_BYTES


async def test_a_document_one_byte_over_the_limit_is_too_large_and_nothing_is_written(
    world: FakeApp,
) -> None:
    repository = await world.store()
    document = _padded_to(CODE_MAP_VIEW_MAX_BYTES + 1)

    with pytest.raises(CodeMapViewTooLarge) as raised:
        await save_code_map_view(world.ports, repository.id, document)

    assert raised.value.repository_id == repository.id
    assert raised.value.size == CODE_MAP_VIEW_MAX_BYTES + 1
    assert await code_map_view(world.ports, repository.id) is None


async def test_reading_the_view_of_an_unknown_repository_is_repository_not_found(
    world: FakeApp,
) -> None:
    with pytest.raises(RepositoryNotFound) as raised:
        await code_map_view(world.ports, "repo_unknown")

    assert raised.value.repository_id == "repo_unknown"


async def test_saving_the_view_of_an_unknown_repository_is_repository_not_found(
    world: FakeApp,
) -> None:
    with pytest.raises(RepositoryNotFound):
        await save_code_map_view(world.ports, "repo_unknown", {"version": 1})
