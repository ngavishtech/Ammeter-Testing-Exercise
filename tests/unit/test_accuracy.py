"""Accuracy assessment math (ACC-1..4): fits, agreement, bench recovery, reliability scoring."""
import random

import pytest

from src.analysis import accuracy as acc
from src.core.models import AmmeterSpec, RunResult, RunStatus
from src.utils.config import ConfigError

FEATURE = "Accuracy assessment"
SPECS = {"a": AmmeterSpec("a", "h", 0, "C", expected_range=(10.0, 110.0)),
         "b": AmmeterSpec("b", "h", 0, "C", expected_range=(0.001, 0.101))}


def test_linear_fit_is_exact_on_a_line():
    assert acc.linear_fit([1, 2, 3, 4], [2.5, 4.5, 6.5, 8.5]) == pytest.approx((2.0, 0.5))


def test_bland_altman_on_known_differences():
    a = [1.0, 2.0, 3.0, 4.0]
    b = [0.9, 1.9, 2.8, 3.8]                  # differences 0.1, 0.1, 0.2, 0.2
    result = acc.bland_altman(a, b)
    assert result["mean_difference"] == pytest.approx(0.15)
    sd = result["sd_difference"]
    assert (result["loa_low"], result["loa_high"]) == pytest.approx((0.15 - 1.96 * sd, 0.15 + 1.96 * sd))
    with pytest.raises(ValueError):
        acc.bland_altman([1.0], [1.0])


def test_reference_levels_are_percent_of_range():
    assert acc.reference_levels(SPECS["a"], [10, 50, 90]) == pytest.approx([20.0, 60.0, 100.0])
    with pytest.raises(ConfigError, match=r"\(0, 100\)"):
        acc.reference_levels(SPECS["a"], [0])
    with pytest.raises(ConfigError, match="expected_range"):
        acc.reference_levels(AmmeterSpec("x", "h", 0, "C"), [50])


@pytest.mark.smoke
def test_noise_free_bench_recovers_gain_and_offset_exactly():
    models = {"a": acc.ErrorModel(gain_error_pct=-2.5), "b": acc.ErrorModel(offset=0.0005)}
    pairs = acc.run_bench(SPECS, models, [10, 50, 90], samples_per_level=3, seed=1)
    a, b = acc.error_stats(pairs["a"], 2.0), acc.error_stats(pairs["b"], 2.0)
    assert a["fitted_gain_error_pct"] == pytest.approx(-2.5) and a["bias_pct"] == pytest.approx(-2.5)
    assert a["within_tolerance_pct"] == 0                       # -2.5 % is outside a 2 % class
    assert b["fitted_offset"] == pytest.approx(0.0005) and b["fitted_gain_error_pct"] == pytest.approx(0, abs=1e-9)
    assert b["max_abs_error_pct"] == pytest.approx(0.0005 / 0.011 * 100)   # offset hurts most at the low end


@pytest.mark.sanity
def test_noisy_bench_recovers_injected_errors_within_tolerance():
    models = {"a": acc.ErrorModel(gain_error_pct=1.0, noise_pct=1.0)}
    pairs = acc.run_bench({"a": SPECS["a"]}, models, [10, 50, 90], samples_per_level=200, seed=7)
    stats = acc.error_stats(pairs["a"], 2.0)
    assert stats["bias_pct"] == pytest.approx(1.0, abs=0.15)
    assert stats["sd_pct"] == pytest.approx(1.0, abs=0.15)


def test_bench_is_reproducible_with_a_seed():
    models = {"a": acc.ErrorModel(noise_pct=2.0)}
    first = acc.run_bench({"a": SPECS["a"]}, models, [50], 5, seed=3)
    assert first == acc.run_bench({"a": SPECS["a"]}, models, [50], 5, seed=3)


def test_error_model_validation():
    assert acc.ErrorModel.from_config("a", None) == acc.ErrorModel()
    with pytest.raises(ConfigError, match="unknown key"):
        acc.ErrorModel.from_config("a", {"gain": 1})
    with pytest.raises(ConfigError, match="noise_pct must be >= 0"):
        acc.ErrorModel.from_config("a", {"noise_pct": -1})


@pytest.mark.sanity
def test_reliability_ranking_and_breakdown():
    components = {"good": {"accuracy": 0.1, "precision": 0.5, "availability": 0.0, "timing": 1.0},
                  "bad": {"accuracy": 3.0, "precision": 2.0, "availability": 10.0, "timing": 40.0}}
    ranking = acc.reliability_scores(components, acc.DEFAULT_WEIGHTS)
    assert [r["ammeter"] for r in ranking] == ["good", "bad"] and ranking[0]["rank"] == 1
    assert ranking[0]["score"] == pytest.approx(100.0)
    assert ranking[1]["score"] == pytest.approx(0.0)
    assert sum(ranking[1]["penalty_points"].values()) == pytest.approx(100.0)


def test_immaterial_differences_cost_little():
    """Regression: min-max made a 0.2 ms jitter difference cost the full timing weight."""
    components = {"x": {"accuracy": 1.0, "precision": 1.0, "availability": 0.0, "timing": 0.5},
                  "y": {"accuracy": 1.0, "precision": 1.0, "availability": 0.0, "timing": 0.7}}
    ranking = {r["ammeter"]: r for r in acc.reliability_scores(components, acc.DEFAULT_WEIGHTS)}
    assert ranking["y"]["penalty_points"]["timing"] == pytest.approx(10 * 0.2 / 5.0)   # 0.4 of 10 points


def test_weights_must_be_positive():
    with pytest.raises(ConfigError, match="more than 0"):
        acc.reliability_scores({"x": {"accuracy": 1}}, {"accuracy": 0})


def make_run(name, mean, sem, success=1.0, jitter=0.5):
    stats = {"mean": mean, "sem": sem, "cv_pct": 50.0, "count": 20,
             "ci95_low": mean - 2 * sem, "ci95_high": mean + 2 * sem}
    return RunResult(f"R_{name}", name, RunStatus.PASSED, {},
                     {"statistics": stats, "timing": {"success_rate": success, "jitter_p95_ms": jitter}})


def test_model_conformance_flags_a_biased_mean():
    ok = acc.model_conformance(make_run("a", 100.0, 5.0), 102.0)
    biased = acc.model_conformance(make_run("a", 100.0, 1.0), 110.0)
    assert ok["consistent"] is True and ok["bias_pct"] == pytest.approx(-2 / 102 * 100)
    assert biased["consistent"] is False and biased["z"] == pytest.approx(-10.0)
    assert acc.model_conformance(make_run("a", 100.0, 1.0), None)["consistent"] is None


def test_assess_combines_runs_and_bench():
    cfg = {"model_means": {"a": 60.0},
           "reference": {"levels_pct_of_range": [50], "samples_per_level": 10, "seed": 1,
                         "devices": {"a": {"gain_error_pct": 0.2}, "b": {"gain_error_pct": 3.0}}}}
    report = acc.assess({"a": make_run("a", 60.0, 2.0), "b": make_run("b", 0.05, 0.001)}, SPECS, cfg)
    assert report.most_reliable == "a"
    assert set(report.agreement) == {"a vs b"}
    data = report.to_dict()
    assert "bench_pairs" not in data and data["most_reliable"] == "a" and data["run_ids"]["b"] == "R_b"
    with pytest.raises(ConfigError, match="samples_per_level"):
        acc.assess({"a": make_run("a", 60.0, 2.0)}, SPECS, {"reference": {"samples_per_level": 1}})
