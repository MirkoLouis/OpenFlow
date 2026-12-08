"""In-process LRU cache keyed by (org_id, key), with an optional TTL.

Every entry belongs to one org, so a lookup under another org never sees it. Methods are
synchronous and never await, so check-then-update sequences cannot interleave.
"""

import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from typing import Any
from uuid import UUID

# Every cache created in this process, so tests can reset them all.
_ALL_CACHES: weakref.WeakSet[OrgCache[Any]] = weakref.WeakSet()


class OrgCache[V]:
    """A bounded least-recently-used cache whose entries are scoped by org."""

    def __init__(
        self,
        name: str,
        maxsize: int,
        ttl: float | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self._maxsize = maxsize
        self._ttl = ttl
        self._clock = clock
        # (org_id, key) -> (stored_at, value); the oldest-used entry is first.
        self._entries: OrderedDict[tuple[UUID, Hashable], tuple[float, V]] = OrderedDict()
        _ALL_CACHES.add(self)

    def get(self, org_id: UUID, key: Hashable) -> V | None:
        """Return the live entry for this org and key, refreshing its recency."""
        entry_key = (org_id, key)
        entry = self._entries.get(entry_key)
        if entry is None:
            return None
        stored_at, value = entry
        # An expired entry is dropped and reported as a miss.
        if self._ttl is not None and self._clock() - stored_at >= self._ttl:
            del self._entries[entry_key]
            return None
        self._entries.move_to_end(entry_key)
        return value

    def set(self, org_id: UUID, key: Hashable, value: V) -> None:
        """Store a value and evict the least recently used entries beyond maxsize."""
        entry_key = (org_id, key)
        self._entries[entry_key] = (self._clock(), value)
        self._entries.move_to_end(entry_key)
        # Evict from the old end until the cache fits.
        while len(self._entries) > self._maxsize:
            self._entries.popitem(last=False)

    async def get_or_load(
        self, org_id: UUID, key: Hashable, loader: Callable[[], Awaitable[V]]
    ) -> V:
        """Return the cached value, or await the loader and cache its result."""
        cached = self.get(org_id, key)
        if cached is not None:
            return cached
        value = await loader()
        self.set(org_id, key, value)
        return value

    def invalidate(self, org_id: UUID, key: Hashable | None = None) -> None:
        """Drop one key of an org, or every entry of the org when key is None."""
        if key is not None:
            self._entries.pop((org_id, key), None)
            return
        # Collect first: the dict cannot change size while iterating.
        for entry_key in [entry_key for entry_key in self._entries if entry_key[0] == org_id]:
            del self._entries[entry_key]

    def clear(self) -> None:
        """Drop every entry of every org."""
        self._entries.clear()


def clear_all_caches() -> None:
    """Empty every OrgCache created in this process (used by tests)."""
    # Copy: the set may change if a cache is collected meanwhile.
    for cache in list(_ALL_CACHES):
        cache.clear()
