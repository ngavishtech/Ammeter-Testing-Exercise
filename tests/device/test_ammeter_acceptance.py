"""Device acceptance runs: the framework testing the ammeters.

Each test is one archived run (sample -> analyze -> verdict) on one device. What "acceptance"
means - plan, acceptance rules, tags - is the ``acceptance`` scenario in config.yaml (BON-3). In Allure every run
shows its report, statistics, samples and metadata as attachments, and a measurement trend built
from the published archive (``AMMETER_ARCHIVE_DIR``, the ``data/`` folder of the gh-pages branch).

Environment:
  AMMETER_RESULTS_DIR   where runs are archived (CI publishes them); default: a temp directory
  AMMETER_ARCHIVE_DIR   previously published archive, for trends; optional
  DEVICE_TEST_COUNT / DEVICE_TEST_FREQUENCY_HZ   override the scenario's sampling plan
"""
import os
import statistics
from pathlib import Path

import pytest

from src.core.models import RunStatus
from src.reporting import plots
from src.reporting.console import format_run, format_summary_table, num
from src.storage.result_store import ResultStore
from src.testing.scenarios import get_scenario
from src.testing.test_framework import AmmeterTestFramework
from src.utils.config import deep_merge, load_config

from tests.conftest import PROJECT_ROOT
from tests.helpers import allure, attach_file, attach_json, attach_text, step

FEATURE = "Device acceptance"
AMMETERS = ["greenlee", "entes", "circutor"]
SCENARIO = get_scenario(load_config(PROJECT_ROOT / "config" / "config.yaml"), "acceptance")
TREND_RUNS = 20
_RUNS = {}


@pytest.fixture(scope="module")
def device_framework(tmp_path_factory):
    results_dir = os.environ.get("AMMETER_RESULTS_DIR") or str(tmp_path_factory.mktemp("device-results"))
    overrides = deep_merge(SCENARIO.overrides(), {"ammeters": {name: {"port": 0} for name in AMMETERS}})
    if os.environ.get("DEVICE_TEST_COUNT") or os.environ.get("DEVICE_TEST_FREQUENCY_HZ"):
        overrides["testing"] = {**overrides.get("testing", {}), "sampling": {
            "measurements_count": int(os.environ.get("DEVICE_TEST_COUNT", "20")),
            "total_duration_seconds": None,
            "sampling_frequency_hz": float(os.environ.get("DEVICE_TEST_FREQUENCY_HZ", "10"))}}
    with AmmeterTestFramework(str(PROJECT_ROOT / "config" / "config.yaml"), overrides=overrides,
                              results_dir=results_dir) as framework:
        yield framework


@pytest.fixture(scope="module")
def archive():
    path = os.environ.get("AMMETER_ARCHIVE_DIR")
    return ResultStore(Path(path)) if path and Path(path).exists() else None


def trend_table(history, current) -> str:
    rows = [f"{'Run ID':<40} {'Status':<8} {'Mean':>11} {'Std':>11} {'CV':>7} {'Success':>8}"]
    for e in history + [current]:
        marker = "  <- this run" if e is current else ""
        rate = e.get("success_rate")
        rows.append(f"{e['run_id']:<40} {e.get('status', '-'):<8} {num(e.get('mean')):>11} "
                    f"{num(e.get('std')):>11} {num(e.get('cv_pct'), 3):>6}% "
                    f"{'-' if rate is None else f'{rate:.0%}':>8}{marker}")
    means = [e["mean"] for e in history if e.get("mean") is not None]
    if len(means) >= 2:
        rows.append("")
        rows.append(f"Historical mean of run means: {num(statistics.fmean(means))} "
                    f"(std {num(statistics.stdev(means))}, {len(means)} runs); "
                    f"this run: {num(current.get('mean'))}")
    return "\n".join(rows)


@pytest.mark.parametrize("name", AMMETERS)
def test_device_acceptance(device_framework, archive, name):
    if allure:
        allure.dynamic.story(name)
        allure.dynamic.title(f"{name}: acceptance run")
        allure.dynamic.description(f"Method: {device_framework.specs[name].method}. "
                                   f"Plan: {device_framework.plan.to_dict()}")

    with step(f"Sample {name}: {device_framework.plan.measurements_count} readings "
              f"@ {device_framework.plan.sampling_frequency_hz:g} Hz"):
        run = device_framework.run(name, tags=SCENARIO.run_tags)
        _RUNS[name] = run
    run_dir = device_framework.store.run_dir(run.run_id)

    with step("Report and archive"):
        attach_text("Run report", format_run(run, str(run_dir)))
        attach_json("Summary", {"status": run.status.value, "checks": [c.to_dict() for c in run.checks],
                                **run.summary})
        attach_file(run_dir / "samples.csv", "Samples (CSV)")
        attach_file(run_dir / "metadata.json", "Metadata")
        attach_file(run_dir / "plots" / "run_overview.png", "Chart: run overview")

    with step("Measurement trend vs published archive"):
        if archive is None:
            attach_text("Trend", "No published archive available (first run, or AMMETER_ARCHIVE_DIR unset).")
        else:
            current = next(e for e in device_framework.store.list_runs(ammeter=name)
                           if e["run_id"] == run.run_id)
            history = archive.history(name, limit=TREND_RUNS)
            attach_text("Trend (last runs)", trend_table(history, current))
            if plots.available():
                attach_file(plots.plot_trend(history + [current], name, run_dir / "plots" / "trend.png",
                                             current_run_id=run.run_id), "Chart: measurement trend")

    for check in run.checks:
        with step(f"[{'PASS' if check.passed else 'FAIL'}] {check.name}: {check.detail}"):
            pass
    failed = [f"{c.name}: {c.detail}" for c in run.checks if not c.passed]
    assert run.status in (RunStatus.PASSED, RunStatus.DEGRADED), "; ".join(failed)


def test_cross_device_summary(tmp_path):
    """The session-level view: one row per device, same columns (API-2)."""
    if allure:
        allure.dynamic.title("Cross-device summary")
    missing = [n for n in AMMETERS if n not in _RUNS]
    if missing:
        pytest.skip(f"device runs not executed in this session: {', '.join(missing)}")
    table = format_summary_table(_RUNS[n] for n in AMMETERS)
    attach_text("Summary table", table)
    if plots.available():
        chart = plots.plot_comparison([_RUNS[n] for n in AMMETERS], tmp_path / "comparison.png")
        attach_file(chart, "Chart: devices compared")
    assert all(_RUNS[n].summary["statistics"]["count"] > 0 for n in AMMETERS)
