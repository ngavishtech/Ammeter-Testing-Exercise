"""Charts (ANA-B1, BON-2): every chart renders, handles failures and edge cases, colors are stable."""
import pytest

from src.core.models import AmmeterSpec, RunResult, Sample, SampleStatus
from src.analysis.acceptance import evaluate, summarize
from src.reporting import plots
from src.sampling.plan import SamplingPlan
from src.sampling.sampler import SamplingResult

FEATURE = "Visualization"
pytestmark = pytest.mark.skipif(not plots.available(), reason="matplotlib not installed")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def make_run(name, values, expected_range=(0.0, 1000.0)):
    spec = AmmeterSpec(name, "127.0.0.1", 0, "C", expected_range=expected_range, method="test")
    samples = []
    for i, v in enumerate(values):
        if v is None:
            samples.append(Sample(i, i * 0.1, None, None, None, SampleStatus.MISSED, "missed"))
        else:
            samples.append(Sample(i, i * 0.1, i * 0.1 + 0.001, 0.5, v, SampleStatus.OK))
    plan = SamplingPlan.resolve(len(values), None, 10)
    summary = summarize(spec, SamplingResult(samples, "t0", "t1", 1.0, False, plan))
    status, checks = evaluate(summary)
    return RunResult(f"RUN_{name}", name, status, {"plan": plan.to_dict(), "spec": spec.to_dict()},
                     summary, checks, samples)


def is_png(path):
    return path.exists() and path.read_bytes()[:8] == PNG_MAGIC and path.stat().st_size > 5000


@pytest.mark.smoke
def test_run_chart_renders(tmp_path):
    assert is_png(plots.plot_run(make_run("entes", [50.0, 60.0, 55.0, 70.0, 65.0]), tmp_path / "run.png"))


@pytest.mark.sanity
def test_run_chart_marks_failed_slots_and_out_of_range_readings(tmp_path):
    run = make_run("entes", [50.0, None, 5000.0, 60.0, None, 55.0], expected_range=(5.0, 200.0))
    assert run.summary["range"]["out_of_range"] == 1
    assert is_png(plots.plot_run(run, tmp_path / "run.png"))


@pytest.mark.parametrize("values", [
    [0.02, 0.05, 0.1, 0.2, 2.5, 0.08],      # spans decades -> log-spaced histogram (Greenlee-like)
    [3.0],                                   # one reading: no std, no control limits
    [None, None],                            # no valid reading at all
    [1.0, 1.0, 1.0, 1.0],                    # zero spread
])
def test_run_chart_edge_cases(tmp_path, values):
    assert is_png(plots.plot_run(make_run("greenlee", values), tmp_path / "run.png"))


def test_comparison_and_trend_render(tmp_path):
    runs = [make_run("greenlee", [0.1, 0.3, 0.05, 1.2]), make_run("entes", [40.0, 70.0, 90.0, 55.0]),
            make_run("circutor", [0.02, 0.03, 0.025, 0.04])]
    assert is_png(plots.plot_comparison(runs, tmp_path / "comparison.png"))
    history = [{"run_id": f"R{i}", "mean": 60 + i, "std": 30, "cv_pct": 50 + i, "status": s,
                "started_at_utc": f"2026-12-0{i + 1}T10:00:00+00:00", "unit": "A"}
               for i, s in enumerate(["passed", "failed", "passed"])]
    assert is_png(plots.plot_trend(history, "entes", tmp_path / "trend.png", current_run_id="R2"))


def test_color_follows_the_device_not_its_position():
    assert plots.device_color("greenlee") == "#257de0"
    assert plots.device_color("entes") == "#f47230"
    assert plots.device_color("circutor") == "#00b894"
    assert plots.device_color("entes", known=["entes"]) == plots.device_color("entes", known=["entes"])
    assert plots.device_color("fluke") not in {plots.device_color(n) for n in plots.DEVICE_ORDER}


def test_framework_skips_charts_when_matplotlib_is_missing(tmp_path, monkeypatch):
    from src.testing.test_framework import AmmeterTestFramework
    from tests.conftest import PROJECT_ROOT, isolated_overrides

    monkeypatch.setattr(plots, "available", lambda: False)
    overrides = isolated_overrides(tmp_path / "results", count=3)
    overrides["analysis"] = {"visualization": {"enabled": True}}
    with AmmeterTestFramework(str(PROJECT_ROOT / "config" / "config.yaml"), overrides=overrides,
                              results_dir=str(tmp_path / "results")) as fw:
        run = fw.run("entes")
    assert run.metadata["plots"] == []
    assert not (fw.store.run_dir(run.run_id) / "plots").exists()


def test_framework_writes_the_run_chart_into_the_archive(tmp_path):
    from src.testing.test_framework import AmmeterTestFramework
    from tests.conftest import PROJECT_ROOT, isolated_overrides

    overrides = isolated_overrides(tmp_path / "results", count=3)
    overrides["analysis"] = {"visualization": {"enabled": True}}
    with AmmeterTestFramework(str(PROJECT_ROOT / "config" / "config.yaml"), overrides=overrides,
                              results_dir=str(tmp_path / "results")) as fw:
        run = fw.run("entes")
    assert run.metadata["plots"] == ["plots/run_overview.png"]
    assert is_png(fw.store.run_dir(run.run_id) / "plots" / "run_overview.png")


# ----------------------------------------------------------------------------- layout quality
def tick_label_overlaps(fig):
    """Pairs of visible tick labels whose rendered boxes intersect, on any axis of the figure."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    overlaps = []
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            boxes = [(t.get_text(), t.get_window_extent(renderer)) for t in axis.get_ticklabels()
                     if t.get_visible() and t.get_text()]
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    if boxes[i][1].overlaps(boxes[j][1]):
                        overlaps.append((boxes[i][0], boxes[j][0]))
    import matplotlib.pyplot as plt
    plt.close(fig)
    return overlaps


def history(n, minutes_apart=4, start_day=3, start_hour=7):
    entries = []
    for i in range(n):
        total = start_hour * 60 + i * minutes_apart
        day, minute = start_day + total // (24 * 60), total % (24 * 60)
        entries.append({"run_id": f"R{i}", "mean": 60 + i % 7, "std": 30, "cv_pct": 50 + i % 9,
                        "status": "passed", "unit": "A",
                        "started_at_utc": f"2026-12-{day:02d}T{minute // 60:02d}:{minute % 60:02d}:00+00:00"})
    return entries


@pytest.mark.sanity
@pytest.mark.parametrize("n", [1, 3, 12, 20, 40])
def test_trend_time_labels_never_overlap(n):
    """Regression: 12 runs printed 12 'MM-DD HH:MM' labels that ran into each other."""
    assert tick_label_overlaps(plots.trend_figure(history(n), "entes")) == []


def test_trend_labels_show_the_date_only_where_it_changes():
    entries = history(30, minutes_apart=60, start_hour=12)            # spans midnight into Dec 4
    positions, labels = plots.run_time_ticks(entries, axis_width_in=9)
    assert labels[0].endswith("\n12-03")
    assert sum("\n" in label for label in labels) == 2                 # first tick + the new day
    assert positions[-1] == len(entries)                               # newest run always labelled
    assert tick_label_overlaps(plots.trend_figure(entries, "entes")) == []


def test_run_and_comparison_charts_have_no_overlapping_tick_labels():
    long_run = make_run("entes", [40.0 + (i % 13) * 5 for i in range(600)])
    runs = [make_run(n, [1.0, 2.0, 3.0, 4.0]) for n in ("greenlee", "entes", "circutor")]
    assert tick_label_overlaps(plots.run_figure(long_run)) == []
    assert tick_label_overlaps(plots.comparison_figure(runs)) == []


def test_accuracy_charts_render_without_overlapping_tick_labels(tmp_path):
    from src.analysis.accuracy import assess

    specs = {n: AmmeterSpec(n, "h", 0, "C", expected_range=r) for n, r in
             (("greenlee", (0.01, 100.0)), ("entes", (5.0, 200.0)), ("circutor", (0.001, 0.1)))}
    runs = {n: make_run(n, [1.0, 2.0, 3.0, 4.0]) for n in specs}
    cfg = {"reference": {"samples_per_level": 10, "seed": 2, "devices": {
        "greenlee": {"noise_pct": 1.5}, "entes": {"gain_error_pct": -2.5}, "circutor": {"offset": 0.0005}}}}
    report = assess(runs, specs, cfg)
    assert tick_label_overlaps(plots.accuracy_figure(report)) == []
    assert tick_label_overlaps(plots.bland_altman_figure(report)) == []
    assert is_png(plots.plot_accuracy(report, tmp_path / "a.png"))
    assert is_png(plots.plot_bland_altman(report, tmp_path / "b.png"))
