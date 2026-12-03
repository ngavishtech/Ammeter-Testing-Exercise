"""Deadline-based sampler (SAM-4: precise timing and data collection).

Slot ``i`` is scheduled at ``t0 + i / f`` (absolute deadlines). Sleeping a fixed period after each
request would add the request latency to every interval and the run would drift; absolute
deadlines do not drift. Every slot is recorded with its scheduled time, actual start time and
latency, so timing precision is *measured and reported*, not assumed.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, List, Optional

from Ammeters.client import AmmeterConnectionError, AmmeterError
from src.core.models import Sample, SampleStatus
from src.devices.ammeter import Ammeter
from src.sampling.clock import Clock, MonotonicClock
from src.sampling.plan import SamplingPlan

log = logging.getLogger(__name__)


@dataclass
class SamplingResult:
    samples: List[Sample]
    started_at_utc: str
    finished_at_utc: str
    elapsed_s: float
    aborted: bool = False
    plan: Optional[SamplingPlan] = field(default=None)


class Sampler:
    def __init__(self, clock: Optional[Clock] = None):
        self.clock = clock or MonotonicClock()

    def run(self, ammeter: Ammeter, plan: SamplingPlan,
            on_sample: Optional[Callable[[Sample], None]] = None) -> SamplingResult:
        """Collect ``plan.measurements_count`` slots. Never raises for a single bad reading.

        Overrun (a request took longer than the interval): with ``skip`` the slots whose deadline
        already passed by a full interval are recorded as ``missed`` instead of being fired in a
        burst, which would distort the effective rate. ``catch_up`` reads them immediately.
        Ctrl+C stops the run and returns the partial result with ``aborted=True``.
        """
        samples: List[Sample] = []
        interval = plan.interval_s
        started_at = datetime.now(timezone.utc)
        t0 = self.clock.now()
        aborted = False
        try:
            for index in range(plan.measurements_count):
                scheduled = index * interval
                lateness = (self.clock.now() - t0) - scheduled
                if lateness < 0:
                    self.clock.sleep(-lateness)
                elif plan.overrun_policy == "skip" and lateness >= interval:
                    sample = Sample(index, scheduled, None, None, None, SampleStatus.MISSED,
                                    f"slot missed: {lateness * 1000:.1f} ms late")
                    samples.append(sample)
                    if on_sample:
                        on_sample(sample)
                    continue
                sample = self._measure(ammeter, index, scheduled, t0)
                samples.append(sample)
                if on_sample:
                    on_sample(sample)
        except KeyboardInterrupt:
            aborted = True
            log.warning("Sampling of %s aborted after %d slot(s)", ammeter.name, len(samples))
        elapsed = self.clock.now() - t0
        return SamplingResult(samples=samples, started_at_utc=started_at.isoformat(),
                              finished_at_utc=datetime.now(timezone.utc).isoformat(),
                              elapsed_s=elapsed, aborted=aborted, plan=plan)

    def _measure(self, ammeter: Ammeter, index: int, scheduled: float, t0: float) -> Sample:
        start = self.clock.now()
        value, status, error = None, SampleStatus.OK, None
        try:
            value = ammeter.read()
        except AmmeterConnectionError as exc:
            status, error = SampleStatus.CONNECTION_ERROR, str(exc)
        except AmmeterError as exc:
            status, error = SampleStatus.PROTOCOL_ERROR, str(exc)
        end = self.clock.now()
        if error:
            log.warning("%s slot %d: %s", ammeter.name, index, error)
        return Sample(index=index, scheduled_s=scheduled, started_s=start - t0,
                      latency_ms=(end - start) * 1000.0, value=value, status=status, error=error)
