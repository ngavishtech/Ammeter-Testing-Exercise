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
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from src import __version__
from src.analysis.acceptance import evaluate, summarize
from src.core.models import RunResult
from src.devices.ammeter import Ammeter, build_ammeters
from src.devices.registry import load_ammeter_specs, select_ammeters
from src.emulation.faults import FaultProfile, FaultProxy, start_fault_proxies
from src.emulation.manager import EmulatorManager
from src.reporting import plots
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
        analysis = self.config.get("analysis") or {}
        self.control_sigma = float(analysis.get("control_limit_sigma", 3))
        visualization = analysis.get("visualization") or {}
        self.plots_enabled = bool(visualization.get("enabled", False)) and plots.available()
        if visualization.get("enabled") and not self.plots_enabled:
            log.warning("Visualization enabled but matplotlib is not installed "
                        "(pip install -r requirements-viz.txt) - continuing without charts")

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

        # Error simulation (BON-1): validated up front, proxies started with the devices.
        sim = self.config.get("error_simulation") or {}
        self.error_simulation = bool(sim.get("enabled", False))
        self.fault_seed = sim.get("seed")
        self.fault_profiles: Dict[str, FaultProfile] = {
            name: FaultProfile.from_config(raw, name) for name, raw in (sim.get("profiles") or {}).items()}
        apply = dict(sim.get("apply") or {}) if self.error_simulation else {}
        if "all" in apply:                                   # "all" = every configured ammeter
            apply = {**{name: apply["all"] for name in self.specs}, **{k: v for k, v in apply.items() if k != "all"}}
        self.fault_assignments: Dict[str, str] = apply
        for ammeter, profile in self.fault_assignments.items():
            select_ammeters(self.specs, [ammeter])
            if profile not in self.fault_profiles:
                raise ConfigError(f"error_simulation.apply: unknown fault profile '{profile}' for '{ammeter}' "
                                  f"(defined: {', '.join(self.fault_profiles) or 'none'})")
        self._proxies: Dict[str, FaultProxy] = {}

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> "AmmeterTestFramework":
        """Start the emulators (if ``emulators.autostart``) and build the device clients."""
        if self._ammeters is None:
            if self.autostart:
                self._manager = EmulatorManager.from_config(self.specs, self.emulator_cfg)
                self.specs = self._manager.start()
            if self.fault_assignments:
                self._proxies = start_fault_proxies(self.specs, self.fault_assignments,
                                                    self.fault_profiles, self.fault_seed)
                self.specs = {**self.specs, **{name: proxy.spec for name, proxy in self._proxies.items()}}
            self._ammeters = build_ammeters(self.specs, self.config.get("client"))
        return self

    def close(self) -> None:
        for proxy in self._proxies.values():
            proxy.stop()
        self._proxies = {}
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

        proxy = self._proxies.get(ammeter_type)
        injected_before = Counter(proxy.injected) if proxy else Counter()
        sampling = self.sampler.run(self._ammeters[ammeter_type], plan)
        fault_info = None
        if proxy:
            injected = Counter(proxy.injected)
            injected.subtract(injected_before)
            fault_info = {"profile": self.fault_assignments[ammeter_type],
                          "settings": proxy.profile.to_dict(),
                          "upstream_port": proxy.upstream.port,
                          "injected": {k: v for k, v in sorted(injected.items()) if v}}
            tags = list(tags or []) + [f"faults:{self.fault_assignments[ammeter_type]}"]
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
            "error_simulation": fault_info,
            "plots": ["plots/run_overview.png"] if (self.plots_enabled and save) else [],
            "environment": environment(),
            "config_hash": config_hash(self.config),
            "config": self.config,
        }
        run = RunResult(run_id=run_id, ammeter=ammeter_type, status=status, metadata=metadata,
                        summary=summary, checks=checks, samples=sampling.samples)
        if save:
            self.store.save(run)
            if self.plots_enabled:
                try:
                    plots.plot_run(run, self.store.run_dir(run_id) / "plots" / "run_overview.png")
                except Exception:          # a chart must never lose a measured run
                    log.exception("Could not render the chart for run %s", run_id)
        log.info("Run %s finished: %s", run_id, status.value)
        return run

    def run_all(self, ammeter_types: Optional[Iterable[str]] = None,
                plan: Optional[SamplingPlan] = None, save: bool = True,
                tags: Optional[Iterable[str]] = None) -> Dict[str, RunResult]:
        names = select_ammeters(self.specs, ammeter_types)
        return {name: self.run(name, plan, save=save, tags=tags) for name in names}


__all__ = ["AmmeterTestFramework", "ConfigError"]
