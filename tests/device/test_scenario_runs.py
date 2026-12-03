"""Configuration-driven test scenarios (BON-3): one test per scenario in config.yaml with ci: true.

Adding a scenario to config adds a test here - no code change. Each scenario passes when every run
ends with a verdict listed in its ``expect`` (negative tests expect ``failed``).
"""
import pytest

from src.reporting.console import format_run, format_summary_table
from src.testing.scenarios import load_scenarios
from src.testing.test_framework import AmmeterTestFramework
from src.utils.config import deep_merge, load_config

from tests.conftest import PROJECT_ROOT, isolated_overrides
from tests.helpers import allure, attach_json, attach_text, step

FEATURE = "Configuration-driven scenarios"
CONFIG = PROJECT_ROOT / "config" / "config.yaml"
SCENARIOS = {name: s for name, s in load_scenarios(load_config(CONFIG)).items() if s.ci}


@pytest.mark.parametrize("name", SCENARIOS)
def test_scenario(tmp_path, name):
    scenario = SCENARIOS[name]
    if allure:
        allure.dynamic.story(name)
        allure.dynamic.title(f"Scenario: {name}")
        allure.dynamic.description(scenario.description)
        for tag in scenario.tags:
            allure.dynamic.tag(tag)
    # Isolation (ports, temp archive) first, the scenario's own definition on top.
    base = isolated_overrides(tmp_path / "results")
    base["testing"].pop("sampling")                       # the scenario (or config) decides the plan
    overrides = deep_merge(base, scenario.overrides())
    attach_json("Scenario definition", {"expect": [e.value for e in scenario.expect],
                                        "ammeters": scenario.ammeters, "faults": scenario.faults,
                                        "overrides": scenario.overrides()})

    with step(f"Run scenario '{name}': {scenario.description}"):
        with AmmeterTestFramework(str(CONFIG), overrides=overrides,
                                  results_dir=str(tmp_path / "results")) as framework:
            runs = framework.run_all(scenario.ammeters, tags=scenario.run_tags)
    for run in runs.values():
        attach_text(f"Run report: {run.ammeter}", format_run(run))
    attach_text("Summary table", format_summary_table(runs.values()))

    passed, lines = scenario.outcome(runs)
    for line in lines:
        with step(line):
            pass
    assert passed, "; ".join(lines)
