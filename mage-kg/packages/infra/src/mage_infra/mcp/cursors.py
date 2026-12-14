"""Snapshot-bound cursor tokens and whole-item structural pagination for MCP query tools."""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from mage_core.cursors import decode_token, encode_token

CURSOR_PREFIX = "c1."

TotalRelation = Literal["eq", "gte", "unknown"]


@dataclass(frozen=True)
class CursorPayload:
    """Snapshot- and parameter-bound pagination state encoded in an opaque cursor token."""

    repository: str
    tool: str
    params_hash: str
    index_version: str | None
    model_commit: str | None
    offset: int


@dataclass(frozen=True)
class PageResult[T]:
    """One whole-item page sliced under row and UTF-8 byte budgets."""

    items: tuple[T, ...]
    truncated: bool
    omitted_count: int
    total_relation: TotalRelation
    next_offset: int | None


def params_hash(params: Mapping[str, object]) -> str:
    """Canonical SHA-256 hex digest of query parameters for cursor binding."""
    encoded = json.dumps(
        dict(params),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def encode_cursor(payload: CursorPayload) -> str:
    """Encode `payload` as a compact `c1.`-prefixed URL-safe base64 JSON cursor token."""
    if payload.offset < 0:
        raise ValueError("cursor offset must be non-negative")
    return encode_token(
        CURSOR_PREFIX,
        {
            "repository": payload.repository,
            "tool": payload.tool,
            "params_hash": payload.params_hash,
            "index_version": payload.index_version,
            "model_commit": payload.model_commit,
            "offset": payload.offset,
        },
    )


def decode_cursor(token: str) -> CursorPayload | None:
    """Decode a `c1.` cursor token, returning `None` for any malformed or invalid token."""
    data = decode_token(CURSOR_PREFIX, token)
    if data is None:
        return None
    repository = data.get("repository")
    tool = data.get("tool")
    bound_params = data.get("params_hash")
    index_version = data.get("index_version")
    model_commit = data.get("model_commit")
    offset = data.get("offset")
    if (
        not isinstance(repository, str)
        or not isinstance(tool, str)
        or not isinstance(bound_params, str)
        or (index_version is not None and not isinstance(index_version, str))
        or (model_commit is not None and not isinstance(model_commit, str))
        or not isinstance(offset, int)
        or isinstance(offset, bool)
        or offset < 0
    ):
        return None
    return CursorPayload(
        repository=repository,
        tool=tool,
        params_hash=bound_params,
        index_version=index_version,
        model_commit=model_commit,
        offset=offset,
    )


def validate_cursor(
    token: str,
    *,
    repository: str,
    tool: str,
    params_hash: str,
    index_version: str | None,
    model_commit: str | None,
) -> tuple[int | None, bool]:
    """Validate `token` against the active snapshot and parameters, failing closed as expired.

    Returns `(offset, expired)` where `expired=True` yields `(None, True)`.
    """
    payload = decode_cursor(token)
    if payload is None:
        return (None, True)
    expected = (repository, tool, params_hash, index_version, model_commit)
    actual = (
        payload.repository,
        payload.tool,
        payload.params_hash,
        payload.index_version,
        payload.model_commit,
    )
    if actual != expected:
        return (None, True)
    return (payload.offset, False)


def paginate_items[T](
    items: Sequence[T],
    *,
    offset: int,
    max_rows: int,
    max_bytes: int,
    serialize: Callable[[T], str],
    capped: bool = False,
) -> PageResult[T]:
    """Slice `items` from `offset` at whole-item boundaries within `max_rows` and `max_bytes`.

    Always admits at least one whole item when items remain at `offset` (including `offset == 0`
    with an oversized item) so pagination makes forward progress without splitting JSON.
    """
    if offset < 0:
        raise ValueError("offset must be non-negative")
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1")
    if max_bytes < 1:
        raise ValueError("max_bytes must be at least 1")

    total = len(items)
    if offset >= total:
        return PageResult(
            items=(),
            truncated=capped,
            omitted_count=0,
            total_relation="gte" if capped else "eq",
            next_offset=None,
        )

    selected: list[T] = []
    used_bytes = 0
    limit = min(total, offset + max_rows)
    for idx in range(offset, limit):
        item = items[idx]
        item_bytes = len(serialize(item).encode("utf-8"))
        if selected and used_bytes + item_bytes > max_bytes:
            break
        selected.append(item)
        used_bytes += item_bytes
        if used_bytes > max_bytes:
            # An oversized single item at the start of the page was admitted whole for progress.
            break

    end_offset = offset + len(selected)
    omitted_count = total - end_offset
    truncated = omitted_count > 0 or capped
    next_offset = end_offset if omitted_count > 0 else None
    total_relation: TotalRelation = "gte" if capped else "eq"
    return PageResult(
        items=tuple(selected),
        truncated=truncated,
        omitted_count=omitted_count,
        total_relation=total_relation,
        next_offset=next_offset,
    )
