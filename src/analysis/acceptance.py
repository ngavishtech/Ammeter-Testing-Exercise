"""Turns a sampling result into a summary and a verdict (passed / degraded / failed / aborted).

The checks are configurable (``testing.acceptance`` in config.yaml), so the same framework can be
strict in a lab and lenient on a noisy CI runner without code changes.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.analysis.statistics import consistency, describe, timing
from src.core.models import AmmeterSpec, CheckResult, RunStatus, Sample
from src.sampling.sampler import SamplingResult

DEFAULT_ACCEPTANCE = {
    "min_success_rate": 0.95,
    "min_valid_samples": 2,
    "require_values_in_expected_range": True,
    "max_frequency_error_pct": None,     # e.g. 5   -> fail if achieved rate is off by more than 5%
    "max_jitter_p95_ms": None,           # e.g. 25  -> fail if 95% of slots don't start within 25 ms
}


def summarize(spec: AmmeterSpec, result: SamplingResult, control_sigma: float = 3.0) -> Dict[str, Any]:
    values = [s.value for s in result.samples if s.ok and s.value is not None]
    out_of_range = _out_of_range(spec, result.samples)
    return {
        "unit": spec.unit,
        "statistics": describe(values),
        "timing": timing(result.samples, result.plan.sampling_frequency_hz, result.elapsed_s),
        "consistency": consistency(values, sigma=control_sigma),
        "range": {"expected": list(spec.expected_range) if spec.expected_range else None,
                  "out_of_range": len(out_of_range),
                  "out_of_range_indexes": out_of_range[:20]},
    }


def evaluate(summary: Dict[str, Any], aborted: bool = False,
             acceptance: Optional[Dict[str, Any]] = None) -> Tuple[RunStatus, List[CheckResult]]:
    rules = {**DEFAULT_ACCEPTANCE, **(acceptance or {})}
    stats, tim, rng = summary["statistics"], summary["timing"], summary["range"]
    checks: List[CheckResult] = []

    rate = tim["success_rate"] or 0.0
    checks.append(CheckResult("success_rate", rate >= rules["min_success_rate"],
                              f"{rate:.1%} of {tim['slots']} slots OK (min {rules['min_success_rate']:.0%}); "
                              f"{tim['connection_errors']} connection, {tim['protocol_errors']} protocol, "
                              f"{tim['missed']} missed"))
    checks.append(CheckResult("min_valid_samples", stats["count"] >= rules["min_valid_samples"],
                              f"{stats['count']} valid readings (min {rules['min_valid_samples']})"))
    if rules["require_values_in_expected_range"] and rng["expected"]:
        checks.append(CheckResult("values_in_expected_range", rng["out_of_range"] == 0,
                                  f"{rng['out_of_range']} reading(s) outside {rng['expected']}"))
    if rules["max_frequency_error_pct"] is not None:
        error = tim["frequency_error_pct"]
        checks.append(CheckResult("frequency_error", error is not None and error <= rules["max_frequency_error_pct"],
                                  f"achieved rate off by {_fmt(error)}% (max {rules['max_frequency_error_pct']}%)"))
    if rules["max_jitter_p95_ms"] is not None:
        jitter = tim["jitter_p95_ms"]
        checks.append(CheckResult("jitter_p95", jitter is not None and jitter <= rules["max_jitter_p95_ms"],
                                  f"jitter p95 {_fmt(jitter)} ms (max {rules['max_jitter_p95_ms']} ms)"))

    if aborted:
        status = RunStatus.ABORTED
    elif not all(c.passed for c in checks):
        status = RunStatus.FAILED
    elif rate < 1.0:
        status = RunStatus.DEGRADED
    else:
        status = RunStatus.PASSED
    return status, checks


def _out_of_range(spec: AmmeterSpec, samples: List[Sample]) -> List[int]:
    if not spec.expected_range:
        return []
    low, high = spec.expected_range
    return [s.index for s in samples if s.ok and s.value is not None and not low <= s.value <= high]


def _fmt(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:.2f}"
