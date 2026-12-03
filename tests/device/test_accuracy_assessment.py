"""Accuracy assessment end to end (ACC-1..4), visible in Allure with the report and charts attached.

Real emulator runs give precision, availability and timing; the reference bench measures known
currents through the error models in config.yaml. The test proves the method: it must recover the
injected gain and offset, and rank the devices as the configured errors imply.
"""
import json

import pytest

from src.analysis.accuracy import assess
from src.reporting import plots
from src.reporting.console import format_accuracy
from src.testing.test_framework import AmmeterTestFramework

from tests.conftest import PROJECT_ROOT, isolated_overrides
from tests.helpers import allure, attach_file, attach_text, step

FEATURE = "Accuracy assessment"


@pytest.mark.sanity
def test_accuracy_assessment_recovers_injected_errors_and_ranks_devices(tmp_path):
    if allure:
        allure.dynamic.title("Accuracy assessment: reference bench + real runs")
    overrides = isolated_overrides(tmp_path / "results", count=10, frequency=20)
    with step("Real runs on every device (precision, availability, timing)"):
        with AmmeterTestFramework(str(PROJECT_ROOT / "config" / "config.yaml"), overrides=overrides,
                                  results_dir=str(tmp_path / "results")) as framework:
            runs = framework.run_all(save=False)
            config = framework.config
            report = assess(runs, framework.specs, config.get("accuracy"))
    attach_text("Accuracy report", format_accuracy(report))
    (tmp_path / "accuracy.json").write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
    attach_file(tmp_path / "accuracy.json", "Accuracy report (JSON)")
    if plots.available():
        attach_file(plots.plot_accuracy(report, tmp_path / "accuracy.png"), "Chart: accuracy and reliability")
        attach_file(plots.plot_bland_altman(report, tmp_path / "bland_altman.png"), "Chart: Bland-Altman agreement")

    injected = config["accuracy"]["reference"]["devices"]
    for name, model in injected.items():
        with step(f"{name}: bench recovers the injected gain error {model['gain_error_pct']:+g} %"):
            assert report.bench[name]["fitted_gain_error_pct"] == pytest.approx(model["gain_error_pct"], abs=0.5)
    with step("circutor: bench recovers the injected offset"):
        assert report.bench["circutor"]["fitted_offset"] == pytest.approx(
            injected["circutor"]["offset"], rel=0.3)
    with step("Ranking follows the configured errors: greenlee, entes, circutor"):
        assert [r["ammeter"] for r in report.reliability] == ["greenlee", "entes", "circutor"]
    with step("Every device pair has Bland-Altman limits"):
        assert len(report.agreement) == 3
        assert all(a["loa_low"] < a["mean_difference"] < a["loa_high"] for a in report.agreement.values())
