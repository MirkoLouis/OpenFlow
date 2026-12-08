"""Backoff schedule: min(30 s * 2^(attempts-1), 1 h) with +-20% uniform jitter."""

import random

import pytest

from openflow.worker.backoff import backoff_seconds


@pytest.mark.parametrize(
    ("attempts", "low", "high"),
    [(1, 24.0, 36.0), (3, 96.0, 144.0), (12, 2880.0, 4320.0)],
)
def test_backoff_bounds(attempts: int, low: float, high: float) -> None:
    """Every seeded draw stays inside the jitter band around the capped exponential."""
    rng = random.Random(1234)
    # 200 draws per attempt count must all land inside the band.
    for _ in range(200):
        assert low <= backoff_seconds(attempts, rng) <= high
