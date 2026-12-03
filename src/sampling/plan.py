"""Sampling plan: how many readings, how often, for how long (SAM-1..3).

The three parameters are over-determined: count = duration x frequency. Any two define the third;
all three must agree; fewer than two is an error. Resolving them in one place means the sampler,
the reports and the archive always describe the same plan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Optional

from src.utils.config import ConfigError

MAX_FREQUENCY_HZ = 1000.0       # one TCP round trip per reading (~0.3 ms) bounds the real rate
OVERRUN_POLICIES = ("skip", "catch_up")


class SamplingConfigError(ConfigError):
    """The sampling parameters are missing, invalid or inconsistent."""


@dataclass(frozen=True)
class SamplingPlan:
    measurements_count: int
    sampling_frequency_hz: float
    overrun_policy: str = "skip"

    @property
    def interval_s(self) -> float:
        return 1.0 / self.sampling_frequency_hz

    @property
    def total_duration_s(self) -> float:
        """Length of the sampling window: ``count`` slots of ``interval`` each."""
        return self.measurements_count / self.sampling_frequency_hz

    def to_dict(self) -> Dict[str, Any]:
        return {"measurements_count": self.measurements_count,
                "total_duration_seconds": round(self.total_duration_s, 9),
                "sampling_frequency_hz": self.sampling_frequency_hz,
                "interval_seconds": round(self.interval_s, 9),
                "overrun_policy": self.overrun_policy}

    @classmethod
    def resolve(cls, measurements_count: Optional[int] = None,
                total_duration_seconds: Optional[float] = None,
                sampling_frequency_hz: Optional[float] = None,
                overrun_policy: str = "skip") -> "SamplingPlan":
        count, duration, frequency = measurements_count, total_duration_seconds, sampling_frequency_hz

        if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
            raise SamplingConfigError(f"measurements_count must be an integer >= 1, got {count!r}")
        for label, value in (("total_duration_seconds", duration), ("sampling_frequency_hz", frequency)):
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                      or not math.isfinite(value) or value <= 0):
                raise SamplingConfigError(f"{label} must be a number > 0, got {value!r}")
        if overrun_policy not in OVERRUN_POLICIES:
            raise SamplingConfigError(f"overrun_policy must be one of {OVERRUN_POLICIES}, got {overrun_policy!r}")

        given = sum(v is not None for v in (count, duration, frequency))
        if given < 2:
            raise SamplingConfigError(
                "Provide at least two of measurements_count, total_duration_seconds, sampling_frequency_hz")

        if frequency is None:
            frequency = count / duration
        elif count is None:
            count = math.floor(duration * frequency + 1e-9)
            if count < 1:
                raise SamplingConfigError(
                    f"total_duration_seconds={duration} is shorter than one interval at {frequency} Hz")
        elif duration is not None and abs(count - duration * frequency) > 1:
            raise SamplingConfigError(
                f"Inconsistent sampling: {count} measurements != {duration} s x {frequency} Hz "
                f"(= {duration * frequency:g}). Provide only two of the three, or make them agree.")

        if frequency > MAX_FREQUENCY_HZ:
            raise SamplingConfigError(f"sampling_frequency_hz={frequency:g} exceeds the supported "
                                      f"maximum of {MAX_FREQUENCY_HZ:g} Hz")
        return cls(measurements_count=int(count), sampling_frequency_hz=float(frequency),
                   overrun_policy=overrun_policy)

    @classmethod
    def from_config(cls, sampling_cfg: Optional[dict]) -> "SamplingPlan":
        cfg = sampling_cfg or {}
        return cls.resolve(cfg.get("measurements_count"), cfg.get("total_duration_seconds"),
                           cfg.get("sampling_frequency_hz"), cfg.get("overrun_policy", "skip"))
