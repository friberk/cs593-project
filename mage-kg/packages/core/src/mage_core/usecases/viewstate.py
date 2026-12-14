"""Reading and saving a repository's code map view. No IO beyond the ports."""

from collections.abc import Mapping

from mage_core.json import JsonValue
from mage_core.repositories import RepositoryNotFound
from mage_core.usecases.ports import AppPorts
from mage_core.viewstate import (
    CODE_MAP_VIEW_MAX_BYTES,
    CodeMapView,
    CodeMapViewTooLarge,
    encode_code_map_view,
)


async def code_map_view(ports: AppPorts, repository_id: str) -> CodeMapView | None:
    """The repository's saved view, or `None` when none is saved. Raises `RepositoryNotFound`."""
    if await ports.repositories.get(repository_id) is None:
        raise RepositoryNotFound(repository_id)
    return await ports.code_map_views.get(repository_id)


async def save_code_map_view(
    ports: AppPorts, repository_id: str, document: Mapping[str, JsonValue]
) -> None:
    """Replaces the repository's view with `document`, stored as compact UTF-8 JSON in key order
    and stamped with the clock. Raises `CodeMapViewTooLarge` when that encoding is over
    `CODE_MAP_VIEW_MAX_BYTES` and `RepositoryNotFound` when the repository is gone."""
    text = encode_code_map_view(document)
    size = len(text.encode())
    if size > CODE_MAP_VIEW_MAX_BYTES:
        raise CodeMapViewTooLarge(repository_id, size)
    await ports.code_map_views.put(CodeMapView(repository_id, text, ports.clock.now()))
