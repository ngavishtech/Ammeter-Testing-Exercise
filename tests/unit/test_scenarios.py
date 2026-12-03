"""Configuration-driven scenarios: parsing, validation, overrides, outcome (BON-3)."""
import pytest

from src.core.models import RunResult, RunStatus
from src.sampling.plan import SamplingPlan
from src.testing.scenarios import Scenario, get_scenario, load_scenarios
from src.utils.config import ConfigError, deep_merge

FEATURE = "Configuration-driven scenarios"


@pytest.mark.smoke
def test_project_scenarios_are_valid(project_config):
    scenarios = load_scenarios(project_config)
    assert {"smoke", "acceptance", "resilience_corrupted_data"} <= set(scenarios)
    for scenario in scenarios.values():       # every scenario yields a valid sampling plan
        merged = deep_merge(project_config, scenario.overrides())
        SamplingPlan.from_config(merged["testing"]["sampling"])


def test_defaults():
    s = Scenario.from_config("x", {})
    assert s.ammeters is None and s.expect == (RunStatus.PASSED, RunStatus.DEGRADED) and s.ci is True
    assert s.overrides() == {} and s.run_tags == ["scenario:x"]


def test_overrides_replace_the_sampling_triad_and_merge_the_rest():
    s = Scenario.from_config("x", {"ammeters": ["entes"], "sampling": {"total_duration_seconds": 2,
                                                                      "sampling_frequency_hz": 50},
                                   "acceptance": {"max_jitter_p95_ms": 25}, "client": {"retries": 0},
                                   "faults": "spikes", "tags": ["timing"]})
    assert s.overrides() == {
        "testing": {"sampling": {"measurements_count": None, "total_duration_seconds": 2,
                                 "sampling_frequency_hz": 50},
                    "acceptance": {"max_jitter_p95_ms": 25}},
        "client": {"retries": 0},
        "error_simulation": {"enabled": True, "apply": {"entes": "spikes"}},
    }
    assert s.run_tags == ["timing", "scenario:x"]


def test_faults_on_all_ammeters():
    assert Scenario.from_config("x", {"ammeters": ["all"], "faults": "outage"}).overrides()[
        "error_simulation"]["apply"] == {"all": "outage"}


@pytest.mark.parametrize("raw, message", [
    ("nope", "expected a mapping"),
    ({"bogus": 1}, "unknown key"),
    ({"ammeters": []}, "non-empty list"),
    ({"ammeters": "entes"}, "non-empty list"),
    ({"sampling": 5}, "sampling must be a mapping"),
    ({"expect": ["broken"]}, "expect must list verdicts"),
    ({"expect": []}, "must not be empty"),
])
def test_invalid_scenarios_are_rejected(raw, message):
    with pytest.raises(ConfigError, match=message):
        Scenario.from_config("x", raw)


def test_unknown_fault_profile_or_ammeter_is_rejected():
    base = {"ammeters": {"entes": {}}, "error_simulation": {"profiles": {"spikes": {}}}}
    with pytest.raises(ConfigError, match="unknown fault profile"):
        load_scenarios({**base, "scenarios": {"x": {"faults": "nope"}}})
    with pytest.raises(ConfigError, match="unknown ammeter"):
        load_scenarios({**base, "scenarios": {"x": {"ammeters": ["fluke"]}}})
    with pytest.raises(ConfigError, match="Unknown scenario"):
        get_scenario(base, "missing")


@pytest.mark.sanity
def test_outcome_supports_negative_tests():
    def run(status):
        return RunResult("id", "entes", status, {}, {})
    negative = Scenario.from_config("neg", {"expect": ["failed"]})
    assert negative.outcome({"entes": run(RunStatus.FAILED)})[0] is True
    passed, lines = negative.outcome({"entes": run(RunStatus.PASSED)})
    assert passed is False and lines == ["entes: passed (expected failed)"]
    assert Scenario.from_config("pos", {}).outcome({"entes": run(RunStatus.DEGRADED)})[0] is True
