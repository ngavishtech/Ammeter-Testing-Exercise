"""Error simulation runs (BON-1, EVA-3): inject each fault profile and prove the framework
classified every injected fault correctly - visible in Allure with the run report attached.

Mapping checked for every run (client retries disabled, so one request = one slot):
    timeout + reset + outage   -> connection_error slots
    drop + error + garbage + nan -> protocol_error slots
    spike (factor 50 on ENTES) -> readings outside the expected range
Runs are tagged "error-simulation" (not "acceptance"), so they never enter the published
measurement archive and its trends.
"""
import pytest

from src.core.models import RunStatus
from src.reporting.console import format_run
from src.testing.test_framework import AmmeterTestFramework

from tests.conftest import PROJECT_ROOT, isolated_overrides
from tests.helpers import allure, attach_json, attach_text, step

FEATURE = "Error simulation"
PROFILES = {
    # profile: (expected verdict, settings override for a compact, deterministic run)
    "flaky_network": (RunStatus.FAILED, {"timeout_rate": 0.1, "reset_rate": 0.1, "hold_s": 2}),
    "corrupted_data": (RunStatus.FAILED, {"drop_rate": 0.1, "error_rate": 0.1, "garbage_rate": 0.1, "nan_rate": 0.1}),
    "spikes": (RunStatus.FAILED, {"spike_rate": 0.2, "spike_factor": 50}),
    "outage": (RunStatus.FAILED, {"outage_after": 5, "outage_length": 5}),
    "slow_device": (RunStatus.PASSED, {"delay_ms": 20, "delay_jitter_ms": 10}),
}


@pytest.mark.sanity
@pytest.mark.parametrize("profile", PROFILES)
def test_injected_faults_are_classified_correctly(tmp_path, profile):
    expected_status, settings = PROFILES[profile]
    overrides = isolated_overrides(tmp_path / "results", count=30, frequency=20, seed=3)
    overrides["client"] = {"timeout_seconds": 0.3, "retries": 0}
    overrides["error_simulation"] = {"enabled": True, "seed": 3, "apply": {"entes": profile},
                                     "profiles": {profile: settings}}
    if allure:
        allure.dynamic.story(profile)
        allure.dynamic.title(f"Error simulation: {profile}")

    with step(f"Run ENTES through the fault proxy with profile '{profile}'"):
        with AmmeterTestFramework(str(PROJECT_ROOT / "config" / "config.yaml"), overrides=overrides,
                                  results_dir=str(tmp_path / "results")) as framework:
            run = framework.run("entes", tags=["error-simulation"])
        attach_text("Run report", format_run(run))
        attach_json("Injected faults", run.metadata["error_simulation"])

    injected = run.metadata["error_simulation"]["injected"]
    timing = run.summary["timing"]
    with step("Connection faults (timeout, reset, outage) -> connection_error slots"):
        expected = sum(injected.get(k, 0) for k in ("timeout", "reset", "outage"))
        assert timing["connection_errors"] == expected
    with step("Corrupted replies (drop, error, garbage, nan) -> protocol_error slots"):
        expected = sum(injected.get(k, 0) for k in ("drop", "error", "garbage", "nan"))
        assert timing["protocol_errors"] == expected
    with step("Spikes -> readings outside the expected range"):
        assert run.summary["range"]["out_of_range"] == injected.get("spike", 0)
    with step("Every request reached the proxy exactly once"):
        assert sum(injected.values()) == timing["slots"] - timing["missed"]
    with step(f"Verdict is {expected_status.value}"):
        assert run.status is expected_status, [f"{c.name}: {c.detail}" for c in run.checks]
    assert "error-simulation" in run.metadata["tags"] and f"faults:{profile}" in run.metadata["tags"]


def test_retries_recover_transient_connection_faults(tmp_path):
    """With one retry, most resets are absorbed: the run sees far fewer connection errors."""
    overrides = isolated_overrides(tmp_path / "results", count=30, frequency=20, seed=4)
    overrides["client"] = {"retries": 1, "retry_delay_seconds": 0}
    overrides["error_simulation"] = {"enabled": True, "seed": 4, "apply": {"entes": "resets"},
                                     "profiles": {"resets": {"reset_rate": 0.2}}}
    with AmmeterTestFramework(str(PROJECT_ROOT / "config" / "config.yaml"), overrides=overrides,
                              results_dir=str(tmp_path / "results")) as framework:
        run = framework.run("entes")
    injected = run.metadata["error_simulation"]["injected"]
    assert injected.get("reset", 0) > 0
    assert run.summary["timing"]["connection_errors"] < injected["reset"]
    attach_text("Run report", format_run(run))
