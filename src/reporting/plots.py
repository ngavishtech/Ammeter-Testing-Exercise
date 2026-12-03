"""Charts for runs, devices and trends (ANA-B1, BON-2). Optional: needs matplotlib.

Three charts, each built as small multiples (never two y-scales on one axis):

* ``plot_run``        one run: readings over time with mean and control limits, out-of-range and
                      failed slots marked; the distribution; collection timing (latency, jitter).
* ``plot_comparison`` several devices: readings relative to each device's own median (log scale,
                      because the devices differ ~2,000x in magnitude) and spread (CV %).
* ``plot_trend``      one device across archived runs: mean +- std and CV per run.

Design rules (validated palette, see DOCUMENTATION.md): color follows the device - greenlee,
entes, circutor always take categorical slots 1-3 (the slots validated for all-pairs use);
status colors are reserved for out-of-range readings and failed slots and always carry a
legend label and a distinct marker; text stays in neutral inks; the table view of every chart is
the run's samples.csv / summary.json. Static PNGs (light surface) for Allure and the archive.
"""
from __future__ import annotations

import math
import statistics
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from src.core.models import RunResult, SampleStatus

# Reference palette (validated: lightness, chroma, CVD all-pairs, normal-vision floor).
CATEGORICAL = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
DEVICE_ORDER = ["greenlee", "entes", "circutor"]
# One status color for both problem markers (out of range: X, failed slot: down-triangle), told apart
# by shape and legend label. Status-serious orange sits too close to ENTES's series orange.
STATUS_CRITICAL = "#dc3c3d"
INK, INK_2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
DPI = 110


def available() -> bool:
    try:
        import matplotlib  # noqa: F401
        return True
    except ImportError:
        return False


def device_color(name: str, known: Sequence[str] = DEVICE_ORDER) -> str:
    """Stable color per device: fixed slot by configured order, never by rank in a chart."""
    order = list(known) + [n for n in DEVICE_ORDER if n not in known]
    index = order.index(name) if name in order else len(order)
    return CATEGORICAL[index % len(CATEGORICAL)]


_FONT = None


def _font() -> str:
    """First installed UI sans - resolved once, so missing fonts never spam warnings (CI)."""
    global _FONT
    if _FONT is None:
        from matplotlib import font_manager
        installed = {f.name for f in font_manager.fontManager.ttflist}
        _FONT = next((f for f in ("Segoe UI", "Helvetica Neue", "Arial", "Liberation Sans", "DejaVu Sans")
                      if f in installed), "sans-serif")
    return _FONT


def _plain_ticks(axis) -> None:
    """Log axes: 0.1, 1, 10 instead of scientific notation."""
    from matplotlib.ticker import FuncFormatter
    axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))


def _pyplot():
    import matplotlib
    matplotlib.use("Agg")                      # headless: CI, servers, no display needed
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "font.family": _font(), "font.size": 9,
        "axes.edgecolor": AXIS, "axes.labelcolor": INK_2, "axes.titlecolor": INK,
        "axes.titlesize": 10, "axes.titleweight": "bold", "axes.titlelocation": "left",
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
        "grid.color": GRID, "grid.linewidth": 0.8, "xtick.color": INK_2, "ytick.color": INK_2,
        "legend.frameon": False, "legend.fontsize": 8, "figure.facecolor": SURFACE,
        "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    })
    return plt


def _save(fig, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=DPI, bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return path


def _label(ax, x, y, text, color=INK_2, **kwargs):
    ax.annotate(text, (x, y), xytext=(4, 3), textcoords="offset points", color=color, fontsize=8, **kwargs)


# ----------------------------------------------------------------------------- one run
def plot_run(run: RunResult, path: Path) -> Path:
    return _save(run_figure(run), path)


def run_figure(run: RunResult):
    plt = _pyplot()
    color = device_color(run.ammeter)
    unit = run.summary.get("unit", "A")
    stats, cons, rng = run.summary["statistics"], run.summary["consistency"], run.summary["range"]
    ok = [s for s in run.samples if s.ok and s.value is not None]
    failed = [s for s in run.samples if not s.ok]
    out_idx = set(rng.get("out_of_range_indexes") or [])

    fig, (ax_ts, ax_hist, ax_time) = plt.subplots(3, 1, figsize=(9, 8.2),
                                                  gridspec_kw={"height_ratios": [3, 2, 2], "hspace": 0.55})
    plan = run.metadata.get("plan", {})
    fig.suptitle(f"{run.ammeter}  ·  {run.status.value.upper()}  ·  {run.run_id}", x=0.06, ha="left",
                 fontsize=11, fontweight="bold", color=INK)
    fig.text(0.06, 0.925, f"{len(ok)}/{len(run.samples)} valid readings at "
             f"{plan.get('sampling_frequency_hz', '?')} Hz  ·  method: {run.metadata.get('spec', {}).get('method', '')}",
             fontsize=8.5, color=INK_2)

    # 1) readings over time - single series, so the title names it (no legend box for it)
    ax_ts.set_title(f"Readings over time [{unit}]")
    bad = []
    if ok:
        xs = [s.scheduled_s for s in ok]
        ys = [s.value for s in ok]
        # NaN at failed slots breaks the line: a gap is shown as a gap, never interpolated.
        ax_ts.plot([s.scheduled_s for s in run.samples],
                   [s.value if (s.ok and s.value is not None) else float("nan") for s in run.samples],
                   color=color, linewidth=2, solid_capstyle="round", zorder=3)
        if stats["mean"] is not None:
            ax_ts.axhline(stats["mean"], color=INK_2, linewidth=1, linestyle="--", zorder=2)
            _label(ax_ts, xs[-1], stats["mean"], f"mean {stats['mean']:.4g}", ha="right")
        if cons.get("control_high") is not None:
            for key, name in (("control_high", "+3σ"), ("control_low", "−3σ")):
                if cons[key] > 0 or min(ys) < 0:
                    ax_ts.axhline(cons[key], color=AXIS, linewidth=1, linestyle=":", zorder=1)
                    _label(ax_ts, xs[0], cons[key], name)
        bad = [s for s in ok if s.index in out_idx]
        if bad:
            ax_ts.scatter([s.scheduled_s for s in bad], [s.value for s in bad], marker="X", s=70,
                          color=STATUS_CRITICAL, edgecolors=SURFACE, linewidths=1.5, zorder=4,
                          label=f"out of expected range ({len(bad)})")
            expected = rng.get("expected") or []
            for bound in expected:
                ax_ts.axhline(bound, color=STATUS_CRITICAL, linewidth=0.8, linestyle="-.", zorder=1)
            if expected:   # one label: the two bounds can be pixels apart at this scale
                _label(ax_ts, xs[len(xs) // 2], expected[-1], f"expected range {expected[0]:g}-{expected[-1]:g}",
                       color=INK)
    if failed:
        ymin = ax_ts.get_ylim()[0]
        ax_ts.scatter([s.scheduled_s for s in failed], [ymin] * len(failed), marker="v", s=60,
                      color=STATUS_CRITICAL, edgecolors=SURFACE, linewidths=1.2, zorder=4, clip_on=False,
                      label=f"failed / missed slot ({len(failed)})")
    if bad or failed:
        ax_ts.legend(loc="upper right")
    ax_ts.set_xlabel("time from start [s]")

    # 2) distribution - log-spaced bins when the data spans orders of magnitude (Greenlee)
    ax_hist.set_title(f"Distribution of readings [{unit}]")
    values = [s.value for s in ok]
    if values:
        spans_decades = min(values) > 0 and max(values) / min(values) > 50
        bins = max(5, min(30, int(math.sqrt(len(values))) + 3))
        if spans_decades:
            lo, hi = math.log10(min(values)), math.log10(max(values))
            edges = [10 ** (lo + (hi - lo) * i / bins) for i in range(bins + 1)]
            ax_hist.set_xscale("log")
            _plain_ticks(ax_hist.xaxis)
        else:
            edges = bins
        counts, _, _ = ax_hist.hist(values, bins=edges, color=color, edgecolor=SURFACE, linewidth=1.5, zorder=3)
        top = max(counts) if len(counts) else 1
        ax_hist.set_ylim(0, top * 1.45)                  # headroom: labels sit above the bars
        for key, style, height in (("median", "-", 1.12), ("mean", "--", 1.30)):
            if stats[key] is not None:
                ax_hist.axvline(stats[key], color=INK, linewidth=1.2, linestyle=style, zorder=4)
                ax_hist.annotate(f"{key} {stats[key]:.4g}", (stats[key], top * height), xytext=(4, 0),
                                 textcoords="offset points", color=INK, fontsize=8, va="center",
                                 bbox={"boxstyle": "square,pad=0.15", "fc": SURFACE, "ec": "none"}, zorder=5)
        ax_hist.set_ylabel("readings")
        from matplotlib.ticker import MaxNLocator
        ax_hist.yaxis.set_major_locator(MaxNLocator(integer=True))
        if spans_decades:
            ax_hist.set_xlabel(f"{unit} (log scale - readings span {max(values) / min(values):.0f}x)")

    # 3) collection timing - two neutral series, told apart by line style and labels
    ax_time.set_title("Collection timing [ms]")
    attempted = [s for s in run.samples if s.started_s is not None]
    if attempted:
        xs = [s.scheduled_s for s in attempted]
        ax_time.plot(xs, [s.latency_ms for s in attempted], color=INK, linewidth=2, label="request latency")
        ax_time.plot(xs, [(s.started_s - s.scheduled_s) * 1000 for s in attempted], color=INK_2,
                     linewidth=2, linestyle="--", label="start jitter (late vs schedule)")
        ax_time.legend(loc="upper right")
        ax_time.set_ylim(bottom=0)
    ax_time.set_xlabel("time from start [s]")
    return fig


# ----------------------------------------------------------------------------- devices
def plot_comparison(runs: Iterable[RunResult], path: Path) -> Path:
    return _save(comparison_figure(runs), path)


def comparison_figure(runs: Iterable[RunResult]):
    plt = _pyplot()
    runs = [r for r in runs if r.values]
    names = [r.ammeter for r in runs]
    fig, (ax_rel, ax_cv) = plt.subplots(1, 2, figsize=(10, 4.2), gridspec_kw={"width_ratios": [3, 2], "wspace": 0.35})
    fig.suptitle("Devices compared on a common, scale-free basis", x=0.06, ha="left", fontsize=11,
                 fontweight="bold", color=INK)

    ax_rel.set_title("Readings ÷ each device's median (log scale)")
    data = []
    for r in runs:
        median = statistics.median(r.values)
        data.append([v / median for v in r.values] if median > 0 else [])
    box = ax_rel.boxplot(data, patch_artist=True, widths=0.5, showfliers=False,
                         medianprops={"color": INK, "linewidth": 1.5},
                         whiskerprops={"color": INK_2}, capprops={"color": INK_2})
    for patch, name in zip(box["boxes"], names):
        patch.set_facecolor(device_color(name))
        patch.set_alpha(0.35)
        patch.set_edgecolor(device_color(name))
    for i, (values, name) in enumerate(zip(data, names), start=1):
        offsets = [((k * 7919) % 100) / 100 * 0.3 - 0.15 for k in range(len(values))]   # deterministic jitter
        ax_rel.scatter([i + o for o in offsets], values, s=14, color=device_color(name),
                       edgecolors=SURFACE, linewidths=0.6, zorder=3)
    ax_rel.set_yscale("log")
    _plain_ticks(ax_rel.yaxis)
    ax_rel.axhline(1, color=INK_2, linewidth=1, linestyle="--")
    ax_rel.set_xticks(range(1, len(names) + 1), names)
    ax_rel.set_ylabel("ratio to median")

    ax_cv.set_title("Spread: coefficient of variation")
    cvs = [r.summary["statistics"]["cv_pct"] or 0 for r in runs]
    ax_cv.barh(names, cvs, color=[device_color(n) for n in names], height=0.5, zorder=3)
    for y, cv in enumerate(cvs):
        ax_cv.annotate(f"{cv:.0f}%", (cv, y), xytext=(4, 0), textcoords="offset points",
                       va="center", color=INK, fontsize=9)
    ax_cv.invert_yaxis()
    ax_cv.set_xlabel("CV [%]  (lower = more precise)")
    ax_cv.grid(axis="y", visible=False)
    ax_cv.set_xlim(0, max(cvs + [1]) * 1.25)
    return fig


# ----------------------------------------------------------------------------- trend
TREND_WIDTH_IN = 10.0
TICK_SLOT_IN = 0.6           # horizontal room one "HH:MM" tick label needs, incl. a gap (verified by test)


def run_time_ticks(entries: List[Dict], axis_width_in: float) -> tuple:
    """Positions and two-line labels for runs on a time axis that never overlap.

    Line 1 is the time (HH:MM); line 2 the date (MM-DD), shown only on the first tick and when the
    day changes. Labels are thinned by how many fit the axis width, and the newest run is always
    labelled.
    """
    n = len(entries)
    if n == 0:
        return [], []
    fit = max(2, int(axis_width_in / TICK_SLOT_IN))
    step = max(1, math.ceil(n / fit))
    picks = list(range(n - 1, -1, -step))[::-1]           # anchored on the newest run
    positions, labels, last_day = [], [], None
    for i in picks:
        stamp = entries[i].get("started_at_utc") or ""
        day, time_ = (stamp[5:10], stamp[11:16]) if len(stamp) >= 16 else ("", f"#{i + 1}")
        labels.append(time_ if day == last_day else time_ + "\n" + day)
        last_day = day
        positions.append(i + 1)
    return positions, labels


def plot_trend(entries: List[Dict], ammeter: str, path: Path, current_run_id: Optional[str] = None) -> Path:
    """``entries``: archive index entries of one device, oldest first."""
    return _save(trend_figure(entries, ammeter, current_run_id), path)


def trend_figure(entries: List[Dict], ammeter: str, current_run_id: Optional[str] = None):
    plt = _pyplot()
    color = device_color(ammeter)
    entries = [e for e in entries if e.get("mean") is not None]
    xs = list(range(1, len(entries) + 1))
    fig, (ax_mean, ax_cv) = plt.subplots(2, 1, figsize=(TREND_WIDTH_IN, 5.8), sharex=True,
                                         gridspec_kw={"hspace": 0.35})
    unit = entries[0].get("unit", "A") if entries else "A"
    fig.suptitle(f"{ammeter}  ·  measurement trend over the last {len(entries)} archived runs", x=0.06,
                 ha="left", fontsize=11, fontweight="bold", color=INK)

    ax_mean.set_title(f"Run mean ± 1 std [{unit}]")
    means = [e["mean"] for e in entries]
    stds = [e.get("std") or 0 for e in entries]
    ax_mean.fill_between(xs, [m - s for m, s in zip(means, stds)], [m + s for m, s in zip(means, stds)],
                         color=color, alpha=0.15, linewidth=0)
    ax_mean.plot(xs, means, color=color, linewidth=2, marker="o", markersize=5, zorder=3)
    failed = [(x, e) for x, e in zip(xs, entries) if e.get("status") in ("failed", "aborted")]
    if failed:
        ax_mean.scatter([x for x, _ in failed], [e["mean"] for _, e in failed], marker="X", s=70,
                        color=STATUS_CRITICAL, edgecolors=SURFACE, linewidths=1.5, zorder=4,
                        label=f"failed run ({len(failed)})")
        ax_mean.legend(loc="upper left")
    if current_run_id:
        for x, e in zip(xs, entries):
            if e["run_id"] == current_run_id:
                _label(ax_mean, x, e["mean"], "this run", color=INK)

    ax_cv.set_title("Spread per run: CV [%]")
    ax_cv.plot(xs, [e.get("cv_pct") or 0 for e in entries], color=color, linewidth=2, marker="o", markersize=5)
    ax_cv.set_ylim(bottom=0)
    axis_width_in = TREND_WIDTH_IN * (fig.subplotpars.right - fig.subplotpars.left)
    positions, labels = run_time_ticks(entries, axis_width_in)
    ax_cv.set_xticks(positions, labels)
    ax_cv.set_xlim(0.5, len(entries) + 0.5)
    ax_cv.set_xlabel("run start (UTC: time, and the date where it changes)")
    return fig


# ----------------------------------------------------------------------------- accuracy (ACC)
def plot_accuracy(report, path: Path) -> Path:
    return _save(accuracy_figure(report), path)


def accuracy_figure(report):
    """Reference-bench error per level (mean +- SD, tolerance band) and the reliability ranking."""
    plt = _pyplot()
    devices = list(report.bench)
    levels = report.settings["levels_pct_of_range"]
    tolerance = report.settings["tolerance_pct"]
    per_level = report.settings["samples_per_level"]
    fig, (ax_err, ax_score) = plt.subplots(1, 2, figsize=(11, 4.4), gridspec_kw={"width_ratios": [3, 2], "wspace": 0.4})
    fig.suptitle("Accuracy against a known reference", x=0.06, ha="left", fontsize=11, fontweight="bold", color=INK)

    ax_err.set_title("Error vs reference [% of reading], mean ± 1 SD")
    band = ax_err.axhspan(-tolerance, tolerance, color=GRID, alpha=0.6, linewidth=0, zorder=0,
                          label=f"tolerance ±{tolerance:g}%")
    ax_err.axhline(0, color=AXIS, linewidth=1)
    width = 0.12 * (max(levels) - min(levels) or 10) / max(len(devices), 1)
    for k, name in enumerate(devices):
        pairs = report.bench_pairs[name]
        means, sds = [], []
        for i in range(len(levels)):
            chunk = pairs[i * per_level:(i + 1) * per_level]
            errors = [(reading - ref) / ref * 100.0 for ref, reading in chunk]
            means.append(statistics.fmean(errors))
            sds.append(statistics.stdev(errors) if len(errors) > 1 else 0.0)
        xs = [lv + (k - (len(devices) - 1) / 2) * width for lv in levels]     # side by side, no overlap
        ax_err.errorbar(xs, means, yerr=sds, fmt="o", markersize=8, color=device_color(name), ecolor=device_color(name),
                        elinewidth=2, capsize=0, markeredgecolor=SURFACE, markeredgewidth=1.5, label=name, zorder=3)
    ax_err.set_xticks(levels, [f"{lv:g}%" for lv in levels])
    ax_err.set_xlabel("reference level (% of each device's range)")
    # Legend below the axis: inside the plot it can sit on a data point.
    ax_err.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=len(devices) + 1)

    ax_score.set_title("Reliability score (higher is better)")
    ranking = report.reliability
    names = [r["ammeter"] for r in ranking]
    scores = [r["score"] for r in ranking]
    ax_score.barh(names, scores, color=[device_color(n) for n in names], height=0.5, zorder=3)
    for y, (score, row) in enumerate(zip(scores, ranking)):
        ax_score.annotate(f"{score:.0f}  (#{row['rank']})", (score, y), xytext=(4, 0), textcoords="offset points",
                          va="center", color=INK, fontsize=9)
    ax_score.invert_yaxis()
    ax_score.set_xlim(0, 125)
    ax_score.set_xlabel("score: 100 minus weighted penalties")
    ax_score.grid(axis="y", visible=False)
    return fig


def plot_bland_altman(report, path: Path) -> Path:
    return _save(bland_altman_figure(report), path)


def bland_altman_figure(report):
    """One panel per device pair: difference vs mean of reading / reference."""
    plt = _pyplot()
    pairs = list(report.agreement)
    fig, axes = plt.subplots(1, len(pairs), figsize=(4.6 * len(pairs), 3.8), squeeze=False,
                             gridspec_kw={"wspace": 0.75})
    fig.suptitle("Agreement between devices (Bland-Altman on reading ÷ reference)", x=0.06, ha="left",
                 fontsize=11, fontweight="bold", color=INK)
    normalised = {name: [reading / ref for ref, reading in p] for name, p in report.bench_pairs.items()}
    for ax, pair in zip(axes[0], pairs):
        a, b = pair.split(" vs ")
        means = [(x + y) / 2 for x, y in zip(normalised[a], normalised[b])]
        diffs = [x - y for x, y in zip(normalised[a], normalised[b])]
        stats_ = report.agreement[pair]
        ax.set_title(f"{a} − {b}")
        ax.scatter(means, diffs, s=16, color=INK_2, edgecolors=SURFACE, linewidths=0.6, zorder=3)
        for value, label, style in ((stats_["mean_difference"], "mean", "-"),
                                    (stats_["loa_high"], "+1.96 SD", "--"), (stats_["loa_low"], "−1.96 SD", "--")):
            ax.axhline(value, color=INK, linewidth=1, linestyle=style, zorder=2)
            # Outside the plot area on the right: limit labels can never cover a data point.
            ax.annotate(label + "\n" + f"{value:+.3f}", (1.0, value), xycoords=("axes fraction", "data"), xytext=(4, 0),
                        textcoords="offset points", ha="left", va="center", color=INK, fontsize=8,
                        annotation_clip=False)
        ax.set_xlabel("mean of the two (reading ÷ reference)")
        ax.set_ylabel("difference")
    return fig
