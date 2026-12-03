"""Shared fixtures, automatic markers and Allure labelling."""
from __future__ import annotations

import os
import platform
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
