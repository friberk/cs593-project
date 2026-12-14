"""Unit tests for bounded generic `LruCache`."""

from __future__ import annotations

import pytest
from mage_core.cache import LruCache


def test_lru_cache_rejects_non_positive_maxsize() -> None:
    for bad in (0, -1, -10, False):
        with pytest.raises(ValueError, match="maxsize"):
            LruCache[str, int](bad)


def test_lru_cache_stores_retrieves_contains_and_getitem() -> None:
    cache: LruCache[str, int] = LruCache(maxsize=3)
    assert len(cache) == 0
    assert cache.get("missing") is None
    assert "missing" not in cache
    with pytest.raises(KeyError):
        _ = cache["missing"]

    cache.put("a", 1)
    cache.put("b", 2)
    assert len(cache) == 2
    assert "a" in cache
    assert cache.get("a") == 1
    assert cache["b"] == 2


def test_lru_cache_evicts_least_recently_used_and_promotes_on_access() -> None:
    cache: LruCache[str, int] = LruCache(maxsize=2)
    cache.put("a", 1)
    cache.put("b", 2)

    # Accessing "a" via get promotes it ahead of "b".
    assert cache.get("a") == 1
    cache.put("c", 3)

    assert "b" not in cache
    assert "a" in cache
    assert "c" in cache
    assert len(cache) == 2

    # Accessing "a" via __getitem__ promotes it ahead of "c".
    assert cache["a"] == 1
    # __contains__ must not alter recency order ("c" stays oldest).
    assert "c" in cache
    cache.put("d", 4)

    assert "c" not in cache
    assert cache.get("a") == 1
    assert cache.get("d") == 4


def test_lru_cache_put_existing_key_updates_value_and_recency() -> None:
    cache: LruCache[str, int] = LruCache(maxsize=2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 10)
    assert len(cache) == 2

    cache.put("c", 3)
    assert cache.get("a") == 10
    assert cache.get("b") is None
    assert cache.get("c") == 3


def test_lru_cache_pop_and_clear_and_maxsize_one() -> None:
    cache: LruCache[str, int] = LruCache(maxsize=1)
    cache.put("a", 1)
    cache.put("b", 2)
    assert len(cache) == 1
    assert "a" not in cache
    assert cache.pop("missing") is None
    assert cache.pop("b") == 2
    assert len(cache) == 0

    cache.put("x", 9)
    cache.clear()
    assert len(cache) == 0
    assert "x" not in cache


def test_lru_cache_tracks_none_values_accurately() -> None:
    cache: LruCache[str, int | None] = LruCache(maxsize=2)
    cache.put("empty", None)
    assert len(cache) == 1
    assert "empty" in cache
    assert cache["empty"] is None
    assert cache.get("empty") is None
    assert cache.pop("empty") is None
    assert len(cache) == 0
