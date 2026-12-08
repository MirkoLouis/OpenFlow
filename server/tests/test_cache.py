"""OrgCache: org scoping, LRU eviction, TTL expiry, single-load and invalidation."""

from uuid import uuid4

from openflow.core.cache import OrgCache, clear_all_caches


class FakeClock:
    """A settable clock for TTL tests."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_entries_are_scoped_by_org() -> None:
    """The same key under another org is a miss."""
    cache: OrgCache[int] = OrgCache("t", maxsize=4, ttl=None)
    org_a, org_b = uuid4(), uuid4()
    cache.set(org_a, "k", 1)
    assert cache.get(org_a, "k") == 1
    assert cache.get(org_b, "k") is None


def test_lru_evicts_least_recent() -> None:
    """Reading an entry protects it; the least recently used one is evicted."""
    cache: OrgCache[str] = OrgCache("t", maxsize=2, ttl=None)
    org = uuid4()
    cache.set(org, "a", "A")
    cache.set(org, "b", "B")
    assert cache.get(org, "a") == "A"
    cache.set(org, "c", "C")
    assert cache.get(org, "b") is None
    assert cache.get(org, "a") == "A"
    assert cache.get(org, "c") == "C"


def test_ttl_expires_with_fake_clock() -> None:
    """An entry is present before the TTL and gone after it."""
    clock = FakeClock()
    cache: OrgCache[int] = OrgCache("t", maxsize=4, ttl=60, clock=clock)
    org = uuid4()
    cache.set(org, "k", 1)
    clock.now += 59
    assert cache.get(org, "k") == 1
    clock.now += 2
    assert cache.get(org, "k") is None


async def test_get_or_load_calls_loader_once() -> None:
    """The second get_or_load is served from the cache."""
    cache: OrgCache[int] = OrgCache("t", maxsize=4, ttl=None)
    org = uuid4()
    calls = 0

    async def loader() -> int:
        nonlocal calls
        calls += 1
        return 7

    assert await cache.get_or_load(org, "k", loader) == 7
    assert await cache.get_or_load(org, "k", loader) == 7
    assert calls == 1


def test_invalidate_key_and_org() -> None:
    """invalidate drops one key, or every key of one org only."""
    cache: OrgCache[int] = OrgCache("t", maxsize=8, ttl=None)
    org, other = uuid4(), uuid4()
    for key in ("k", "j"):
        cache.set(org, key, 1)
        cache.set(other, key, 2)
    cache.invalidate(org, "k")
    assert cache.get(org, "k") is None
    assert cache.get(org, "j") == 1
    cache.invalidate(org)
    assert cache.get(org, "j") is None
    assert cache.get(other, "k") == 2
    assert cache.get(other, "j") == 2


def test_clear_all_caches() -> None:
    """clear_all_caches empties every live cache."""
    first: OrgCache[int] = OrgCache("one", maxsize=4, ttl=None)
    second: OrgCache[int] = OrgCache("two", maxsize=4, ttl=None)
    org = uuid4()
    first.set(org, "k", 1)
    second.set(org, "k", 2)
    clear_all_caches()
    assert first.get(org, "k") is None
    assert second.get(org, "k") is None
