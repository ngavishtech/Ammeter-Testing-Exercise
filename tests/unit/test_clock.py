"""Precise sleep of the real clock (SAM-4)."""
import time

import pytest

from src.sampling.clock import MonotonicClock

FEATURE = "Measurement sampling"


@pytest.mark.parametrize("seconds", [0.002, 0.03, 0.12])
def test_precise_sleep_never_returns_early_and_overshoots_little(seconds):
    clock = MonotonicClock()
    start = clock.now()
    clock.sleep(seconds)
    elapsed = clock.now() - start
    assert seconds <= elapsed < seconds + 0.010, f"slept {elapsed * 1000:.3f} ms for {seconds * 1000} ms"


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
