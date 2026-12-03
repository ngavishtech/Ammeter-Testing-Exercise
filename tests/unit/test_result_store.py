"""Result archive: run IDs, metadata, round trip, retrieval, comparison, merge (RES-1..3)."""
import json
import re
from datetime import datetime, timezone

import pytest

from src.core.models import CheckResult, RunResult, RunStatus, Sample, SampleStatus
from src.storage.metadata import config_hash, environment
from src.storage.result_store import ResultStore, RunNotFoundError

FEATURE = "Result management"


def make_run(ammeter="entes", mean=50.0, status=RunStatus.PASSED, run_id=None):
    samples = [Sample(0, 0.0, 0.0, 0.4, mean - 1, SampleStatus.OK),
               Sample(1, 0.1, 0.1012, 0.5, mean + 1, SampleStatus.OK),
               Sample(2, 0.2, None, None, None, SampleStatus.MISSED, "slot missed: 120.0 ms late"),
               Sample(3, 0.3, 0.3, 2000.0, None, SampleStatus.CONNECTION_ERROR, "timed out, again")]
    return RunResult(
        run_id=run_id or ResultStore.new_run_id(ammeter), ammeter=ammeter, status=status,
        metadata={"started_at_utc": "2026-12-03T09:00:00+00:00", "environment": {"git_commit": "abc"},
                  "tags": ["nightly"]},
        summary={"unit": "A", "statistics": {"mean": mean, "median": mean, "std": 1.4, "min": mean - 1,
                                             "max": mean + 1, "cv_pct": 2.8},
                 "timing": {"slots": 4, "ok": 2, "success_rate": 0.5, "achieved_frequency_hz": 10.0,
                            "jitter_p95_ms": 1.2}},
        checks=[CheckResult("success_rate", False, "50% of 4 slots OK")],
        samples=samples)


@pytest.fixture
def store(tmp_path):
    return ResultStore(tmp_path / "results")


@pytest.mark.smoke
def test_saved_run_has_metadata_summary_samples_and_index_entry(store):
    run = make_run()
    directory = store.save(run)
    assert sorted(p.name for p in directory.iterdir()) == ["metadata.json", "samples.csv", "summary.json"]
    assert [e["run_id"] for e in store.list_runs()] == [run.run_id]


@pytest.mark.sanity
def test_run_ids_are_unique_sortable_and_readable():
    ids = [ResultStore.new_run_id("greenlee") for _ in range(10000)]
    assert len(set(ids)) == len(ids)
    assert re.fullmatch(r"\d{8}T\d{9}Z_greenlee_[0-9a-f]{8}", ids[0])
    early = ResultStore.new_run_id("x", datetime(2026, 1, 1, tzinfo=timezone.utc))
    late = ResultStore.new_run_id("x", datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert early < late


@pytest.mark.sanity
def test_round_trip_preserves_everything(store):
    run = make_run()
    store.save(run)
    loaded = store.load(run.run_id)
    assert loaded.to_dict() == run.to_dict()


def test_samples_csv_is_readable_and_keeps_failures(store):
    run = make_run()
    text = (store.save(run) / "samples.csv").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == "index,scheduled_s,started_s,latency_ms,value,status,error"
    assert lines[3] == "2,0.2,,,,missed,slot missed: 120.0 ms late"
    assert lines[4].endswith('connection_error,"timed out, again"')


def test_list_runs_filters_and_orders_newest_first(store):
    a = make_run("entes", run_id="20260101T000000000Z_entes_aaaaaaaa")
    b = make_run("greenlee", run_id="20260102T000000000Z_greenlee_bbbbbbbb", status=RunStatus.FAILED)
    c = make_run("entes", run_id="20260103T000000000Z_entes_cccccccc")
    for run in (a, b, c):
        store.save(run)
    assert [e["run_id"] for e in store.list_runs()] == [c.run_id, b.run_id, a.run_id]
    assert [e["run_id"] for e in store.list_runs(ammeter="entes")] == [c.run_id, a.run_id]
    assert [e["run_id"] for e in store.list_runs(status="failed")] == [b.run_id]
    assert [e["run_id"] for e in store.list_runs(limit=1)] == [c.run_id]
    assert [e["run_id"] for e in store.history("entes")] == [a.run_id, c.run_id]


def test_index_entry_carries_key_metrics_for_trends(store):
    run = make_run(mean=42.0)
    store.save(run)
    entry = store.list_runs()[0]
    assert (entry["mean"], entry["success_rate"], entry["status"], entry["git_commit"], entry["tags"]) == \
        (42.0, 0.5, "passed", "abc", ["nightly"])


@pytest.mark.sanity
def test_compare_reports_percent_change_against_first_run(store):
    a, b = make_run(mean=50.0), make_run(mean=55.0)
    store.save(a)
    store.save(b)
    rows = store.compare([a.run_id, b.run_id])
    assert rows[0]["delta_pct"]["mean"] == 0
    assert rows[1]["delta_pct"]["mean"] == pytest.approx(10.0)


def test_unknown_run_is_reported(store):
    with pytest.raises(RunNotFoundError):
        store.load("nope")
    with pytest.raises(RunNotFoundError):
        store.compare(["nope"])


def test_corrupt_index_line_is_skipped(store):
    run = make_run()
    store.save(run)
    with open(store.root / "index.jsonl", "a", encoding="utf-8") as f:
        f.write("{not json\n")
    assert [e["run_id"] for e in store.list_runs()] == [run.run_id]


def test_empty_store_lists_nothing(store):
    assert store.list_runs() == [] and store.history("entes") == []


def test_saving_the_same_run_twice_is_refused(store):
    run = make_run()
    store.save(run)
    with pytest.raises(FileExistsError):
        store.save(run)


def test_no_temp_files_are_left_behind(store):
    directory = store.save(make_run())
    assert not [p for p in directory.iterdir() if p.name.endswith(".tmp")]


def test_merge_copies_only_new_runs(tmp_path):
    archive, local = ResultStore(tmp_path / "archive"), ResultStore(tmp_path / "local")
    old, new = make_run(), make_run()
    archive.save(old)
    local.save(old)
    local.save(new)
    assert archive.merge_from(local) == 1
    assert archive.merge_from(local) == 0
    assert {e["run_id"] for e in archive.list_runs()} == {old.run_id, new.run_id}
    assert archive.load(new.run_id).to_dict() == new.to_dict()


def test_config_hash_is_stable_and_order_independent():
    assert config_hash({"a": 1, "b": [1, 2]}) == config_hash({"b": [1, 2], "a": 1})
    assert config_hash({"a": 1}) != config_hash({"a": 2})


def test_environment_metadata_excludes_host_and_user_names():
    env = environment()
    assert {"os", "python", "git_commit"} <= set(env)
    text = json.dumps(env).lower()
    assert "hostname" not in text and "user" not in text


def test_merge_can_be_restricted_to_a_tag(tmp_path):
    """CI publishes only acceptance runs, never runs created by the framework's own tests."""
    archive, local = ResultStore(tmp_path / "archive"), ResultStore(tmp_path / "local")
    tagged, untagged = make_run(), make_run()
    tagged.metadata["tags"] = ["acceptance"]
    untagged.metadata["tags"] = []
    local.save(tagged)
    local.save(untagged)
    assert archive.merge_from(local, tag="acceptance") == 1
    assert [e["run_id"] for e in archive.list_runs()] == [tagged.run_id]
