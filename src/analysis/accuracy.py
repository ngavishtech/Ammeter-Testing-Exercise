"""Accuracy assessment (ACC-1..4).

Why this needs care: the three emulators share no true current - their readings are independent
random draws, and their ranges do not even overlap (CIRCUTOR <= 0.1 A, ENTES >= 5 A). Accuracy
(closeness to a true value) therefore needs a known reference, and comparing devices needs errors
expressed as a percentage of that reference. Four parts:

1. Precision (ACC-4)          - from real runs: CV, relative 95% CI width, SEM.
2. Model conformance (ACC-1)  - each run's mean against the device's theoretical mean (z on SEM).
3. Reference bench (ACC-2)    - every device measures known reference levels (% of its range)
                                through a seeded error model: gain error, offset, noise. Per device:
                                bias %, noise SD %, RMSE %, worst error, share within tolerance,
                                fitted gain / offset; Bland-Altman agreement between devices on
                                reading / reference.
4. Reliability score (ACC-3)  - transparent weighted composite of accuracy, precision,
                                availability and timing, with the per-component breakdown.

The bench simulates a calibration rig to prove the *method* (tests check that it recovers the
injected errors). On real hardware the same functions take readings against a calibrated source.
"""
from __future__ import annotations

import math
import random
import statistics
from dataclasses import asdict, dataclass, field
from itertools import combinations
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.core.models import AmmeterSpec, RunResult
from src.utils.config import ConfigError

DEFAULT_WEIGHTS = {"accuracy": 0.4, "precision": 0.3, "availability": 0.2, "timing": 0.1}
# Smallest difference that is material per criterion (same units as the criterion). Without a floor,
# min-max normalisation turns a 0.2 ms jitter difference into the full timing penalty.
DEFAULT_FLOORS = {"accuracy": 0.5, "precision": 0.5, "availability": 1.0, "timing": 5.0}


# ----------------------------------------------------------------------------- error model / bench
@dataclass(frozen=True)
class ErrorModel:
    """reading = I_ref * (1 + gain_error_pct/100) + offset + N(0, (noise_pct/100 * I_ref)^2)"""
    gain_error_pct: float = 0.0
    offset: float = 0.0
    noise_pct: float = 0.0

    @classmethod
    def from_config(cls, name: str, raw: Optional[Dict[str, Any]]) -> "ErrorModel":
        raw = dict(raw or {})
        unknown = sorted(set(raw) - {"gain_error_pct", "offset", "noise_pct"})
        if unknown:
            raise ConfigError(f"accuracy.reference.devices.{name}: unknown key(s) {', '.join(unknown)}")
        model = cls(**{k: float(v) for k, v in raw.items()})
        if model.noise_pct < 0:
            raise ConfigError(f"accuracy.reference.devices.{name}: noise_pct must be >= 0")
        return model

    def reading(self, reference: float, rng: random.Random) -> float:
        noise = rng.gauss(0.0, self.noise_pct / 100.0 * reference) if self.noise_pct else 0.0
        return reference * (1 + self.gain_error_pct / 100.0) + self.offset + noise


def reference_levels(spec: AmmeterSpec, levels_pct: Sequence[float]) -> List[float]:
    """Reference currents at given % of the device's expected range."""
    if not spec.expected_range:
        raise ConfigError(f"Ammeter '{spec.name}' needs expected_range for the reference bench")
    low, high = spec.expected_range
    for pct in levels_pct:
        if not 0 < pct < 100:
            raise ConfigError(f"accuracy.reference.levels_pct_of_range must be in (0, 100), got {pct}")
    return [low + (high - low) * pct / 100.0 for pct in levels_pct]


def run_bench(specs: Dict[str, AmmeterSpec], models: Dict[str, ErrorModel], levels_pct: Sequence[float],
              samples_per_level: int, seed: Optional[int] = None) -> Dict[str, List[Tuple[float, float]]]:
    """{device: [(reference, reading), ...]} - sample k at each level is time-aligned across devices."""
    rng = random.Random(seed)
    pairs: Dict[str, List[Tuple[float, float]]] = {name: [] for name in models}
    for level_index, pct in enumerate(levels_pct):
        for _ in range(samples_per_level):
            for name, model in models.items():
                reference = reference_levels(specs[name], [pct])[0]
                pairs[name].append((reference, model.reading(reference, rng)))
    return pairs


# ----------------------------------------------------------------------------- statistics
def error_stats(pairs: Sequence[Tuple[float, float]], tolerance_pct: float) -> Dict[str, float]:
    """Errors in % of the reference, plus a least-squares fit reading = gain * reference + offset."""
    errors = [(reading - ref) / ref * 100.0 for ref, reading in pairs]
    refs = [ref for ref, _ in pairs]
    readings = [reading for _, reading in pairs]
    gain, offset = linear_fit(refs, readings)
    return {
        "n": len(errors),
        "bias_pct": statistics.fmean(errors),
        "sd_pct": statistics.stdev(errors) if len(errors) > 1 else 0.0,
        "rmse_pct": math.sqrt(statistics.fmean(e * e for e in errors)),
        "max_abs_error_pct": max(abs(e) for e in errors),
        "within_tolerance_pct": sum(abs(e) <= tolerance_pct for e in errors) / len(errors) * 100.0,
        "fitted_gain_error_pct": (gain - 1.0) * 100.0,
        "fitted_offset": offset,
    }


def linear_fit(xs: Sequence[float], ys: Sequence[float]) -> Tuple[float, float]:
    """Ordinary least squares: returns (slope, intercept)."""
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 1.0, my - mx
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return slope, my - slope * mx


def bland_altman(a: Sequence[float], b: Sequence[float]) -> Dict[str, float]:
    """Agreement of two methods measuring the same thing: mean difference and 95% limits."""
    if len(a) != len(b) or len(a) < 2:
        raise ValueError("Bland-Altman needs two equally long series of at least 2 values")
    diffs = [x - y for x, y in zip(a, b)]
    mean_diff, sd = statistics.fmean(diffs), statistics.stdev(diffs)
    low, high = mean_diff - 1.96 * sd, mean_diff + 1.96 * sd
    return {"mean_difference": mean_diff, "sd_difference": sd, "loa_low": low, "loa_high": high,
            "within_limits_pct": sum(low <= d <= high for d in diffs) / len(diffs) * 100.0}


def model_conformance(run: RunResult, model_mean: Optional[float]) -> Dict[str, Optional[float]]:
    stats = run.summary["statistics"]
    if model_mean is None or stats["mean"] is None or not stats["sem"]:
        return {"model_mean": model_mean, "bias_pct": None, "z": None, "consistent": None}
    z = (stats["mean"] - model_mean) / stats["sem"]
    return {"model_mean": model_mean, "bias_pct": (stats["mean"] - model_mean) / model_mean * 100.0,
            "z": z, "consistent": abs(z) <= 1.96}


def precision(run: RunResult) -> Dict[str, Optional[float]]:
    stats = run.summary["statistics"]
    rel_ci = None
    if stats["ci95_high"] is not None and stats["mean"]:
        rel_ci = (stats["ci95_high"] - stats["ci95_low"]) / 2 / abs(stats["mean"]) * 100.0
    return {"cv_pct": stats["cv_pct"], "rel_ci95_half_width_pct": rel_ci, "sem": stats["sem"], "n": stats["count"]}


def reliability_scores(components: Dict[str, Dict[str, float]], weights: Dict[str, float],
                       floors: Optional[Dict[str, float]] = None) -> List[Dict[str, Any]]:
    """components: {device: {criterion: value, lower is better}}. Score 0-100, higher = more reliable.

    Each criterion is normalised across devices: best device 0, worst device 1 - but the spread is
    never taken as smaller than the criterion's materiality floor, so immaterial differences cost
    proportionally little. The breakdown shows how much each criterion cost each device.
    """
    floors = {**DEFAULT_FLOORS, **(floors or {})}
    total = sum(weights.values())
    if total <= 0:
        raise ConfigError("accuracy.reliability_weights must add up to more than 0")
    criteria = list(weights)
    norm: Dict[str, Dict[str, float]] = {d: {} for d in components}
    for criterion in criteria:
        values = {d: c[criterion] for d, c in components.items()}
        low, high = min(values.values()), max(values.values())
        for device, value in values.items():
            spread = max(high - low, floors.get(criterion, 0.0))
            norm[device][criterion] = 0.0 if spread == 0 else (value - low) / spread
    ranking = []
    for device in components:
        penalty = {c: weights[c] / total * norm[device][c] * 100.0 for c in criteria}
        ranking.append({"ammeter": device, "score": 100.0 - sum(penalty.values()),
                        "penalty_points": penalty, "inputs": components[device]})
    ranking.sort(key=lambda r: (-r["score"], r["ammeter"]))
    for position, row in enumerate(ranking, start=1):
        row["rank"] = position
    return ranking


# ----------------------------------------------------------------------------- assessment
@dataclass
class AccuracyReport:
    precision: Dict[str, Dict[str, Optional[float]]]
    conformance: Dict[str, Dict[str, Optional[float]]]
    bench: Dict[str, Dict[str, float]]
    bench_pairs: Dict[str, List[Tuple[float, float]]]
    agreement: Dict[str, Dict[str, float]]
    reliability: List[Dict[str, Any]]
    settings: Dict[str, Any] = field(default_factory=dict)
    run_ids: Dict[str, str] = field(default_factory=dict)

    @property
    def most_reliable(self) -> str:
        return self.reliability[0]["ammeter"]

    def to_dict(self, include_pairs: bool = False) -> Dict[str, Any]:
        data = asdict(self)
        if not include_pairs:
            data.pop("bench_pairs")
        data["most_reliable"] = self.most_reliable
        return data


def assess(runs: Dict[str, RunResult], specs: Dict[str, AmmeterSpec], accuracy_cfg: Optional[dict]) -> AccuracyReport:
    """Combine real runs (precision, conformance, availability, timing) with the reference bench."""
    cfg = accuracy_cfg or {}
    ref_cfg = cfg.get("reference") or {}
    levels = list(ref_cfg.get("levels_pct_of_range") or [10, 50, 90])
    per_level = int(ref_cfg.get("samples_per_level", 20))
    tolerance = float(ref_cfg.get("tolerance_pct", 2.0))
    if per_level < 2:
        raise ConfigError("accuracy.reference.samples_per_level must be >= 2")
    models = {name: ErrorModel.from_config(name, (ref_cfg.get("devices") or {}).get(name)) for name in runs}
    weights = {**DEFAULT_WEIGHTS, **(cfg.get("reliability_weights") or {})}
    model_means = cfg.get("model_means") or {}

    pairs = run_bench(specs, models, levels, per_level, ref_cfg.get("seed"))
    bench = {name: {**error_stats(p, tolerance), "model": asdict(models[name])} for name, p in pairs.items()}
    normalised = {name: [reading / ref for ref, reading in p] for name, p in pairs.items()}
    agreement = {f"{a} vs {b}": bland_altman(normalised[a], normalised[b])
                 for a, b in combinations(list(pairs), 2)}

    components = {}
    for name, run in runs.items():
        timing = run.summary["timing"]
        components[name] = {
            "accuracy": abs(bench[name]["bias_pct"]),
            "precision": bench[name]["sd_pct"],
            "availability": 100.0 - (timing["success_rate"] or 0.0) * 100.0,
            "timing": timing["jitter_p95_ms"] or 0.0,
        }
    return AccuracyReport(
        precision={name: precision(run) for name, run in runs.items()},
        conformance={name: model_conformance(run, model_means.get(name)) for name, run in runs.items()},
        bench=bench, bench_pairs=pairs, agreement=agreement,
        reliability=reliability_scores(components, weights, cfg.get("materiality_floors")),
        settings={"levels_pct_of_range": levels, "samples_per_level": per_level, "tolerance_pct": tolerance,
                  "seed": ref_cfg.get("seed"), "weights": weights,
                  "materiality_floors": {**DEFAULT_FLOORS, **(cfg.get("materiality_floors") or {})}},
        run_ids={name: run.run_id for name, run in runs.items()})
