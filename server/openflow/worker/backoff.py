"""Retry delay schedule for failed background jobs."""

import random

BASE_SECONDS = 30.0
CAP_SECONDS = 3600.0
JITTER_FRACTION = 0.2
# 30 s * 2^7 already exceeds the cap; bounding the exponent keeps huge attempt counts finite.
MAX_EXPONENT = 16


def backoff_seconds(attempts: int, rng: random.Random) -> float:
    """Delay before the next try: min(30 s * 2^(attempts-1), 1 h) with +-20% uniform jitter."""
    exponent = min(max(attempts, 1) - 1, MAX_EXPONENT)
    base = min(BASE_SECONDS * 2**exponent, CAP_SECONDS)
    return base * rng.uniform(1 - JITTER_FRACTION, 1 + JITTER_FRACTION)
