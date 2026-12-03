"""main.py and run_tests.py as real subprocesses: output, exit codes, archive commands."""
import json
import os
import subprocess
import sys

import pytest

from tests.conftest import PROJECT_ROOT

FEATURE = "Command line"


def run(script, *args, env=None):
    full_env = {**os.environ, **(env or {})}
    full_env.pop("AMMETER_RESULTS_DIR", None)
    return subprocess.run([sys.executable, str(PROJECT_ROOT / script), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          cwd=PROJECT_ROOT, env=full_env, timeout=120)


@pytest.mark.smoke
def test_main_returns_a_reading_from_every_ammeter(isolated_config):
    """PRE-2."""
    result = run("main.py", "--config", isolated_config, "-n", "2")
    assert result.returncode == 0, result.stderr
    lines = [l for l in result.stdout.splitlines() if l.split()[:1] and l.split()[0] in
             ("greenlee", "entes", "circutor")]
    assert len(lines) == 6
    assert all(float(l.split()[-1]) > 0 for l in lines)


@pytest.mark.smoke
def test_main_survives_a_non_utf8_console(isolated_config):
    """Regression B3: the Ohm sign used to kill the Greenlee server on cp1252 output."""
    result = run("main.py", "--config", isolated_config, "-v",
                 env={"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
    assert result.returncode == 0, result.stderr
    assert "FAILED" not in result.stdout


def test_main_reports_config_error_with_exit_code_2(tmp_path):
    result = run("main.py", "--config", tmp_path / "missing.yaml")
    assert result.returncode == 2 and "Config file not found" in result.stderr


@pytest.mark.sanity
def test_cli_run_list_show_compare(isolated_config):
    first = run("run_tests.py", "run", "--config", isolated_config, "-a", "entes", "-n", "5", "-f", "10")
    assert first.returncode == 0, first.stderr
    assert "PASSED" in first.stdout and "Archived" in first.stdout
    run("run_tests.py", "run", "--config", isolated_config, "-a", "entes", "-n", "5", "-f", "10")

    listed = run("run_tests.py", "list", "--config", isolated_config)
    run_ids = [line.split()[0] for line in listed.stdout.splitlines()[2:]]
    assert listed.returncode == 0 and len(run_ids) == 2

    shown = run("run_tests.py", "show", run_ids[0], "--samples", "--config", isolated_config)
    assert shown.returncode == 0 and "Scheduled s" in shown.stdout

    compared = run("run_tests.py", "compare", *reversed(run_ids), "--config", isolated_config)
    assert compared.returncode == 0 and "dMean" in compared.stdout


def test_cli_json_output_is_machine_readable(isolated_config):
    result = run("run_tests.py", "run", "--config", isolated_config, "-n", "3", "-f", "10",
                 "--json", "--no-save")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert set(data) == {"greenlee", "entes", "circutor"}
    assert all(r["summary"]["statistics"]["count"] == 3 for r in data.values())


@pytest.mark.parametrize("args, message", [
    (["run", "-n", "100", "-d", "1", "-f", "10"], "Inconsistent sampling"),
    (["run", "-n", "5"], "give two of them"),
    (["run", "-a", "fluke"], "Unknown ammeter"),
    (["show", "no-such-run"], "not found"),
])
def test_cli_usage_errors_exit_with_code_2(isolated_config, args, message):
    result = run("run_tests.py", *args, "--config", isolated_config)
    assert result.returncode == 2 and message in result.stderr


def test_cli_archive_merges_runs_into_another_directory(isolated_config, tmp_path):
    run("run_tests.py", "run", "--config", isolated_config, "-a", "circutor", "-n", "3", "-f", "10")
    merged = run("run_tests.py", "archive", "--into", tmp_path / "archive", "--config", isolated_config)
    assert merged.returncode == 0 and "Merged 1 new run" in merged.stdout
    assert (tmp_path / "archive" / "index.jsonl").exists()


def test_cli_lists_scenarios(isolated_config):
    result = run("run_tests.py", "scenarios", "--config", isolated_config)
    assert result.returncode == 0
    assert "resilience_corrupted_data" in result.stdout and "expect failed" in result.stdout


@pytest.mark.sanity
def test_cli_negative_scenario_passes_when_the_framework_detects_the_fault(isolated_config):
    result = run("run_tests.py", "run", "--scenario", "resilience_outage", "--config", isolated_config,
                 "--no-save")
    assert result.returncode == 0, result.stdout[-800:]
    assert "Scenario 'resilience_outage': PASSED" in result.stdout
    assert "entes: failed (expected failed)" in result.stdout


def test_cli_scenario_fails_when_the_verdict_is_unexpected(isolated_config):
    """CLI options sit on top of the scenario: with a fault-free profile the negative scenario
    must report FAILED (exit 1). The profile injects nothing, so no runner can make it fail."""
    import yaml

    config = yaml.safe_load(isolated_config.read_text(encoding="utf-8"))
    config["error_simulation"]["profiles"]["clean"] = {}
    isolated_config.write_text(yaml.safe_dump(config), encoding="utf-8")
    result = run("run_tests.py", "run", "--scenario", "resilience_outage", "--config", isolated_config,
                 "--no-save", "--faults", "clean")
    assert result.returncode == 1, result.stdout[-800:]
    assert "Scenario 'resilience_outage': FAILED" in result.stdout


def test_cli_unknown_scenario_is_a_usage_error(isolated_config):
    result = run("run_tests.py", "run", "--scenario", "nope", "--config", isolated_config)
    assert result.returncode == 2 and "Unknown scenario" in result.stderr


def test_cli_plot_runs_comparison_and_trend(isolated_config, tmp_path):
    pytest.importorskip("matplotlib")
    for _ in range(2):
        run("run_tests.py", "run", "--config", isolated_config, "-a", "entes", "-n", "3", "-f", "10")
    listed = run("run_tests.py", "list", "--config", isolated_config)
    run_ids = [line.split()[0] for line in listed.stdout.splitlines()[2:]]
    result = run("run_tests.py", "plot", *run_ids, "--trend", "all", "--out", tmp_path / "charts",
                 "--config", isolated_config)
    assert result.returncode == 0, result.stderr
    names = sorted(p.name for p in (tmp_path / "charts").iterdir())
    assert names == sorted(["comparison.png", "trend_entes.png"] + [f"run_{r}.png" for r in run_ids])


def test_cli_plot_without_arguments_is_a_usage_error(isolated_config):
    result = run("run_tests.py", "plot", "--config", isolated_config)
    assert result.returncode == 2 and "Nothing to plot" in result.stderr


def test_cli_accuracy_report(isolated_config, tmp_path):
    result = run("run_tests.py", "accuracy", "-n", "5", "-f", "20", "--no-save", "--json",
                 "--out", tmp_path / "acc", "--config", isolated_config)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["most_reliable"] in {"greenlee", "entes", "circutor"}
    assert {"precision", "conformance", "bench", "agreement", "reliability"} <= set(data)
    assert (tmp_path / "acc" / "accuracy.json").exists()
