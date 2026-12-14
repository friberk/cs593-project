"""Bounded least-recently-used in-memory cache."""

from collections import OrderedDict


class LruCache[K, V]:
    """Bounded LRU cache backed by an `OrderedDict`."""

    def __init__(self, maxsize: int) -> None:
        if isinstance(maxsize, bool) or maxsize < 1:
            raise ValueError("maxsize must be at least 1")
        self._maxsize = maxsize
        self._entries: OrderedDict[K, V] = OrderedDict()

    @property
    def maxsize(self) -> int:
        """Maximum number of entries retained by this cache."""
        return self._maxsize

    def get(self, key: K) -> V | None:
        """Return the value for `key` and mark it recently used, or `None` on a miss."""
        if key not in self._entries:
            return None
        self._entries.move_to_end(key)
        return self._entries[key]

    def put(self, key: K, value: V) -> None:
        """Store `value` under `key` as most recently used, evicting the oldest if full."""
        self._entries[key] = value
        self._entries.move_to_end(key)
        while len(self._entries) > self._maxsize:
            self._entries.popitem(last=False)

    def pop(self, key: K) -> V | None:
        """Remove and return the value for `key`, or `None` if absent."""
        return self._entries.pop(key, None)

    def clear(self) -> None:
        """Remove all entries from the cache."""
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def __getitem__(self, key: K) -> V:
        value = self._entries[key]
        self._entries.move_to_end(key)
        return value
