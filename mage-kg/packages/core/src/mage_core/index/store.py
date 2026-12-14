"""The `IndexStore` port: keeps each repository's current index record."""

from typing import Protocol

from mage_core.index.model import Index
from mage_core.repositories import RepositoryId


class IndexStore(Protocol):
    async def get(self, repository_id: RepositoryId) -> Index | None: ...

    async def put(self, index: Index) -> None: ...

    async def remove(self, repository_id: RepositoryId) -> None: ...
