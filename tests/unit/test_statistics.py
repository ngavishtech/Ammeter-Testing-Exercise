"""Result analysis against hand-computed values and stdlib oracles (ANA-1..4, ANA-B2)."""
import math
import statistics

import pytest

from src.analysis.statistics import consistency, describe, percentile, t_critical_95, timing
from src.core.models import Sample, SampleStatus

FEATURE = "Result analysis"

DATA = [2, 4, 4, 4, 5, 5, 7, 9]     # classic textbook set: mean 5, population std 2


@pytest.mark.smoke
def test_core_metrics_on_known_dataset():
    s = describe(DATA)
    assert (s["count"], s["mean"], s["median"], s["min"], s["max"], s["range"]) == (8, 5, 4.5, 2, 9, 7)
    assert s["std"] == pytest.approx(math.sqrt(32 / 7))          # sample std (n-1)
    assert s["cv_pct"] == pytest.approx(math.sqrt(32 / 7) / 5 * 100)


@pytest.mark.sanity
def test_percentiles_iqr_and_outliers():
    s = describe(DATA)
    assert (s["p25"], s["p75"], s["iqr"]) == (4.0, 5.5, 1.5)
    assert s["outliers"] == 1                                    # 9 > 5.5 + 1.5 * 1.5


def test_percentiles_match_stdlib_inclusive_quantiles():
    data = sorted([0.3, 1.7, 2.2, 2.9, 3.1, 4.8, 5.0, 7.5, 8.8, 9.9, 12.0])
    oracle = statistics.quantiles(data, n=20, method="inclusive")   # 5%, 10%, ..., 95%
    assert percentile(data, 5) == pytest.approx(oracle[0])
    assert percentile(data, 25) == pytest.approx(oracle[4])
    assert percentile(data, 95) == pytest.approx(oracle[18])


def test_confidence_interval_uses_student_t():
    s = describe(DATA)
    half = 2.365 * math.sqrt(32 / 7) / math.sqrt(8)
    assert (s["ci95_low"], s["ci95_high"]) == (pytest.approx(5 - half), pytest.approx(5 + half))
    assert s["sem"] == pytest.approx(math.sqrt(32 / 7) / math.sqrt(8))


@pytest.mark.parametrize("df, expected", [(1, 12.706), (7, 2.365), (30, 2.042), (35, 2.042), (500, 1.96)])
def test_t_critical_values(df, expected):
    assert t_critical_95(df) == expected


@pytest.mark.sanity
@pytest.mark.parametrize("values, expected_none", [
    ([], ["mean", "median", "std", "min", "max", "cv_pct", "ci95_low"]),
    ([3.0], ["std", "sem", "cv_pct", "ci95_low", "ci95_high"]),
])
def test_edge_cases_return_none_instead_of_raising(values, expected_none):
    s = describe(values)
    assert s["count"] == len(values)
    assert all(s[k] is None for k in expected_none)


def test_identical_values_have_zero_spread():
    s = describe([1.5] * 5)
    assert (s["std"], s["cv_pct"], s["iqr"], s["outliers"]) == (0.0, 0.0, 0.0, 0)


def test_zero_mean_does_not_divide_by_zero():
    assert describe([-1.0, 1.0])["cv_pct"] is None


def _sample(i, status=SampleStatus.OK, started=None, latency=1.0, value=1.0, interval=0.1):
    if status is SampleStatus.MISSED:
        return Sample(i, i * interval, None, None, None, status, "missed")
    return Sample(i, i * interval, i * interval if started is None else started, latency,
                  value if status is SampleStatus.OK else None, status)


def test_timing_counts_outcomes_and_rates():
    samples = [_sample(0), _sample(1, started=0.103, latency=3.0),
               _sample(2, SampleStatus.CONNECTION_ERROR), _sample(3, SampleStatus.MISSED),
               _sample(4, SampleStatus.PROTOCOL_ERROR, started=0.4)]
    t = timing(samples, planned_frequency_hz=10, elapsed_s=0.41)
    assert (t["slots"], t["ok"], t["connection_errors"], t["protocol_errors"], t["missed"]) == (5, 2, 1, 1, 1)
    assert t["success_rate"] == pytest.approx(0.4)
    assert t["achieved_frequency_hz"] == pytest.approx(3 / 0.4)        # 4 attempted over 0.4 s
    assert t["jitter_max_ms"] == pytest.approx(3.0)
    assert t["latency_max_ms"] == pytest.approx(3.0)


def test_timing_with_perfect_schedule():
    t = timing([_sample(i) for i in range(11)], planned_frequency_hz=10, elapsed_s=1.0)
    assert t["achieved_frequency_hz"] == pytest.approx(10)
    assert t["frequency_error_pct"] == pytest.approx(0, abs=1e-9)
    assert t["jitter_p95_ms"] == pytest.approx(0, abs=1e-9)


def test_timing_with_no_attempts():
    t = timing([_sample(0, SampleStatus.MISSED)], planned_frequency_hz=10, elapsed_s=0)
    assert t["success_rate"] == 0 and t["achieved_frequency_hz"] is None and t["latency_mean_ms"] is None


@pytest.mark.sanity
def test_consistency_detects_drift():
    ramp = [10 + 0.1 * i for i in range(20)]                     # +1.9 over the run
    c = consistency(ramp)
    assert c["drift_per_sample"] == pytest.approx(0.1)
    assert c["drift_pct_of_mean"] == pytest.approx(1.9 / statistics.fmean(ramp) * 100)
    assert c["half_change_pct"] > 0


def test_consistency_flags_out_of_control_spike():
    values = [10.0, 10.1, 9.9, 10.0] * 10 + [30.0]
    c = consistency(values)
    assert c["out_of_control"] == 1 and c["control_high"] < 30


def test_consistency_needs_at_least_four_points():
    assert all(v is None for v in consistency([1, 2, 3]).values())
