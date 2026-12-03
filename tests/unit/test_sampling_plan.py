"""Sampling plan resolution: count / duration / frequency (SAM-1..3)."""
import pytest

from src.sampling.plan import SamplingConfigError, SamplingPlan

FEATURE = "Measurement sampling"


@pytest.mark.smoke
@pytest.mark.parametrize("count, duration, frequency, expected", [
    (50, None, 10, (50, 10.0, 5.0)),        # count + frequency -> duration
    (None, 5, 10, (50, 10.0, 5.0)),         # duration + frequency -> count
    (50, 5, None, (50, 10.0, 5.0)),         # count + duration -> frequency
    (50, 5, 10, (50, 10.0, 5.0)),           # all three, consistent
    (51, 5, 10, (51, 10.0, 5.1)),           # within +-1 sample tolerance
    (None, 0.25, 10, (2, 10.0, 0.2)),       # floor: partial slot is not sampled
    (1, None, 0.5, (1, 0.5, 2.0)),          # sub-Hz frequency
])
def test_two_of_three_parameters_define_the_plan(count, duration, frequency, expected):
    plan = SamplingPlan.resolve(count, duration, frequency)
    assert (plan.measurements_count, plan.sampling_frequency_hz,
            pytest.approx(plan.total_duration_s)) == expected
    assert plan.interval_s == pytest.approx(1 / plan.sampling_frequency_hz)


@pytest.mark.sanity
def test_inconsistent_parameters_are_rejected():
    with pytest.raises(SamplingConfigError, match="Inconsistent sampling"):
        SamplingPlan.resolve(100, 5, 10)


@pytest.mark.parametrize("args", [(None, None, None), (10, None, None), (None, 5, None), (None, None, 10)])
def test_fewer_than_two_parameters_are_rejected(args):
    with pytest.raises(SamplingConfigError, match="at least two"):
        SamplingPlan.resolve(*args)


@pytest.mark.parametrize("kwargs, message", [
    ({"measurements_count": 0, "sampling_frequency_hz": 1}, "measurements_count"),
    ({"measurements_count": 2.5, "sampling_frequency_hz": 1}, "measurements_count"),
    ({"measurements_count": True, "sampling_frequency_hz": 1}, "measurements_count"),
    ({"measurements_count": 5, "sampling_frequency_hz": 0}, "sampling_frequency_hz"),
    ({"measurements_count": 5, "sampling_frequency_hz": -1}, "sampling_frequency_hz"),
    ({"measurements_count": 5, "sampling_frequency_hz": float("nan")}, "sampling_frequency_hz"),
    ({"measurements_count": 5, "total_duration_seconds": "5"}, "total_duration_seconds"),
    ({"total_duration_seconds": 0.05, "sampling_frequency_hz": 10}, "shorter than one interval"),
    ({"measurements_count": 5, "sampling_frequency_hz": 5000}, "exceeds the supported maximum"),
    ({"measurements_count": 5, "sampling_frequency_hz": 1, "overrun_policy": "burst"}, "overrun_policy"),
])
def test_invalid_values_are_rejected(kwargs, message):
    with pytest.raises(SamplingConfigError, match=message):
        SamplingPlan.resolve(**kwargs)


def test_from_config_reads_yaml_section():
    plan = SamplingPlan.from_config({"measurements_count": 20, "total_duration_seconds": None,
                                     "sampling_frequency_hz": 10, "overrun_policy": "catch_up"})
    assert (plan.measurements_count, plan.sampling_frequency_hz, plan.overrun_policy) == (20, 10.0, "catch_up")


def test_project_config_has_a_valid_plan(project_config):
    SamplingPlan.from_config(project_config["testing"]["sampling"])


def test_to_dict_reports_all_three_parameters():
    assert SamplingPlan.resolve(20, None, 10).to_dict() == {
        "measurements_count": 20, "total_duration_seconds": 2.0, "sampling_frequency_hz": 10.0,
        "interval_seconds": 0.1, "overrun_policy": "skip"}
