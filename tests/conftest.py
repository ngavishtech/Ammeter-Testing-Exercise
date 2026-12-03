"""Shared fixtures, automatic markers and Allure labelling."""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path
from typing import Dict

import pytest

from src.core.models import AmmeterSpec
from src.devices.registry import load_ammeter_specs
from src.emulation.manager import EmulatorManager
from src.utils.config import load_config

from tests.helpers import FakeClock, allure

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LAYERS = ("unit", "component", "integration", "device")
TEST_SEED = 20261203


def pytest_collection_modifyitems(items):
    """Every test is part of regression; the folder decides the layer marker."""
    for item in items:
        item.add_marker(pytest.mark.regression)
        parts = Path(str(item.fspath)).parts
        for layer in LAYERS:
            if layer in parts:
                item.add_marker(getattr(pytest.mark, layer))


@pytest.fixture(autouse=True)
def _isolate_archive_environment(request, monkeypatch):
    """Only device runs may write to the CI archive; every other test uses its own temp archive."""
    if "device" not in Path(str(request.node.fspath)).parts:
        monkeypatch.delenv("AMMETER_RESULTS_DIR", raising=False)
        monkeypatch.delenv("AMMETER_ARCHIVE_DIR", raising=False)


def pytest_runtest_logreport(report):
    """On GitHub Actions, surface each failure as an annotation (file, line, message)."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or not report.failed:
        return
    path, line, _ = report.location
    crash = getattr(report.longrepr, "reprcrash", None)
    message = crash.message if crash is not None else str(report.longrepr)[-1500:]
    message = message[:1500].replace("%", "%25").replace(chr(13), "%0D").replace(chr(10), "%0A")
    title = report.nodeid.replace(",", ";").replace("::", " ")
    annotation = f"::error file={path},line={(line or 0) + 1},title={title}::{message}"
    sys.__stdout__.write(chr(10) + annotation + chr(10))   # own line, so GitHub parses it
    sys.__stdout__.flush()


@pytest.fixture(autouse=True)
def _allure_labels(request):
    """Group tests in Allure: epic = project, parent suite = layer, feature = module's FEATURE."""
    if allure:
        parts = Path(str(request.node.fspath)).parts
        layer = next((p for p in LAYERS if p in parts), "other")
        allure.dynamic.epic("Ammeter Testing Framework")
        allure.dynamic.parent_suite(layer)
        feature = getattr(request.module, "FEATURE", None)
        if feature:
            allure.dynamic.feature(feature)
    yield


def pytest_sessionfinish(session, exitstatus):
    """Write Allure's environment widget (OS, Python, commit)."""
    alluredir = session.config.getoption("--alluredir", default=None)
    if not alluredir:
        return
    Path(alluredir).mkdir(parents=True, exist_ok=True)
    env = {
        "OS": f"{platform.system()} {platform.release()}",
        "Python": platform.python_version(),
        "Commit": os.environ.get("GITHUB_SHA", "local")[:12],
        "Workflow run": os.environ.get("GITHUB_RUN_NUMBER", "local"),
    }
    (Path(alluredir) / "environment.properties").write_text(
        "\n".join(f"{k}={v}" for k, v in env.items()), encoding="utf-8")


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(scope="session")
def project_config() -> dict:
    return load_config(PROJECT_ROOT / "config" / "config.yaml")


@pytest.fixture(scope="session")
def emulator_specs(project_config) -> Dict[str, AmmeterSpec]:
    """All three emulators on OS-assigned ports for the whole session (no port collisions)."""
    specs = {name: spec.with_port(0) for name, spec in load_ammeter_specs(project_config).items()}
    manager = EmulatorManager(specs, seed=TEST_SEED, connection_timeout=1.0)
    live = manager.start()
    yield live
    manager.stop()


def isolated_overrides(results_dir: Path, count: int = 5, frequency: float = 10,
                       seed: int = TEST_SEED) -> dict:
    """Config overrides for a self-contained framework: OS-assigned ports, temp archive.

    10 Hz on purpose: these tests verify the pipeline, not timing precision (that is
    test_sampling_timing.py), so a slow CI runner must not turn them into timing tests.
    """
    return {
        "ammeters": {name: {"port": 0} for name in ("greenlee", "entes", "circutor")},
        "emulators": {"seed": seed, "connection_timeout_seconds": 1},
        "testing": {"sampling": {"measurements_count": count, "total_duration_seconds": None,
                                 "sampling_frequency_hz": frequency}},
        "result_management": {"results_dir": str(results_dir)},
        "analysis": {"visualization": {"enabled": False}},     # charts have their own tests (speed)
    }


@pytest.fixture
def isolated_config(tmp_path, project_config) -> Path:
    """A config file for subprocess tests (main.py / run_tests.py): ports 0, temp archive."""
    import yaml

    from src.utils.config import deep_merge

    config = deep_merge(project_config, isolated_overrides(tmp_path / "results"))
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path
