"""A repository's saved code map view: the `CodeMapViewStore` port. No IO.

The view is an opaque, versioned JSON document that the web client owns (ADR 0025). The engine
checks only its envelope and its size, and keeps one per repository.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from mage_core.errors import DomainError
from mage_core.json import JsonValue
from mage_core.repositories import RepositoryId

CODE_MAP_VIEW_MAX_BYTES: Final = 1_048_576
"""The most a view may be: 1 MiB, measured on its compact UTF-8 encoding."""


def encode_code_map_view(document: Mapping[str, JsonValue]) -> str:
    """The text a view is stored as: compact JSON (`,` and `:` separators, no ASCII escaping), keys
    in the order of `document`. Raises `ValueError` or `RecursionError` for a document that cannot
    be written, or whose text cannot be encoded as UTF-8."""
    text = json.dumps(document, separators=(",", ":"), ensure_ascii=False)
    text.encode()
    return text


@dataclass(frozen=True)
class CodeMapView:
    """A repository's saved view. `document` is compact JSON text, exactly as it is served."""

    repository_id: RepositoryId
    document: str
    updated_at: datetime


@dataclass(eq=False)
class CodeMapViewTooLarge(DomainError):
    """The view's compact encoding is `size` bytes, over `CODE_MAP_VIEW_MAX_BYTES`."""

    repository_id: RepositoryId
    size: int


class CodeMapViewStore(Protocol):
    async def get(self, repository_id: RepositoryId) -> CodeMapView | None: ...

    async def put(self, view: CodeMapView) -> None:
        """Upserts the repository's one view. Raises `RepositoryNotFound` when it is gone."""
        ...
