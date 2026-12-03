"""Lifecycle of the emulator fleet: start, wait until listening, stop."""
from __future__ import annotations

import threading
from typing import Dict, Optional, Type

from Ammeters.base_ammeter import AmmeterEmulatorBase
from Ammeters.Circutor_Ammeter import CircutorAmmeter
from Ammeters.Entes_Ammeter import EntesAmmeter
from Ammeters.Greenlee_Ammeter import GreenleeAmmeter
from src.core.models import AmmeterSpec
from src.utils.config import ConfigError

# Maps the names used in config.yaml to the emulator implementations.
EMULATOR_CLASSES: Dict[str, Type[AmmeterEmulatorBase]] = {
    "greenlee": GreenleeAmmeter,
    "entes": EntesAmmeter,
    "circutor": CircutorAmmeter,
}


class EmulatorManager:
    """Starts one emulator per spec on a daemon thread.

    ``start()`` returns the specs with the real ports, so port ``0`` (OS-assigned) can be used in
    tests to avoid port collisions. Usable as a context manager.
    """

    def __init__(self, specs: Dict[str, AmmeterSpec], seed: Optional[int] = None,
                 startup_timeout: float = 5.0, connection_timeout: float = 2.0):
        unknown = sorted(set(specs) - set(EMULATOR_CLASSES))
        if unknown:
            raise ConfigError(f"No emulator implementation for ammeter(s): {', '.join(unknown)} "
                              f"(known: {', '.join(EMULATOR_CLASSES)})")
        self.specs = dict(specs)
        self.seed = seed
        self.startup_timeout = startup_timeout
        self.connection_timeout = connection_timeout
        self.emulators: Dict[str, AmmeterEmulatorBase] = {}

    @classmethod
    def from_config(cls, specs: Dict[str, AmmeterSpec], emulator_cfg: Optional[dict],
                    seed: Optional[int] = None) -> "EmulatorManager":
        cfg = emulator_cfg or {}
        return cls(specs, seed=seed if seed is not None else cfg.get("seed"),
                   startup_timeout=float(cfg.get("startup_timeout_seconds", 5)),
                   connection_timeout=float(cfg.get("connection_timeout_seconds", 2)))

    def start(self) -> Dict[str, AmmeterSpec]:
        for index, (name, spec) in enumerate(self.specs.items()):
            emulator = EMULATOR_CLASSES[name](
                port=spec.port, host=spec.host,
                seed=None if self.seed is None else self.seed + index,  # distinct but reproducible
                connection_timeout=self.connection_timeout)
            threading.Thread(target=emulator.start_server, name=name, daemon=True).start()
            self.emulators[name] = emulator
        try:
            for emulator in self.emulators.values():
                emulator.wait_until_ready(self.startup_timeout)
        except (OSError, TimeoutError):
            self.stop()                                   # don't leave half the fleet running
            raise
        self.specs = {name: spec.with_port(self.emulators[name].port)
                      for name, spec in self.specs.items()}
        return dict(self.specs)

    def stop(self) -> None:
        for emulator in self.emulators.values():
            emulator.stop()

    def __enter__(self) -> Dict[str, AmmeterSpec]:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
