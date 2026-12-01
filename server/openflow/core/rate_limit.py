"""In-memory sliding-window rate limiter for login attempts (one instance per app)."""

import math
import time
from collections import deque
from collections.abc import Callable, Iterable

# Above this many tracked keys, expired entries are swept to bound memory.
SWEEP_THRESHOLD = 10_000


class LoginRateLimiter:
    """Counts failed attempts per key inside a sliding window; a success resets the key."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: float = 300,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Configure the threshold, window length and (injectable) monotonic clock."""
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.clock = clock
        self.failures: dict[str, deque[float]] = {}

    def prune(self, key: str) -> deque[float]:
        """Drop the key's failures older than the window and return the remaining ones."""
        timestamps = self.failures.get(key)
        if timestamps is None:
            return deque()
        cutoff = self.clock() - self.window_seconds
        # Timestamps are appended in order, so expired ones sit at the left.
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()
        # Forget keys with no failures left.
        if not timestamps:
            del self.failures[key]
        return timestamps

    def is_blocked(self, keys: Iterable[str]) -> bool:
        """Whether any key has max_attempts or more attempts inside the window."""
        return any(len(self.prune(key)) >= self.max_attempts for key in keys)

    def try_acquire(self, keys: Iterable[str]) -> bool:
        """Atomically check and reserve one attempt on every key; False when blocked.

        Fully synchronous (no await), so concurrent requests on the event loop cannot
        interleave between the check and the reservation. The reservation counts as a
        failure unless the caller clears it with reset() after a success.
        """
        key_list = list(keys)
        if self.is_blocked(key_list):
            return False
        # Bound memory against floods of distinct keys.
        if len(self.failures) > SWEEP_THRESHOLD:
            self.sweep()
        now = self.clock()
        for key in key_list:
            self.failures.setdefault(key, deque()).append(now)
        return True

    def retry_after(self, keys: Iterable[str]) -> int:
        """Whole seconds until the blocking key admits another attempt (at least 1)."""
        now = self.clock()
        waits = [
            timestamps[0] + self.window_seconds - now
            for key in keys
            if len(timestamps := self.prune(key)) >= self.max_attempts
        ]
        return max(1, math.ceil(max(waits, default=self.window_seconds)))

    def reset(self, keys: Iterable[str]) -> None:
        """Forget all failures of the keys (after a successful login)."""
        for key in keys:
            self.failures.pop(key, None)

    def sweep(self) -> None:
        """Prune every tracked key, removing the ones whose failures all expired."""
        for key in list(self.failures):
            self.prune(key)
