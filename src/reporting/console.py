"""Human-readable reports (API-2, EVA-4). Same layout for every ammeter type.

Numbers use 6 significant digits: the devices differ by about 2,000x in magnitude, so a fixed
number of decimals would either hide CIRCUTOR's precision or pad ENTES with noise.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from src.core.models import RunResult


def num(value: Optional[float], digits: int = 6) -> str:
    return "-" if value is None else f"{value:.{digits}g}"


def pct(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.1f}%"


def format_run(run: RunResult, archive_path: Optional[str] = None) -> str:
    s, t, c = run.summary["statistics"], run.summary["timing"], run.summary["consistency"]
    plan, unit = run.metadata["plan"], run.summary.get("unit", "A")
    rate = t["success_rate"]
    lines = [
        f"=== {run.ammeter} | {run.run_id} | {run.status.value.upper()} ===",
        f"Plan        {plan['measurements_count']} readings @ {plan['sampling_frequency_hz']:g} Hz "
        f"({plan['total_duration_seconds']:g} s), overrun policy: {plan['overrun_policy']}",
        f"Collection  {t['ok']}/{t['slots']} ok ({pct(None if rate is None else rate * 100)}), "
        f"{t['connection_errors']} connection / {t['protocol_errors']} protocol errors, {t['missed']} missed",
        f"Timing      achieved {num(t['achieved_frequency_hz'], 5)} Hz | jitter p95 "
        f"{num(t['jitter_p95_ms'], 3)} ms | latency mean {num(t['latency_mean_ms'], 3)} ms",
        f"Statistics  mean {num(s['mean'])} | median {num(s['median'])} | std {num(s['std'])} | "
        f"min {num(s['min'])} | max {num(s['max'])} [{unit}]",
        f"Precision   CV {pct(s['cv_pct'])} | 95% CI [{num(s['ci95_low'])}, {num(s['ci95_high'])}] | "
        f"p05 {num(s['p05'])} | p95 {num(s['p95'])} | IQR {num(s['iqr'])} | outliers {s['outliers']}",
        f"Consistency drift {pct(c['drift_pct_of_mean'])} | half-to-half {pct(c['half_change_pct'])} | "
        f"out of control {'-' if c['out_of_control'] is None else c['out_of_control']}",
    ]
    faults = run.metadata.get("error_simulation")
    if faults:
        injected = ", ".join(f"{k} {v}" for k, v in faults["injected"].items() if k != "none") or "none"
        lines.append(f"Faults      profile '{faults['profile']}' injected: {injected} "
                     f"({faults['injected'].get('none', 0)} requests untouched)")
    for check in run.checks:
        lines.append(f"  [{'PASS' if check.passed else 'FAIL'}] {check.name}: {check.detail}")
    if archive_path:
        lines.append(f"Archived    {archive_path}")
    return "\n".join(lines)


SUMMARY_COLUMNS = [("Ammeter", 9), ("Status", 8), ("OK", 7), ("Mean", 11), ("Median", 11),
                   ("Std", 11), ("Min", 11), ("Max", 11), ("CV", 7), ("Hz", 7), ("Jit p95", 8)]


def _table(header: List[tuple], rows: List[List[str]]) -> str:
    line = "  ".join(f"{name:<{width}}" for name, width in header)
    out = [line, "-" * len(line)]
    for row in rows:
        out.append("  ".join(f"{cell:<{width}}" for cell, (_, width) in zip(row, header)))
    return "\n".join(out)


def format_summary_table(runs: Iterable[RunResult]) -> str:
    """One line per run - the cross-device view of a test session."""
    rows = []
    for run in runs:
        s, t = run.summary["statistics"], run.summary["timing"]
        rows.append([run.ammeter, run.status.value, f"{t['ok']}/{t['slots']}", num(s["mean"]),
                     num(s["median"]), num(s["std"]), num(s["min"]), num(s["max"]),
                     pct(s["cv_pct"]), num(t["achieved_frequency_hz"], 4), num(t["jitter_p95_ms"], 3)])
    return _table(SUMMARY_COLUMNS, rows)


def format_runs_list(entries: List[Dict[str, Any]]) -> str:
    header = [("Run ID", 40), ("Status", 8), ("Started (UTC)", 19), ("OK", 7), ("Mean", 11),
              ("CV", 7), ("Commit", 12)]
    rows = [[e["run_id"], e.get("status", "-"), (e.get("started_at_utc") or "-")[:19],
             f"{e.get('ok')}/{e.get('samples')}", num(e.get("mean")), pct(e.get("cv_pct")),
             e.get("git_commit") or "-"] for e in entries]
    return _table(header, rows) if rows else "No runs found."


def format_comparison(rows: List[Dict[str, Any]]) -> str:
    """Runs side by side; the first run is the baseline for the % change columns."""
    header = [("Run ID", 40), ("Status", 8), ("Mean", 11), ("dMean", 8), ("Std", 11), ("dStd", 8),
              ("CV", 7), ("Success", 8), ("Hz", 7)]
    table = []
    for r in rows:
        d = r.get("delta_pct", {})
        table.append([r["run_id"], r.get("status", "-"), num(r.get("mean")), pct(d.get("mean")),
                      num(r.get("std")), pct(d.get("std")), pct(r.get("cv_pct")),
                      pct(None if r.get("success_rate") is None else r["success_rate"] * 100),
                      num(r.get("achieved_frequency_hz"), 4)])
    return _table(header, table)


def format_samples(run: RunResult) -> str:
    """Every slot of a run: schedule vs actual start, latency, value, status."""
    def fmt(value: Optional[float], spec: str) -> str:
        return "-" if value is None else format(value, spec)

    header = [("#", 5), ("Scheduled s", 11), ("Started s", 10), ("Latency ms", 10),
              ("Value", 12), ("Status", 16), ("Error", 30)]
    rows = [[str(s.index), fmt(s.scheduled_s, ".4f"), fmt(s.started_s, ".4f"), fmt(s.latency_ms, ".3f"),
             fmt(s.value, ".6g"), s.status.value, s.error or ""] for s in run.samples]
    return _table(header, rows)


def format_accuracy(report) -> str:
    """Accuracy assessment: precision, model conformance, reference bench, agreement, ranking."""
    out = ["=== Accuracy assessment ===", "",
           "Precision on real runs (ACC-4)"]
    out.append(_table([("Ammeter", 9), ("n", 5), ("CV", 8), ("95% CI +-", 10), ("SEM", 11)],
                      [[n, str(p["n"]), pct(p["cv_pct"]), pct(p["rel_ci95_half_width_pct"]), num(p["sem"])]
                       for n, p in report.precision.items()]))
    out.append("  Note: on emulators this spread is the emulated signal itself (inputs are random by design),")
    out.append("  not instrument noise - instrument error is isolated by the reference bench below.")
    out += ["", "Conformance to each device's theoretical model (ACC-1)"]
    out.append(_table([("Ammeter", 9), ("Model mean", 11), ("Bias", 8), ("z", 7), ("Consistent", 10)],
                      [[n, num(c["model_mean"]), pct(c["bias_pct"]), num(c["z"], 3),
                        "-" if c["consistent"] is None else ("yes" if c["consistent"] else "NO")]
                       for n, c in report.conformance.items()]))
    s = report.settings
    out += ["", f"Reference bench (ACC-2): levels {s['levels_pct_of_range']} % of range, "
                f"{s['samples_per_level']} readings each, tolerance +-{s['tolerance_pct']:g} %"]
    out.append(_table([("Ammeter", 9), ("Bias", 8), ("Noise SD", 9), ("RMSE", 8), ("Worst", 8),
                       ("In tol.", 8), ("Fit gain", 9), ("Fit offset", 11)],
                      [[n, pct(b["bias_pct"]), pct(b["sd_pct"]), pct(b["rmse_pct"]), pct(b["max_abs_error_pct"]),
                        pct(b["within_tolerance_pct"]), pct(b["fitted_gain_error_pct"]), num(b["fitted_offset"], 3)]
                       for n, b in report.bench.items()]))
    out += ["", "Agreement between devices, reading / reference (Bland-Altman, ACC-1)"]
    out.append(_table([("Pair", 22), ("Mean diff", 10), ("95% limits", 22), ("Within", 7)],
                      [[pair, num(a["mean_difference"], 3), f"[{num(a['loa_low'], 3)}, {num(a['loa_high'], 3)}]",
                        pct(a["within_limits_pct"])] for pair, a in report.agreement.items()]))
    out += ["", f"Reliability ranking (ACC-3), weights {report.settings['weights']}"]
    out.append(_table([("#", 3), ("Ammeter", 9), ("Score", 7), ("Lost: accuracy", 15), ("precision", 10),
                       ("availability", 13), ("timing", 7)],
                      [[str(r["rank"]), r["ammeter"], f"{r['score']:.1f}"] +
                       [f"{r['penalty_points'][c]:.1f}" for c in ("accuracy", "precision", "availability", "timing")]
                       for r in report.reliability]))
    out.append("  Penalty points: share of 100 lost per criterion (accuracy = |bench bias|, precision = bench noise,")
    out.append("  availability = failed slots in the real run, timing = jitter p95 in the real run).")
    out += ["", f"Most reliable measurement method: {report.most_reliable}"]
    return "\n".join(out)
