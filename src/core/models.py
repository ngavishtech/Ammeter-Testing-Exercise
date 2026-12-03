"""Data models shared by every layer of the framework.

One schema for every ammeter type is what makes result reporting consistent (API-2): a Greenlee
run and a CIRCUTOR run produce exactly the same structure, only the numbers differ.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from src.utils.config import ConfigError


class SampleStatus(str, Enum):
    OK = "ok"
    CONNECTION_ERROR = "connection_error"   # refused / reset / timed out
    PROTOCOL_ERROR = "protocol_error"       # answered, but not with a valid measurement
    MISSED = "missed"                       # slot skipped: the previous request overran it


class RunStatus(str, Enum):
    PASSED = "passed"        # every acceptance check passed
    DEGRADED = "degraded"    # checks passed, but some samples failed (within the allowed rate)
    FAILED = "failed"        # at least one acceptance check failed
    ABORTED = "aborted"      # interrupted by the user; partial results kept


@dataclass(frozen=True)
class AmmeterSpec:
    """Everything the framework needs to know about one device (the device contract)."""
    name: str
    host: str
    port: int
    command: str
    unit: str = "A"
    expected_range: Optional[Tuple[float, float]] = None
    method: str = ""

    @classmethod
    def from_config(cls, name: str, raw: Any) -> "AmmeterSpec":
        if not isinstance(raw, dict):
            raise ConfigError(f"Ammeter '{name}': expected a mapping, got {type(raw).__name__}")
        missing = [key for key in ("port", "command") if key not in raw]
        if missing:
            raise ConfigError(f"Ammeter '{name}': missing required key(s): {', '.join(missing)}")
        port = raw["port"]
        if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
            raise ConfigError(f"Ammeter '{name}': port must be an integer 0-65535, got {port!r}")
        command = raw["command"]
        if not isinstance(command, str) or not command.strip():
            raise ConfigError(f"Ammeter '{name}': command must be a non-empty string")
        expected_range = raw.get("expected_range")
        if expected_range is not None:
            if (not isinstance(expected_range, (list, tuple)) or len(expected_range) != 2
                    or not all(isinstance(v, (int, float)) for v in expected_range)
                    or expected_range[0] >= expected_range[1]):
                raise ConfigError(f"Ammeter '{name}': expected_range must be [min, max] with min < max")
            expected_range = (float(expected_range[0]), float(expected_range[1]))
        return cls(name=name, host=str(raw.get("host", "127.0.0.1")), port=port, command=command,
                   unit=str(raw.get("unit", "A")), expected_range=expected_range,
                   method=str(raw.get("method", "")))

    def with_port(self, port: int) -> "AmmeterSpec":
        return dataclasses.replace(self, port=port)

    def to_dict(self) -> Dict[str, Any]:
        data = dataclasses.asdict(self)
        data["expected_range"] = list(self.expected_range) if self.expected_range else None
        return data


@dataclass
class Sample:
    """One scheduled measurement slot. Times are seconds from the start of the run."""
    index: int
    scheduled_s: float
    started_s: Optional[float]
    latency_ms: Optional[float]
    value: Optional[float]
    status: SampleStatus
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status is SampleStatus.OK

    def to_dict(self) -> Dict[str, Any]:
        data = dataclasses.asdict(self)
        data["status"] = self.status.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Sample":
        def opt_float(key):
            value = data.get(key)
            return None if value in (None, "") else float(value)
        return cls(index=int(data["index"]), scheduled_s=float(data["scheduled_s"]),
                   started_s=opt_float("started_s"), latency_ms=opt_float("latency_ms"),
                   value=opt_float("value"), status=SampleStatus(data["status"]),
                   error=data.get("error") or None)


@dataclass
class CheckResult:
    """One acceptance check of a run, e.g. 'success rate >= 95%'."""
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class RunResult:
    """The complete outcome of one test run on one ammeter."""
    run_id: str
    ammeter: str
    status: RunStatus
    metadata: Dict[str, Any]
    summary: Dict[str, Any]
    checks: List[CheckResult] = field(default_factory=list)
    samples: List[Sample] = field(default_factory=list)

    @property
    def values(self) -> List[float]:
        return [s.value for s in self.samples if s.ok and s.value is not None]

    def to_dict(self, include_samples: bool = True) -> Dict[str, Any]:
        data = {
            "run_id": self.run_id,
            "ammeter": self.ammeter,
            "status": self.status.value,
            "metadata": self.metadata,
            "summary": self.summary,
            "checks": [c.to_dict() for c in self.checks],
        }
        if include_samples:
            data["samples"] = [s.to_dict() for s in self.samples]
        return data
