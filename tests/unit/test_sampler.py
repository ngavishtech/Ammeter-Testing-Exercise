"""Deadline-based sampler with a fake clock: deterministic timing in zero real time (SAM-1..4)."""
import pytest

from src.core.models import SampleStatus
from src.sampling.plan import SamplingPlan
from src.sampling.sampler import Sampler

from tests.helpers import FakeAmmeter, connection_error, protocol_error

FEATURE = "Measurement sampling"


@pytest.mark.smoke
def test_collects_exactly_n_samples_on_absolute_deadlines(fake_clock):
    ammeter = FakeAmmeter([1.0, 2.0, 3.0], clock=fake_clock, cost_s=0.002)
    result = Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(10, None, 10))
    assert [s.index for s in result.samples] == list(range(10))
    assert [s.scheduled_s for s in result.samples] == pytest.approx([i * 0.1 for i in range(10)])
    assert [s.started_s for s in result.samples] == pytest.approx([i * 0.1 for i in range(10)])
    assert all(s.latency_ms == pytest.approx(2.0) for s in result.samples)
    assert [s.value for s in result.samples[:3]] == [1.0, 2.0, 3.0]
    assert result.aborted is False


@pytest.mark.sanity
def test_no_cumulative_drift_when_requests_take_time(fake_clock):
    """Request latency must not push later slots: deadlines are absolute, not relative."""
    ammeter = FakeAmmeter([1.0], clock=fake_clock, cost_s=0.03)        # 30 ms per request
    result = Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(1000, None, 20))
    last = result.samples[-1]
    assert last.started_s == pytest.approx(999 * 0.05)
    assert result.elapsed_s == pytest.approx(999 * 0.05 + 0.03)


def test_sleeps_only_the_remaining_time_of_each_slot(fake_clock):
    ammeter = FakeAmmeter([1.0], clock=fake_clock, cost_s=0.03)
    Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(4, None, 10))
    assert fake_clock.sleeps == pytest.approx([0.07, 0.07, 0.07])


@pytest.mark.sanity
def test_failed_readings_are_recorded_and_sampling_continues(fake_clock):
    ammeter = FakeAmmeter([1.0, connection_error("refused"), protocol_error("garbage"), 4.0],
                          clock=fake_clock)
    samples = Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(4, None, 100)).samples
    assert [s.status for s in samples] == [SampleStatus.OK, SampleStatus.CONNECTION_ERROR,
                                           SampleStatus.PROTOCOL_ERROR, SampleStatus.OK]
    assert samples[1].value is None and "refused" in samples[1].error
    assert samples[2].error == "garbage"


def test_overrun_with_skip_policy_records_missed_slots_without_bursting(fake_clock):
    """230 ms requests at 10 Hz: a slot a full interval late is missed; a slot that is only
    partly late is still read (its lateness shows up as jitter). Nothing is fired in a burst."""
    ammeter = FakeAmmeter([1.0], clock=fake_clock, cost_s=0.23)
    samples = Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(6, None, 10)).samples
    assert [s.status.value for s in samples] == ["ok", "missed", "ok", "missed", "ok", "missed"]
    assert [s.started_s for s in samples if s.ok] == pytest.approx([0.0, 0.23, 0.46])
    assert "late" in samples[1].error
    assert ammeter.calls == 3


def test_overrun_with_catch_up_policy_reads_every_slot(fake_clock):
    ammeter = FakeAmmeter([1.0], clock=fake_clock, cost_s=0.25)
    plan = SamplingPlan.resolve(4, None, 10, overrun_policy="catch_up")
    samples = Sampler(fake_clock).run(ammeter, plan).samples
    assert all(s.ok for s in samples)
    assert [s.started_s for s in samples] == pytest.approx([0.0, 0.25, 0.5, 0.75])


def test_ctrl_c_returns_partial_results_marked_aborted(fake_clock):
    ammeter = FakeAmmeter([1.0, 2.0, KeyboardInterrupt()], clock=fake_clock)
    result = Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(10, None, 10))
    assert result.aborted is True
    assert [s.value for s in result.samples] == [1.0, 2.0]


def test_on_sample_callback_sees_every_slot(fake_clock):
    seen = []
    ammeter = FakeAmmeter([1.0], clock=fake_clock, cost_s=0.25)
    Sampler(fake_clock).run(ammeter, SamplingPlan.resolve(3, None, 10), on_sample=seen.append)
    assert [s.index for s in seen] == [0, 1, 2]


def test_result_carries_plan_and_utc_timestamps(fake_clock):
    plan = SamplingPlan.resolve(2, None, 10)
    result = Sampler(fake_clock).run(FakeAmmeter([1.0], clock=fake_clock), plan)
    assert result.plan == plan
    assert result.started_at_utc.endswith("+00:00") and result.finished_at_utc >= result.started_at_utc
