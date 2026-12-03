"""Precise sleep of the real clock (SAM-4)."""
import os
import statistics
import time

import pytest

from src.sampling.clock import MonotonicClock

FEATURE = "Measurement sampling"


MAX_MEDIAN_OVERSHOOT_MS = float(os.environ.get("TIMING_MAX_SLEEP_OVERSHOOT_MS", "5"))


@pytest.mark.parametrize("seconds", [0.002, 0.03])
def test_precise_sleep_never_returns_early_and_median_overshoot_is_small(seconds):
    """Statistical on purpose: a shared CI VM can preempt the process once in a while (one 30 ms
    sleep took 60 ms on macOS); the median over repeated sleeps is what reflects the clock."""
    clock = MonotonicClock()
    overshoot_ms = []
    for _ in range(15):
        start = clock.now()
        clock.sleep(seconds)
        elapsed = clock.now() - start
        assert elapsed >= seconds, "sleep returned early"
        overshoot_ms.append((elapsed - seconds) * 1000)
    median = statistics.median(overshoot_ms)
    assert median <= MAX_MEDIAN_OVERSHOOT_MS, f"median {median:.3f} ms, max {max(overshoot_ms):.3f} ms"


def test_sleep_waits_in_short_chunks(monkeypatch):
    """The OS never sees a long timer it could coalesce (the macOS CI finding)."""
    requested = []
    real_sleep = time.sleep
    monkeypatch.setattr("src.sampling.clock.time.sleep", lambda s: (requested.append(s), real_sleep(s)))
    MonotonicClock(max_chunk_s=0.005, spin_s=0.001).sleep(0.05)
    assert requested and max(requested) <= 0.005 + 1e-9


@pytest.mark.parametrize("seconds", [0, -1])
def test_non_positive_sleep_returns_immediately(seconds):
    clock = MonotonicClock()
    start = clock.now()
    clock.sleep(seconds)
    assert clock.now() - start < 0.001
