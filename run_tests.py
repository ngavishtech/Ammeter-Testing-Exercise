"""Command line for the ammeter testing framework.

    python run_tests.py run                          # every ammeter, plan from config.yaml
    python run_tests.py run -a entes -n 50 -f 25     # one ammeter, 50 readings at 25 Hz
    python run_tests.py run -d 10 -f 5 --seed 7      # 10 s at 5 Hz, reproducible readings
    python run_tests.py run --json                   # machine-readable results on stdout
    python run_tests.py run -a entes --faults corrupted_data   # error simulation
    python run_tests.py scenarios                    # list the test scenarios defined in config
    python run_tests.py run --scenario resilience_outage      # run a configured scenario
    python run_tests.py list [-a entes] [--status failed] [--limit 20]
    python run_tests.py show RUN_ID [--samples]
    python run_tests.py compare RUN_ID RUN_ID [...]  # first run is the baseline
    python run_tests.py archive --into DIR [--tag T] # merge local runs into another archive
    python run_tests.py plot RUN_ID [RUN_ID ...]     # run charts; 2+ runs also get a device comparison
    python run_tests.py plot --trend entes           # measurement trend from the archive (or: all)
    python run_tests.py accuracy                     # precision, model conformance, reference bench, ranking

Exit codes: 0 = every run passed (or degraded within limits) - for --scenario: every run ended
with a verdict the scenario expects; 1 = a run failed or was aborted (scenario: unexpected verdict),
2 = configuration / usage error, 3 = an emulator or device could not be started.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import List, Optional

from src.core.models import RunStatus
from src.reporting.console import (format_comparison, format_run, format_runs_list, format_samples,
                                    format_summary_table)
from src.storage.metadata import relative_to_project
from src.storage.result_store import ResultStore, RunNotFoundError
from src.testing.scenarios import get_scenario, load_scenarios
from src.testing.test_framework import AmmeterTestFramework
from src.utils.config import ConfigError, deep_merge, load_config

EXIT_OK, EXIT_TEST_FAILED, EXIT_CONFIG_ERROR, EXIT_STARTUP_ERROR = 0, 1, 2, 3


def build_overrides(args: argparse.Namespace) -> dict:
    overrides: dict = {}
    given = sum(v is not None for v in (args.count, args.duration, args.frequency))
    if given == 1:
        raise ConfigError("-n/--count, -d/--duration and -f/--frequency replace the configured sampling plan: "
                          "give two of them (e.g. -n 50 -f 25), or none to use the plan from config")
    if given:
        # CLI sampling options replace the whole triad, so they never conflict with config values.
        overrides.setdefault("testing", {})["sampling"] = {
            "measurements_count": args.count, "total_duration_seconds": args.duration,
            "sampling_frequency_hz": args.frequency}
    if args.seed is not None:
        overrides["emulators"] = {"seed": args.seed}
    if args.faults:
        # Apply one fault profile to the selected ammeters (all when none selected).
        targets = args.ammeter or ["all"]
        overrides["error_simulation"] = {"enabled": True, "apply": {name: args.faults for name in targets}}
    return overrides


def cmd_run(args: argparse.Namespace) -> int:
    overrides, ammeters, tags, scenario = build_overrides(args), args.ammeter, list(args.tag or []), None
    if args.scenario:
        # Scenario first, then explicit CLI options on top of it.
        scenario = get_scenario(load_config(args.config), args.scenario)
        cli = overrides
        overrides = deep_merge(scenario.overrides(), cli)
        if args.faults:   # --faults replaces the scenario's fault assignment instead of merging into it
            overrides["error_simulation"]["apply"] = cli["error_simulation"]["apply"]
        ammeters = ammeters or (list(scenario.ammeters) if scenario.ammeters else None)
        tags = scenario.run_tags + tags
    with AmmeterTestFramework(args.config, overrides=overrides,
                              results_dir=args.results_dir) as framework:
        runs = framework.run_all(ammeters, save=not args.no_save, tags=tags)
        if args.json:
            print(json.dumps({name: run.to_dict(include_samples=args.samples)
                              for name, run in runs.items()}, indent=2, default=str))
        else:
            for run in runs.values():
                path = None if args.no_save else relative_to_project(framework.store.run_dir(run.run_id))
                print(format_run(run, path), end="\n\n")
            print(format_summary_table(runs.values()))
    if scenario:
        passed, lines = scenario.outcome(runs)
        if not args.json:
            print()
            print(f"Scenario '{scenario.name}': {'PASSED' if passed else 'FAILED'} - {scenario.description}")
            for line in lines:
                print(f"  {line}")
        return EXIT_OK if passed else EXIT_TEST_FAILED
    failed = [r for r in runs.values() if r.status in (RunStatus.FAILED, RunStatus.ABORTED)]
    return EXIT_TEST_FAILED if failed else EXIT_OK


def cmd_scenarios(args: argparse.Namespace) -> int:
    scenarios = load_scenarios(load_config(args.config))
    if not scenarios:
        print("No scenarios defined.")
    for s in scenarios.values():
        devices = ", ".join(s.ammeters) if s.ammeters else "all"
        plan = ", ".join(f"{k}={v}" for k, v in (s.sampling or {}).items()) or "config default"
        print(f"{s.name:<26} expect {'/'.join(e.value for e in s.expect):<16} ci={'yes' if s.ci else 'no ':<4}"
              f" {s.description}")
        print(f"{'':<26} devices: {devices} | plan: {plan}" + (f" | faults: {s.faults}" if s.faults else ""))
    return EXIT_OK


def _store(args: argparse.Namespace) -> ResultStore:
    if args.results_dir:
        return ResultStore(Path(args.results_dir))
    return AmmeterTestFramework(args.config).store


def cmd_list(args: argparse.Namespace) -> int:
    print(format_runs_list(_store(args).list_runs(args.ammeter, args.status, args.limit)))
    return EXIT_OK


def cmd_show(args: argparse.Namespace) -> int:
    run = _store(args).load(args.run_id)
    if args.json:
        print(json.dumps(run.to_dict(include_samples=args.samples), indent=2, default=str))
    else:
        print(format_run(run))
        if args.samples:
            print()
            print(format_samples(run))
    return EXIT_OK


def cmd_compare(args: argparse.Namespace) -> int:
    print(format_comparison(_store(args).compare(args.run_ids)))
    return EXIT_OK


def cmd_plot(args: argparse.Namespace) -> int:
    from src.reporting import plots
    if not plots.available():
        raise ConfigError("Charts need matplotlib: pip install -r requirements-viz.txt")
    store = _store(args)
    out = Path(args.out) if args.out else store.root / "plots"
    written = []
    if args.trend:
        names = sorted({e["ammeter"] for e in store.list_runs()}) if args.trend == "all" else [args.trend]
        for name in names:
            history = store.history(name, limit=args.limit)
            if not history:
                raise ConfigError(f"No archived runs for '{name}' in {store.root}")
            written.append(plots.plot_trend(history, name, out / f"trend_{name}.png"))
    runs = [store.load(run_id) for run_id in args.run_ids]
    for run in runs:
        target = (out / f"run_{run.run_id}.png") if args.out else store.run_dir(run.run_id) / "plots" / "run_overview.png"
        written.append(plots.plot_run(run, target))
    if len(runs) >= 2:
        written.append(plots.plot_comparison(runs, out / "comparison.png"))
    if not written:
        raise ConfigError("Nothing to plot: give RUN_IDs and/or --trend NAME")
    for path in written:
        print(relative_to_project(path))
    return EXIT_OK


def cmd_accuracy(args: argparse.Namespace) -> int:
    from datetime import datetime, timezone

    from src.analysis.accuracy import assess
    from src.reporting import plots
    from src.reporting.console import format_accuracy

    with AmmeterTestFramework(args.config, overrides=build_overrides(args), results_dir=args.results_dir) as fw:
        runs = fw.run_all(args.ammeter, save=not args.no_save, tags=["accuracy"])
        report = assess(runs, fw.specs, fw.config.get("accuracy"))
        out = Path(args.out) if args.out else fw.store.root / "accuracy" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True)
    (out / "accuracy.json").write_text(json.dumps(report.to_dict(include_pairs=True), indent=2, default=str) + "\n",
                                       encoding="utf-8")
    written = [out / "accuracy.json"]
    if plots.available():
        written += [plots.plot_accuracy(report, out / "accuracy.png"), plots.plot_bland_altman(report, out / "bland_altman.png")]
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, default=str))
    else:
        print(format_accuracy(report))
        print()
        for path in written:
            print(f"Saved       {relative_to_project(path)}")
    return EXIT_OK


def cmd_archive(args: argparse.Namespace) -> int:
    added = ResultStore(Path(args.into)).merge_from(_store(args), tag=args.tag)
    scope = f" tagged '{args.tag}'" if args.tag else ""
    print(f"Merged {added} new run(s){scope} into {args.into}")
    return EXIT_OK


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default="config/config.yaml", help="YAML configuration")
    common.add_argument("--results-dir", help="archive directory (default: config / AMMETER_RESULTS_DIR)")
    common.add_argument("-v", "--verbose", action="store_true", help="debug logging")

    parser = argparse.ArgumentParser(description="Ammeter testing framework")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", parents=[common], help="sample, analyze and archive test runs")
    run.add_argument("-a", "--ammeter", action="append", help="ammeter name (repeatable; default all)")
    run.add_argument("-n", "--count", type=int, help="number of measurements")
    run.add_argument("-d", "--duration", type=float, help="total test duration in seconds")
    run.add_argument("-f", "--frequency", type=float, help="sampling frequency in Hz")
    run.add_argument("--seed", type=int, help="seed for reproducible emulator readings")
    run.add_argument("--tag", action="append", help="label stored with the run (repeatable)")
    run.add_argument("--scenario", help="run a scenario defined in config (see: run_tests.py scenarios)")
    run.add_argument("--faults", metavar="PROFILE", help="inject a fault profile from config "
                     "(error_simulation.profiles) into the selected ammeters")
    run.add_argument("--no-save", action="store_true", help="do not archive the runs")
    run.add_argument("--json", action="store_true", help="print results as JSON")
    run.add_argument("--samples", action="store_true", help="include samples in --json output")
    run.set_defaults(func=cmd_run)

    scn = sub.add_parser("scenarios", parents=[common], help="list the test scenarios defined in config")
    scn.set_defaults(func=cmd_scenarios)

    lst = sub.add_parser("list", parents=[common], help="list archived runs (newest first)")
    lst.add_argument("-a", "--ammeter")
    lst.add_argument("--status", choices=[s.value for s in RunStatus])
    lst.add_argument("--limit", type=int, default=20)
    lst.set_defaults(func=cmd_list)

    show = sub.add_parser("show", parents=[common], help="show one archived run")
    show.add_argument("run_id")
    show.add_argument("--samples", action="store_true", help="include every sample")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=cmd_show)

    cmp_ = sub.add_parser("compare", parents=[common], help="compare archived runs")
    cmp_.add_argument("run_ids", nargs="+")
    cmp_.set_defaults(func=cmd_compare)

    plt_ = sub.add_parser("plot", parents=[common], help="charts: runs, device comparison, trends")
    plt_.add_argument("run_ids", nargs="*", help="runs to chart (2+ also produce comparison.png)")
    plt_.add_argument("--trend", metavar="AMMETER", help="trend chart from the archive ('all' for every device)")
    plt_.add_argument("--limit", type=int, default=20, help="runs in a trend (default 20)")
    plt_.add_argument("--out", help="output directory (default: <archive>/plots)")
    plt_.set_defaults(func=cmd_plot)

    acc = sub.add_parser("accuracy", parents=[common], help="accuracy assessment (ACC-1..4)")
    acc.add_argument("-a", "--ammeter", action="append", help="ammeter name (repeatable; default all)")
    acc.add_argument("-n", "--count", type=int, help="readings per device run")
    acc.add_argument("-d", "--duration", type=float, help="run duration in seconds")
    acc.add_argument("-f", "--frequency", type=float, help="sampling frequency in Hz")
    acc.add_argument("--seed", type=int, help="seed for reproducible emulator readings")
    acc.add_argument("--no-save", action="store_true", help="do not archive the device runs")
    acc.add_argument("--json", action="store_true", help="print the report as JSON")
    acc.add_argument("--out", help="output directory (default: <archive>/accuracy/<timestamp>)")
    acc.set_defaults(func=cmd_accuracy, faults=None)

    arc = sub.add_parser("archive", parents=[common], help="merge local runs into another archive")
    arc.add_argument("--into", required=True)
    arc.add_argument("--tag", help="only merge runs carrying this tag")
    arc.set_defaults(func=cmd_archive)
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, stream=sys.stderr,
                        format="%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s")
    try:
        return args.func(args)
    except (ConfigError, RunNotFoundError) as exc:
        logging.getLogger("run_tests").error("%s", exc)
        return EXIT_CONFIG_ERROR
    except (OSError, TimeoutError) as exc:
        logging.getLogger("run_tests").error("Startup failed: %s", exc)
        return EXIT_STARTUP_ERROR


if __name__ == "__main__":
    sys.exit(main())
