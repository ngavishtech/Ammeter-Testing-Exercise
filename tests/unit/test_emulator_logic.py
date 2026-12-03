"""Emulator measurement logic: contract, physical bounds, seeding, statistical fidelity (CON-1)."""
import math
import statistics

import pytest

from Ammeters.Circutor_Ammeter import CircutorAmmeter
from Ammeters.Entes_Ammeter import EntesAmmeter
from Ammeters.Greenlee_Ammeter import GreenleeAmmeter

FEATURE = "Emulator infrastructure"

# name: (class, README command, physical bounds, theoretical mean)
DEVICES = {
    "greenlee": (GreenleeAmmeter, b"MEASURE_GREENLEE -get_measurement", (0.01, 100.0),
                 5.5 * math.log(1000) / 99.9),
    "entes": (EntesAmmeter, b"MEASURE_ENTES -get_data", (5.0, 200.0), 0.055 * 1250),
    "circutor": (CircutorAmmeter, b"MEASURE_CIRCUTOR -get_measurement", (0.001, 0.1),
                 10 * 0.55 * 0.0055),
}


@pytest.mark.smoke
@pytest.mark.parametrize("name", DEVICES)
def test_command_matches_readme_contract(name):
    """Regression B2: CIRCUTOR used to expect an undocumented ' -current' suffix."""
    cls, command, _, _ = DEVICES[name]
    assert cls(0).get_current_command == command


@pytest.mark.sanity
@pytest.mark.parametrize("name", DEVICES)
def test_readings_stay_within_physical_bounds(name):
    cls, _, (low, high), _ = DEVICES[name]
    emulator = cls(0, seed=1)
    values = [emulator.measure_current() for _ in range(5000)]
    assert all(low <= v <= high for v in values), (min(values), max(values))


@pytest.mark.parametrize("name", DEVICES)
def test_same_seed_gives_same_sequence(name):
    cls = DEVICES[name][0]
    a, b = cls(0, seed=42), cls(0, seed=42)
    assert [a.measure_current() for _ in range(20)] == [b.measure_current() for _ in range(20)]


@pytest.mark.parametrize("name", DEVICES)
def test_instances_do_not_share_random_state(name):
    """Regression B7: instances re-seeded the global RNG and repeated each other's values."""
    cls = DEVICES[name][0]
    values = [cls(0).measure_current() for _ in range(2000)]
    assert len(set(values)) == len(values)


@pytest.mark.slow
@pytest.mark.parametrize("name", DEVICES)
def test_sample_mean_matches_theoretical_mean(name):
    """Statistical fidelity: the theoretical mean lies within a 99.9% CI of 20,000 readings."""
    cls, _, _, theory = DEVICES[name]
    emulator = cls(0, seed=2026)
    values = [emulator.measure_current() for _ in range(20000)]
    mean = statistics.fmean(values)
    half_width = 3.29 * statistics.stdev(values) / math.sqrt(len(values))
    assert abs(mean - theory) <= half_width, f"mean={mean:.5f} theory={theory:.5f} ±{half_width:.5f}"
