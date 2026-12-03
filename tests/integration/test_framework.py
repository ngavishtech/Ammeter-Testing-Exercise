"""Unified testing interface end to end: sample -> analyze -> verdict -> archive (API-1/2, RES)."""
import pytest

from src.core.models import RunStatus, SampleStatus
from src.sampling.plan import SamplingPlan
from src.testing.test_framework import AmmeterTestFramework
from src.utils.config import ConfigError

from tests.conftest import PROJECT_ROOT, isolated_overrides

FEATURE = "Unified testing interface"
CONFIG = str(PROJECT_ROOT / "config" / "config.yaml")
RESULT_KEYS = {"run_id", "ammeter", "status", "metadata", "summary", "checks", "samples"}


@pytest.fixture
def framework(tmp_path):
    results = tmp_path / "results"
    with AmmeterTestFramework(CONFIG, overrides=isolated_overrides(results), results_dir=str(results)) as fw:
        yield fw


@pytest.mark.smoke
@pytest.mark.parametrize("name", ["greenlee", "entes", "circutor"])
def test_run_test_returns_the_same_schema_for_every_ammeter(framework, name):
    result = framework.run_test(name)
    assert set(result) == RESULT_KEYS
    assert result["ammeter"] == name and result["status"] == "passed"
    assert len(result["samples"]) == 10
    assert set(result["summary"]) == {"unit", "statistics", "timing", "consistency", "range"}


@pytest.mark.sanity
def test_run_all_samples_analyzes_and_archives_every_ammeter(framework):
    runs = framework.run_all()
    assert list(runs) == ["greenlee", "entes", "circutor"]
    archived = {e["ammeter"]: e["run_id"] for e in framework.store.list_runs()}
    assert archived == {name: run.run_id for name, run in runs.items()}
    for run in runs.values():
        loaded = framework.store.load(run.run_id)
        assert loaded.summary == run.summary
        assert loaded.metadata["plan"]["measurements_count"] == 10


def test_metadata_describes_the_run(framework):
    run = framework.run("entes", tags=["smoke-demo"])
    meta = run.metadata
    assert meta["spec"]["command"] == "MEASURE_ENTES -get_data"
    assert meta["plan"]["sampling_frequency_hz"] == 50
    assert meta["seed"] is not None and meta["emulated"] is True
    assert meta["tags"] == ["smoke-demo"]
    assert len(meta["config_hash"]) == 16 and meta["environment"]["python"]


def test_plan_can_be_overridden_per_run(framework):
    run = framework.run("circutor", plan=SamplingPlan.resolve(None, 0.2, 25))
    assert len(run.samples) == 5


def test_seeded_runs_are_reproducible(tmp_path):
    values = []
    for attempt in range(2):
        overrides = isolated_overrides(tmp_path / f"r{attempt}", seed=99)
        with AmmeterTestFramework(CONFIG, overrides=overrides) as fw:
            values.append(fw.run("greenlee").values)
    assert values[0] == values[1]


def test_unsaved_run_leaves_archive_empty(framework):
    framework.run("entes", save=False)
    assert framework.store.list_runs() == []


def test_unknown_ammeter_is_a_config_error(framework):
    with pytest.raises(ConfigError, match="Unknown ammeter"):
        framework.run_test("fluke")


def test_framework_works_without_context_manager(tmp_path):
    fw = AmmeterTestFramework(CONFIG, overrides=isolated_overrides(tmp_path / "results"))
    try:
        assert fw.run_test("entes")["status"] == "passed"          # lazy start
    finally:
        fw.close()


@pytest.mark.sanity
def test_unreachable_device_fails_the_run_without_crashing(tmp_path, emulator_specs):
    """Real-device mode with nothing listening: every slot fails, the verdict says why."""
    overrides = isolated_overrides(tmp_path / "results", count=3, frequency=20)
    overrides["emulators"]["autostart"] = False
    overrides["ammeters"] = {"entes": {"port": 1}}
    overrides["client"] = {"connect_timeout_seconds": 0.2, "retries": 0}
    with AmmeterTestFramework(CONFIG, overrides=overrides) as fw:
        run = fw.run("entes")
    assert run.status is RunStatus.FAILED
    assert {s.status for s in run.samples} <= {SampleStatus.CONNECTION_ERROR, SampleStatus.MISSED}
    assert not next(c for c in run.checks if c.name == "success_rate").passed


def test_invalid_sampling_config_fails_fast(tmp_path):
    overrides = isolated_overrides(tmp_path / "results")
    overrides["testing"]["sampling"] = {"measurements_count": 100, "total_duration_seconds": 1,
                                        "sampling_frequency_hz": 10}
    with pytest.raises(ConfigError, match="Inconsistent sampling"):
        AmmeterTestFramework(CONFIG, overrides=overrides)
