"""Unified testing interface (API-1, API-2).

One object, one call per device type, one result schema::

    with AmmeterTestFramework() as framework:
        result = framework.run_test("greenlee")      # -> Dict (RunResult.to_dict())
        results = framework.run_all()                 # -> {name: RunResult}

Each run: sample (SAM) -> analyze (ANA) -> verdict -> archive (RES). Everything is driven by
``config/config.yaml``; ``overrides`` (same structure) let the CLI and tests change any part.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from src import __version__
from src.analysis.acceptance import evaluate, summarize
from src.core.models import RunResult
from src.devices.ammeter import Ammeter, build_ammeters
from src.devices.registry import load_ammeter_specs, select_ammeters
from src.emulation.manager import EmulatorManager
from src.sampling.clock import Clock
from src.sampling.plan import SamplingPlan
from src.sampling.sampler import Sampler
from src.storage.metadata import config_hash, environment
from src.storage.result_store import ResultStore
from src.utils.config import PROJECT_ROOT, ConfigError, deep_merge, load_config

log = logging.getLogger(__name__)


class AmmeterTestFramework:
    def __init__(self, config_path: str = "config/config.yaml", overrides: Optional[dict] = None,
                 results_dir: Optional[str] = None, clock: Optional[Clock] = None):
        self.config = deep_merge(load_config(config_path), overrides or {})
        self.specs = load_ammeter_specs(self.config)
        testing = self.config.get("testing") or {}
        self.plan = SamplingPlan.from_config(testing.get("sampling"))
        self.acceptance = testing.get("acceptance") or {}
        self.control_sigma = float((self.config.get("analysis") or {}).get("control_limit_sigma", 3))

        results = self.config.get("result_management") or {}
        root = Path(results_dir or os.environ.get("AMMETER_RESULTS_DIR")
                    or results.get("results_dir") or "results")
        self.store = ResultStore(root if root.is_absolute() else PROJECT_ROOT / root)
        self.tags: List[str] = list(results.get("tags") or [])

        self.emulator_cfg = self.config.get("emulators") or {}
        self.autostart = bool(self.emulator_cfg.get("autostart", True))
        self.sampler = Sampler(clock)
        self._manager: Optional[EmulatorManager] = None
        self._ammeters: Optional[Dict[str, Ammeter]] = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> "AmmeterTestFramework":
        """Start the emulators (if ``emulators.autostart``) and build the device clients."""
        if self._ammeters is None:
            if self.autostart:
                self._manager = EmulatorManager.from_config(self.specs, self.emulator_cfg)
                self.specs = self._manager.start()
            self._ammeters = build_ammeters(self.specs, self.config.get("client"))
        return self

    def close(self) -> None:
        if self._manager is not None:
            self._manager.stop()
            self._manager = None
        self._ammeters = None

    def __enter__(self) -> "AmmeterTestFramework":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ API
    @property
    def ammeter_types(self) -> List[str]:
        return list(self.specs)

    def run_test(self, ammeter_type: str, plan: Optional[SamplingPlan] = None) -> Dict:
        """Run one test on one ammeter type and return the result as a plain dict."""
        return self.run(ammeter_type, plan).to_dict()

    def run(self, ammeter_type: str, plan: Optional[SamplingPlan] = None, save: bool = True,
            tags: Optional[Iterable[str]] = None) -> RunResult:
        select_ammeters(self.specs, [ammeter_type])          # clear error for unknown names
        self.start()
        plan = plan or self.plan
        spec = self.specs[ammeter_type]
        run_id = self.store.new_run_id(ammeter_type)
        log.info("Run %s: %d readings at %g Hz", run_id, plan.measurements_count, plan.sampling_frequency_hz)

        sampling = self.sampler.run(self._ammeters[ammeter_type], plan)
        summary = summarize(spec, sampling, self.control_sigma)
        status, checks = evaluate(summary, sampling.aborted, self.acceptance)
        metadata = {
            "run_id": run_id,
            "ammeter": ammeter_type,
            "framework_version": __version__,
            "started_at_utc": sampling.started_at_utc,
            "finished_at_utc": sampling.finished_at_utc,
            "elapsed_s": sampling.elapsed_s,
            "spec": spec.to_dict(),
            "plan": plan.to_dict(),
            "acceptance": self.acceptance,
            "emulated": self.autostart,
            "seed": self.emulator_cfg.get("seed"),
            "tags": sorted(set(self.tags) | set(tags or [])),
            "environment": environment(),
            "config_hash": config_hash(self.config),
            "config": self.config,
        }
        run = RunResult(run_id=run_id, ammeter=ammeter_type, status=status, metadata=metadata,
                        summary=summary, checks=checks, samples=sampling.samples)
        if save:
            self.store.save(run)
        log.info("Run %s finished: %s", run_id, status.value)
        return run

    def run_all(self, ammeter_types: Optional[Iterable[str]] = None,
                plan: Optional[SamplingPlan] = None, save: bool = True,
                tags: Optional[Iterable[str]] = None) -> Dict[str, RunResult]:
        names = select_ammeters(self.specs, ammeter_types)
        return {name: self.run(name, plan, save=save, tags=tags) for name in names}


__all__ = ["AmmeterTestFramework", "ConfigError"]
