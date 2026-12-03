"""Timing precision with the real clock against a real emulator (SAM-4).

Thresholds are deliberately loose for shared CI runners; override them with environment variables
(``TIMING_MAX_FREQ_ERROR``, ``TIMING_MAX_JITTER_P95_MS``, ``TIMING_MAX_MISSED_FRACTION``) for a tighter local or lab check.
"""
import os
import statistics

import pytest

from src.devices.ammeter import SocketAmmeter
from src.sampling.plan import SamplingPlan
from src.sampling.sampler import Sampler

FEATURE = "Measurement sampling"

MAX_FREQ_ERROR = float(os.environ.get("TIMING_MAX_FREQ_ERROR", "0.05"))          # 5 %
MAX_JITTER_P95_MS = float(os.environ.get("TIMING_MAX_JITTER_P95_MS", "25"))
# A shared VM can stall the process once (64 ms seen on macOS CI): a rare missed slot is what the
# "missed" status is for. Systemic problems show in the median / p95 jitter, which stay strict.
MAX_MISSED_FRACTION = float(os.environ.get("TIMING_MAX_MISSED_FRACTION", "0.05"))


@pytest.mark.slow
@pytest.mark.parametrize("frequency", [10, 50])
def test_achieved_frequency_and_jitter_are_within_limits(emulator_specs, frequency):
    plan = SamplingPlan.resolve(None, 1.0, frequency)
    result = Sampler().run(SocketAmmeter(emulator_specs["entes"]), plan)
    attempted = [s for s in result.samples if s.started_s is not None]      # excludes missed slots
    missed = len(result.samples) - len(attempted)
    jitter_ms = sorted((s.started_s - s.scheduled_s) * 1000 for s in attempted)
    p95 = jitter_ms[int(0.95 * (len(jitter_ms) - 1))]
    detail = (f"missed {missed}/{len(result.samples)}, jitter median {statistics.median(jitter_ms):.2f} ms, "
              f"p95 {p95:.2f} ms, max {jitter_ms[-1]:.2f} ms")
    assert missed <= MAX_MISSED_FRACTION * len(result.samples), detail
    assert all(s.ok for s in attempted), detail
    achieved = (len(attempted) - 1) / (attempted[-1].started_s - attempted[0].started_s)
    assert abs(achieved - frequency) / frequency <= MAX_FREQ_ERROR, f"achieved {achieved:.2f} Hz; {detail}"
    assert p95 <= MAX_JITTER_P95_MS, detail
