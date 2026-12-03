"""Fault profile configuration (BON-1, BON-3)."""
import pytest

from src.emulation.faults import FaultProfile
from src.utils.config import ConfigError

FEATURE = "Error simulation"


def test_project_profiles_are_valid(project_config):
    profiles = project_config["error_simulation"]["profiles"]
    assert {"flaky_network", "corrupted_data", "spikes", "outage", "slow_device"} <= set(profiles)
    for name, raw in profiles.items():
        FaultProfile.from_config(raw, name)


def test_defaults_inject_nothing():
    profile = FaultProfile.from_config({})
    assert profile.delay_ms == 0 and profile.outage_after is None
    assert all(getattr(profile, f"{f}_rate") == 0 for f in
               ("timeout", "reset", "drop", "error", "garbage", "nan", "spike"))


@pytest.mark.parametrize("raw, message", [
    ({"drop_rate": 1.5}, r"drop_rate must be in \[0, 1\]"),
    ({"nan_rate": -0.1}, r"nan_rate must be in \[0, 1\]"),
    ({"drop_rate": 0.6, "garbage_rate": 0.6}, "add up to 1.2"),
    ({"delay_ms": -5}, "delays must be >= 0"),
    ({"hold_s": 0}, "hold_s > 0"),
    ({"outage_after": 3, "outage_length": 0}, "outage needs"),
    ({"bogus": 1}, "unknown setting"),
])
def test_invalid_profiles_are_rejected(raw, message):
    with pytest.raises(ConfigError, match=message):
        FaultProfile.from_config(raw, "p")
