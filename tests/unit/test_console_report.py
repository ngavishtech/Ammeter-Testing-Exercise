"""Console reports: consistent layout, readable numbers, missing values (API-2, EVA-4)."""
import pytest

from src.analysis.acceptance import evaluate, summarize
from src.core.models import AmmeterSpec, RunResult, Sample, SampleStatus
from src.reporting.console import (format_comparison, format_run, format_runs_list, format_samples,
                                   format_summary_table, num)
from src.sampling.plan import SamplingPlan
from src.sampling.sampler import SamplingResult

FEATURE = "Result reporting"


def make_run(name, values):
    spec = AmmeterSpec(name, "127.0.0.1", 0, "C", expected_range=(0.0, 1000.0))
    samples = [Sample(i, i * 0.1, i * 0.1, 0.5, v, SampleStatus.OK) if v is not None else
               Sample(i, i * 0.1, None, None, None, SampleStatus.MISSED, "slot missed") for i, v in enumerate(values)]
    plan = SamplingPlan.resolve(len(values), None, 10)
    sampling = SamplingResult(samples, "t0", "t1", 1.0, False, plan)
    summary = summarize(spec, sampling)
    status, checks = evaluate(summary)
    return RunResult(f"RUN_{name}", name, status, {"plan": plan.to_dict()}, summary, checks, samples)


@pytest.mark.smoke
def test_run_report_contains_every_section():
    text = format_run(make_run("entes", [10.0, 20.0, 30.0]), archive_path="results/runs/x")
    for label in ("=== entes", "PASSED", "Plan", "Collection", "Timing", "Statistics", "Precision",
                  "Consistency", "[PASS] success_rate", "Archived"):
        assert label in text
    assert "mean 20 | median 20 | std 10" in text


def test_numbers_keep_significant_digits_across_magnitudes():
    assert (num(0.0292024123), num(68.32791234), num(None)) == ("0.0292024", "68.3279", "-")


def test_missing_metrics_render_as_dash():
    text = format_run(make_run("circutor", [0.02]))       # one value: no std, no CI
    assert "std -" in text and "CV -" in text


def test_summary_table_has_one_row_per_device():
    lines = format_summary_table([make_run("greenlee", [0.1, 0.2]), make_run("entes", [50.0, 60.0])]).splitlines()
    assert lines[0].split()[:3] == ["Ammeter", "Status", "OK"]
    assert [l.split()[0] for l in lines[2:]] == ["greenlee", "entes"]


def test_samples_table_shows_missed_slots():
    text = format_samples(make_run("entes", [1.0, None]))
    assert "missed" in text and "slot missed" in text


def test_runs_list_and_comparison():
    entry = {"run_id": "R1", "status": "passed", "started_at_utc": "2026-12-03T09:00:00+00:00",
             "ok": 5, "samples": 5, "mean": 1.5, "cv_pct": 3.0, "git_commit": "abc",
             "std": 0.1, "success_rate": 1.0, "achieved_frequency_hz": 10.0,
             "delta_pct": {"mean": 0.0, "std": 0.0}}
    assert "R1" in format_runs_list([entry]) and format_runs_list([]) == "No runs found."
    assert "100.0%" in format_comparison([entry])
