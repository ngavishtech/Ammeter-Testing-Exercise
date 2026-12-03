"""Configuration-driven testing (BON-3): named test scenarios defined in config.yaml.

A scenario is a complete, reviewable test definition - no code:

    scenarios:
      resilience_corrupted_data:
        description: "Corrupted replies must fail the run"
        ammeters: [entes]
        sampling: {measurements_count: 30, sampling_frequency_hz: 10}
        acceptance: {min_success_rate: 0.95}
        client: {retries: 0}
        faults: corrupted_data            # a profile from error_simulation.profiles
        tags: [resilience]
        expect: [failed]                  # verdicts that mean "scenario passed" (negative test)
        ci: true                          # run as a device test in CI

``expect`` makes negative testing explicit: a scenario that injects corrupted data passes only if
the framework *detects* it and fails the run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from src.core.models import RunResult, RunStatus
from src.utils.config import ConfigError

SCENARIO_KEYS = {"description", "ammeters", "sampling", "acceptance", "client", "faults", "tags",
                 "expect", "ci"}
DEFAULT_EXPECT = (RunStatus.PASSED, RunStatus.DEGRADED)


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str = ""
    ammeters: Optional[Tuple[str, ...]] = None          # None = every configured ammeter
    sampling: Optional[Dict[str, Any]] = None
    acceptance: Dict[str, Any] = field(default_factory=dict)
    client: Dict[str, Any] = field(default_factory=dict)
    faults: Optional[str] = None
    tags: Tuple[str, ...] = ()
    expect: Tuple[RunStatus, ...] = DEFAULT_EXPECT
    ci: bool = True

    @classmethod
    def from_config(cls, name: str, raw: Any) -> "Scenario":
        if not isinstance(raw, dict):
            raise ConfigError(f"Scenario '{name}': expected a mapping")
        unknown = sorted(set(raw) - SCENARIO_KEYS)
        if unknown:
            raise ConfigError(f"Scenario '{name}': unknown key(s) {', '.join(unknown)} "
                              f"(allowed: {', '.join(sorted(SCENARIO_KEYS))})")
        ammeters = raw.get("ammeters")
        if ammeters is not None:
            if not isinstance(ammeters, list) or not ammeters:
                raise ConfigError(f"Scenario '{name}': ammeters must be a non-empty list")
            ammeters = None if "all" in ammeters else tuple(ammeters)
        sampling = raw.get("sampling")
        if sampling is not None and not isinstance(sampling, dict):
            raise ConfigError(f"Scenario '{name}': sampling must be a mapping")
        try:
            expect = tuple(RunStatus(v) for v in raw.get("expect", [s.value for s in DEFAULT_EXPECT]))
        except ValueError as exc:
            raise ConfigError(f"Scenario '{name}': expect must list verdicts from "
                              f"{[s.value for s in RunStatus]}") from exc
        if not expect:
            raise ConfigError(f"Scenario '{name}': expect must not be empty")
        return cls(name=name, description=str(raw.get("description", "")), ammeters=ammeters,
                   sampling=sampling, acceptance=dict(raw.get("acceptance") or {}),
                   client=dict(raw.get("client") or {}), faults=raw.get("faults"),
                   tags=tuple(raw.get("tags") or ()), expect=expect, ci=bool(raw.get("ci", True)))

    def overrides(self) -> Dict[str, Any]:
        """Config overrides that turn the base configuration into this scenario."""
        overrides: Dict[str, Any] = {}
        testing: Dict[str, Any] = {}
        if self.sampling is not None:
            # A scenario's plan replaces the whole triad, so it never conflicts with the base plan.
            testing["sampling"] = {"measurements_count": None, "total_duration_seconds": None,
                                   "sampling_frequency_hz": None, **self.sampling}
        if self.acceptance:
            testing["acceptance"] = self.acceptance
        if testing:
            overrides["testing"] = testing
        if self.client:
            overrides["client"] = self.client
        if self.faults:
            targets = list(self.ammeters) if self.ammeters else ["all"]
            overrides["error_simulation"] = {"enabled": True, "apply": {t: self.faults for t in targets}}
        return overrides

    @property
    def run_tags(self) -> List[str]:
        return [*self.tags, f"scenario:{self.name}"]

    def outcome(self, runs: Dict[str, RunResult]) -> Tuple[bool, List[str]]:
        """Did every run end with an expected verdict? Returns (passed, explanation lines)."""
        expected = "/".join(s.value for s in self.expect)
        lines = [f"{name}: {run.status.value} (expected {expected})" for name, run in runs.items()]
        return all(run.status in self.expect for run in runs.values()), lines


def load_scenarios(config: dict) -> Dict[str, Scenario]:
    raw = config.get("scenarios") or {}
    if not isinstance(raw, dict):
        raise ConfigError("'scenarios' must be a mapping of name -> scenario")
    scenarios = {name: Scenario.from_config(name, value) for name, value in raw.items()}
    profiles = set(((config.get("error_simulation") or {}).get("profiles") or {}))
    known_ammeters = set(config.get("ammeters") or {})
    for scenario in scenarios.values():
        if scenario.faults and scenario.faults not in profiles:
            raise ConfigError(f"Scenario '{scenario.name}': unknown fault profile '{scenario.faults}'")
        missing = sorted(set(scenario.ammeters or ()) - known_ammeters)
        if missing:
            raise ConfigError(f"Scenario '{scenario.name}': unknown ammeter(s) {', '.join(missing)}")
    return scenarios


def get_scenario(config: dict, name: str) -> Scenario:
    scenarios = load_scenarios(config)
    if name not in scenarios:
        raise ConfigError(f"Unknown scenario '{name}' (defined: {', '.join(scenarios) or 'none'})")
    return scenarios[name]
