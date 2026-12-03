"""Result archive: unique run IDs, metadata, retrieval and comparison (RES-1..3).

Layout (plain JSON / CSV: zero dependencies, human-readable, diff-able, easy to publish):

    <root>/
      index.jsonl                 one line per run (key metrics) -> fast listing and trends
      runs/<run_id>/
        metadata.json             spec, plan, timestamps, environment, config snapshot + hash
        summary.json              status, checks, statistics, timing, consistency
        samples.csv               every slot: schedule, start, latency, value, status, error

Writes are atomic (temp file + rename), so a crash never leaves a half-written run. A future
SQLite backend could replace this class behind the same methods if the archive grows large.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

from src.core.models import CheckResult, RunResult, RunStatus, Sample

log = logging.getLogger(__name__)

SAMPLE_FIELDS = ["index", "scheduled_s", "started_s", "latency_ms", "value", "status", "error"]
COMPARE_METRICS = ["mean", "median", "std", "min", "max", "cv_pct", "success_rate",
                   "achieved_frequency_hz", "jitter_p95_ms"]


class RunNotFoundError(LookupError):
    pass


class ResultStore:
    INDEX_FILE = "index.jsonl"
    RUNS_DIR = "runs"
    _index_lock = threading.Lock()

    def __init__(self, root: Union[str, Path]):
        self.root = Path(root)

    # ------------------------------------------------------------------ identity
    @staticmethod
    def new_run_id(ammeter: str, now: Optional[datetime] = None) -> str:
        """``20261203T091530123Z_entes_1a2b3c4d``: sortable by time, readable, globally unique.

        A counter would collide across machines and parallel CI jobs; the random suffix doesn't.
        """
        now = now or datetime.now(timezone.utc)
        return f"{now:%Y%m%dT%H%M%S}{now.microsecond // 1000:03d}Z_{ammeter}_{uuid.uuid4().hex[:8]}"

    def run_dir(self, run_id: str) -> Path:
        return self.root / self.RUNS_DIR / run_id

    # ------------------------------------------------------------------ write
    def save(self, run: RunResult) -> Path:
        directory = self.run_dir(run.run_id)
        directory.mkdir(parents=True, exist_ok=False)
        self._write_atomic(directory / "metadata.json", _json(run.metadata))
        self._write_atomic(directory / "summary.json", _json({
            "run_id": run.run_id, "ammeter": run.ammeter, "status": run.status.value,
            "checks": [c.to_dict() for c in run.checks], "summary": run.summary}))
        self._write_atomic(directory / "samples.csv", _samples_csv(run.samples))
        self._append_index(index_entry(run))
        return directory

    def _append_index(self, entry: Dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self._index_lock, open(self.root / self.INDEX_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    @staticmethod
    def _write_atomic(path: Path, text: str) -> None:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------ read
    def list_runs(self, ammeter: Optional[str] = None, status: Optional[str] = None,
                  limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Index entries, newest first, optionally filtered."""
        runs = [e for e in self._read_index()
                if (ammeter is None or e.get("ammeter") == ammeter)
                and (status is None or e.get("status") == status)]
        runs.sort(key=lambda e: e["run_id"], reverse=True)
        return runs[:limit] if limit else runs

    def history(self, ammeter: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Runs of one ammeter, oldest first (for trends)."""
        return list(reversed(self.list_runs(ammeter=ammeter, limit=limit)))

    def load(self, run_id: str) -> RunResult:
        directory = self.run_dir(run_id)
        if not (directory / "summary.json").exists():
            raise RunNotFoundError(f"Run '{run_id}' not found in {self.root}")
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        samples: List[Sample] = []
        csv_path = directory / "samples.csv"
        if csv_path.exists():
            with open(csv_path, encoding="utf-8", newline="") as f:
                samples = [Sample.from_dict(row) for row in csv.DictReader(f)]
        return RunResult(run_id=summary["run_id"], ammeter=summary["ammeter"],
                         status=RunStatus(summary["status"]), metadata=metadata,
                         summary=summary["summary"],
                         checks=[CheckResult(**c) for c in summary.get("checks", [])],
                         samples=samples)

    def compare(self, run_ids: Iterable[str]) -> List[Dict[str, Any]]:
        """Key metrics per run plus the % change of each metric against the first run."""
        entries = {e["run_id"]: e for e in self._read_index()}
        rows = []
        for run_id in run_ids:
            if run_id not in entries:
                raise RunNotFoundError(f"Run '{run_id}' not found in {self.root}")
            rows.append(dict(entries[run_id]))
        if rows:
            baseline = rows[0]
            for row in rows:
                row["delta_pct"] = {m: _pct_change(baseline.get(m), row.get(m)) for m in COMPARE_METRICS}
        return rows

    def _read_index(self) -> List[Dict[str, Any]]:
        path = self.root / self.INDEX_FILE
        if not path.exists():
            return []
        entries = []
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                log.warning("Skipping corrupt line %d in %s", number, path)
        return entries

    # ------------------------------------------------------------------ archive sync
    def merge_from(self, other: "ResultStore", tag: Optional[str] = None) -> int:
        """Copy runs that exist in ``other`` but not here (used to publish into the archive).

        ``tag`` restricts the merge to runs carrying that tag, e.g. only ``acceptance`` runs are
        published, never runs created by the framework's own tests.
        """
        known = {e["run_id"] for e in self._read_index()}
        added = 0
        for entry in sorted(other._read_index(), key=lambda e: e["run_id"]):
            run_id = entry["run_id"]
            if run_id in known or not other.run_dir(run_id).exists():
                continue
            if tag is not None and tag not in (entry.get("tags") or []):
                continue
            shutil.copytree(other.run_dir(run_id), self.run_dir(run_id))
            self._append_index(entry)
            known.add(run_id)
            added += 1
        return added


def index_entry(run: RunResult) -> Dict[str, Any]:
    stats = run.summary.get("statistics", {})
    tim = run.summary.get("timing", {})
    env = run.metadata.get("environment", {})
    return {
        "run_id": run.run_id,
        "ammeter": run.ammeter,
        "status": run.status.value,
        "started_at_utc": run.metadata.get("started_at_utc"),
        "unit": run.summary.get("unit"),
        "samples": tim.get("slots"),
        "ok": tim.get("ok"),
        **{k: stats.get(k) for k in ("mean", "median", "std", "min", "max", "cv_pct")},
        **{k: tim.get(k) for k in ("success_rate", "achieved_frequency_hz", "jitter_p95_ms")},
        "git_commit": env.get("git_commit"),
        "ci_run": (env.get("ci") or {}).get("run_number"),
        "tags": run.metadata.get("tags", []),
    }


def _pct_change(base: Optional[float], value: Optional[float]) -> Optional[float]:
    if base in (None, 0) or value is None:
        return None
    return (value - base) / abs(base) * 100.0


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=False, default=str) + "\n"


def _samples_csv(samples: List[Sample]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=SAMPLE_FIELDS, lineterminator="\n")
    writer.writeheader()
    for sample in samples:
        writer.writerow({k: ("" if v is None else v) for k, v in sample.to_dict().items()})
    return buffer.getvalue()
