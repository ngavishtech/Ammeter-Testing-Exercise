"""Run verdict: summary structure and configurable acceptance checks."""
import pytest

from src.analysis.acceptance import evaluate, summarize
from src.core.models import AmmeterSpec, RunStatus, Sample, SampleStatus
from src.sampling.plan import SamplingPlan
from src.sampling.sampler import SamplingResult

FEATURE = "Result analysis"

SPEC = AmmeterSpec("dev", "127.0.0.1", 0, "CMD", expected_range=(1.0, 10.0))


def run_with(values, aborted=False):
    """values: floats, or a SampleStatus for a failed slot."""
    samples = []
    for i, v in enumerate(values):
        if isinstance(v, SampleStatus):
            samples.append(Sample(i, i * 0.1, i * 0.1, 1.0, None, v, "err"))
        else:
            samples.append(Sample(i, i * 0.1, i * 0.1, 1.0, v, SampleStatus.OK))
    return SamplingResult(samples, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:01+00:00",
                          1.0, aborted, SamplingPlan.resolve(len(values), None, 10))


@pytest.mark.smoke
def test_summary_has_the_same_sections_for_every_device():
    summary = summarize(SPEC, run_with([2.0, 3.0, 4.0]))
    assert set(summary) == {"unit", "statistics", "timing", "consistency", "range"}
    assert summary["statistics"]["mean"] == 3.0


def test_all_good_readings_pass():
    status, checks = evaluate(summarize(SPEC, run_with([2.0, 3.0, 4.0, 5.0])))
    assert status is RunStatus.PASSED
    assert [c.name for c in checks] == ["success_rate", "min_valid_samples", "values_in_expected_range"]


@pytest.mark.sanity
def test_some_failures_within_allowed_rate_is_degraded():
    values = [2.0] * 19 + [SampleStatus.CONNECTION_ERROR]
    status, _ = evaluate(summarize(SPEC, run_with(values)))
    assert status is RunStatus.DEGRADED


def test_too_many_failures_fail_the_run():
    values = [2.0] * 8 + [SampleStatus.PROTOCOL_ERROR] * 2
    status, checks = evaluate(summarize(SPEC, run_with(values)))
    assert status is RunStatus.FAILED
    assert not next(c for c in checks if c.name == "success_rate").passed


def test_out_of_range_reading_fails_the_run_and_is_located():
    summary = summarize(SPEC, run_with([2.0, 50.0, 3.0]))
    status, checks = evaluate(summary)
    assert status is RunStatus.FAILED
    assert summary["range"]["out_of_range_indexes"] == [1]
    assert "1 reading(s) outside [1.0, 10.0]" in next(c for c in checks if c.name == "values_in_expected_range").detail


def test_range_check_can_be_disabled():
    status, _ = evaluate(summarize(SPEC, run_with([2.0, 50.0, 3.0])),
                         acceptance={"require_values_in_expected_range": False})
    assert status is RunStatus.PASSED


def test_optional_timing_checks():
    summary = summarize(SPEC, run_with([2.0, 3.0, 4.0]))
    _, checks = evaluate(summary, acceptance={"max_frequency_error_pct": 5, "max_jitter_p95_ms": 25})
    assert {c.name: c.passed for c in checks}["frequency_error"] is True
    assert {c.name: c.passed for c in checks}["jitter_p95"] is True


def test_aborted_run_is_reported_as_aborted():
    status, _ = evaluate(summarize(SPEC, run_with([2.0, 3.0])), aborted=True)
    assert status is RunStatus.ABORTED


def test_no_valid_readings_fail_minimum_samples():
    status, checks = evaluate(summarize(SPEC, run_with([SampleStatus.CONNECTION_ERROR] * 3)))
    assert status is RunStatus.FAILED
    assert not next(c for c in checks if c.name == "min_valid_samples").passed
