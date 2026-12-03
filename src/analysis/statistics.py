"""Result analysis: value statistics, timing quality and consistency (ANA-1..4, ANA-B2).

Standard library only (``statistics``, ``math``): exact for these sample sizes, no dependency.
Conventions (documented in DOCUMENTATION.md):
  * std is the *sample* standard deviation (n-1): readings are a sample of the device's behavior.
  * Percentiles use linear interpolation between order statistics (same as numpy's default and
    ``statistics.quantiles(method="inclusive")``).
  * Failed or missed samples never enter value statistics, but they are counted and reported.
"""
from __future__ import annotations

import math
import statistics
from typing import Dict, List, Optional, Sequence

from src.core.models import Sample, SampleStatus

# Two-sided 95% Student t critical values by degrees of freedom (normal value beyond 120).
_T_975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
          9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120,
          17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
          25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042, 40: 2.021, 60: 2.000,
          120: 1.980}


def t_critical_95(df: int) -> float:
    if df < 1:
        raise ValueError("degrees of freedom must be >= 1")
    if df in _T_975:
        return _T_975[df]
    lower = [k for k in _T_975 if k < df]
    return _T_975[max(lower)] if df < 120 else 1.960   # conservative: next lower df


def percentile(sorted_values: Sequence[float], p: float) -> float:
    """Linear-interpolation percentile of already sorted values, ``p`` in [0, 100]."""
    if not sorted_values:
        raise ValueError("percentile of empty data")
    position = (len(sorted_values) - 1) * p / 100.0
    low = math.floor(position)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def describe(values: Sequence[float]) -> Dict[str, Optional[float]]:
    """Statistics of the valid readings. Undefined metrics are None, never an exception."""
    keys = ("count", "mean", "median", "std", "min", "max", "range", "cv_pct", "sem",
            "ci95_low", "ci95_high", "p05", "p25", "p75", "p95", "iqr", "outliers")
    result: Dict[str, Optional[float]] = dict.fromkeys(keys)
    n = len(values)
    result["count"] = n
    if n == 0:
        return result
    data = sorted(values)
    mean = statistics.fmean(data)
    result.update(mean=mean, median=statistics.median(data), min=data[0], max=data[-1],
                  range=data[-1] - data[0], p05=percentile(data, 5), p25=percentile(data, 25),
                  p75=percentile(data, 75), p95=percentile(data, 95))
    result["iqr"] = result["p75"] - result["p25"]
    low_fence = result["p25"] - 1.5 * result["iqr"]
    high_fence = result["p75"] + 1.5 * result["iqr"]
    result["outliers"] = sum(1 for v in data if v < low_fence or v > high_fence)   # Tukey fences
    if n >= 2:
        std = statistics.stdev(data)
        sem = std / math.sqrt(n)
        half_width = t_critical_95(n - 1) * sem
        result.update(std=std, sem=sem, ci95_low=mean - half_width, ci95_high=mean + half_width,
                      cv_pct=(std / abs(mean) * 100.0) if mean != 0 else None)
    return result


def timing(samples: Sequence[Sample], planned_frequency_hz: float, elapsed_s: float) -> Dict[str, Optional[float]]:
    """Data-collection quality: success rate, achieved rate, latency and scheduling jitter."""
    total = len(samples)
    attempted = [s for s in samples if s.status is not SampleStatus.MISSED]
    ok = [s for s in samples if s.ok]
    starts = [s.started_s for s in attempted]
    latencies = sorted(s.latency_ms for s in attempted)
    jitter = sorted((s.started_s - s.scheduled_s) * 1000.0 for s in attempted)
    achieved = None
    if len(starts) >= 2 and starts[-1] > starts[0]:
        achieved = (len(starts) - 1) / (starts[-1] - starts[0])

    def stats(sorted_ms: List[float], prefix: str) -> Dict[str, Optional[float]]:
        if not sorted_ms:
            return {f"{prefix}_mean_ms": None, f"{prefix}_p95_ms": None, f"{prefix}_max_ms": None}
        return {f"{prefix}_mean_ms": statistics.fmean(sorted_ms),
                f"{prefix}_p95_ms": percentile(sorted_ms, 95), f"{prefix}_max_ms": sorted_ms[-1]}

    return {
        "slots": total,
        "ok": len(ok),
        "connection_errors": sum(s.status is SampleStatus.CONNECTION_ERROR for s in samples),
        "protocol_errors": sum(s.status is SampleStatus.PROTOCOL_ERROR for s in samples),
        "missed": total - len(attempted),
        "success_rate": (len(ok) / total) if total else None,
        "planned_frequency_hz": planned_frequency_hz,
        "achieved_frequency_hz": achieved,
        "frequency_error_pct": (abs(achieved - planned_frequency_hz) / planned_frequency_hz * 100.0)
        if achieved else None,
        "elapsed_s": elapsed_s,
        **stats(latencies, "latency"),
        **stats(jitter, "jitter"),
    }


def consistency(values: Sequence[float], sigma: float = 3.0) -> Dict[str, Optional[float]]:
    """Stability of the readings over the run (ANA-B2).

    * drift: least-squares slope over the sample index, expressed as % of the mean over the run
    * half_change_pct: second-half mean vs first-half mean
    * out_of_control: readings outside mean +- sigma x std (Shewhart individuals chart)
    """
    result: Dict[str, Optional[float]] = dict.fromkeys(
        ("drift_per_sample", "drift_pct_of_mean", "half_change_pct", "control_low",
         "control_high", "out_of_control"))
    n = len(values)
    if n < 4:
        return result
    mean = statistics.fmean(values)
    x_mean = (n - 1) / 2.0
    sxx = sum((i - x_mean) ** 2 for i in range(n))
    slope = sum((i - x_mean) * (v - mean) for i, v in enumerate(values)) / sxx
    first, second = statistics.fmean(values[: n // 2]), statistics.fmean(values[n // 2:])
    std = statistics.stdev(values)
    result.update(drift_per_sample=slope,
                  drift_pct_of_mean=(slope * (n - 1) / mean * 100.0) if mean else None,
                  half_change_pct=((second - first) / first * 100.0) if first else None,
                  control_low=mean - sigma * std, control_high=mean + sigma * std)
    result["out_of_control"] = sum(1 for v in values
                                   if v < result["control_low"] or v > result["control_high"])
    return result
