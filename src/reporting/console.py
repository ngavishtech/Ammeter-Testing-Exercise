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
