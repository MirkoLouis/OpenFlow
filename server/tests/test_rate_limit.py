"""Unit tests of the in-memory login rate limiter with an injected clock."""

from openflow.core.rate_limit import LoginRateLimiter


class FakeClock:
    """A manually advanced monotonic clock."""

    def __init__(self) -> None:
        """Start at an arbitrary non-zero time."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Current fake time in seconds."""
        return self.now


def test_blocks_after_max_failures_on_either_key() -> None:
    """Reaching max_attempts on any one key blocks a check naming that key."""
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60, clock=FakeClock())
    for _ in range(3):
        limiter.record_failure(["email:a", "ip:1"])
    assert limiter.is_blocked(["email:a", "ip:2"])
    assert limiter.is_blocked(["email:b", "ip:1"])
    assert not limiter.is_blocked(["email:b", "ip:2"])


def test_failures_expire_after_window() -> None:
    """Old failures stop counting once the window has passed."""
    clock = FakeClock()
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=60, clock=clock)
    limiter.record_failure(["k"])
    limiter.record_failure(["k"])
    assert limiter.is_blocked(["k"])
    clock.now += 61
    assert not limiter.is_blocked(["k"])


def test_sliding_window_drops_only_old_failures() -> None:
    """Failures at different times expire individually."""
    clock = FakeClock()
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=60, clock=clock)
    limiter.record_failure(["k"])
    clock.now += 40
    limiter.record_failure(["k"])
    clock.now += 30
    assert not limiter.is_blocked(["k"])


def test_reset_clears_keys() -> None:
    """A success resets the named keys."""
    limiter = LoginRateLimiter(max_attempts=1, window_seconds=60, clock=FakeClock())
    limiter.record_failure(["k", "j"])
    limiter.reset(["k", "j"])
    assert not limiter.is_blocked(["k", "j"])
