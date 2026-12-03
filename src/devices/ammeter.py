"""Unified measurement interface (API-1).

The rest of the framework only knows ``Ammeter.read() -> float``. Whether the device is an
emulator on localhost, real hardware behind a gateway, or a test double makes no difference to
the sampler, the analysis or the reports.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Dict, Optional

from Ammeters.client import AmmeterConnectionError, request_current_from_ammeter
from src.core.models import AmmeterSpec


class Ammeter(ABC):
    """A device that returns one current reading (in ``spec.unit``) per ``read()`` call."""

    def __init__(self, spec: AmmeterSpec):
        self.spec = spec

    @property
    def name(self) -> str:
        return self.spec.name

    @abstractmethod
    def read(self) -> float:
        """Return one reading. Raises ``Ammeters.client.AmmeterError`` subclasses on failure."""


class SocketAmmeter(Ammeter):
    """Ammeter reached over the emulators' TCP request/response protocol."""

    def __init__(self, spec: AmmeterSpec, timeout: float = 2.0,
                 connect_timeout: Optional[float] = None, retries: int = 0,
                 retry_delay: float = 0.05):
        super().__init__(spec)
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.retries = retries
        self.retry_delay = retry_delay
        self._command = spec.command.encode("utf-8")

    def read(self) -> float:
        # Only connection problems are retried: they can be transient. A protocol error (the
        # device answered with garbage or rejected the command) is deterministic, so retrying
        # would only hide it.
        for attempt in range(self.retries + 1):
            try:
                return request_current_from_ammeter(self.spec.port, self._command,
                                                    host=self.spec.host, timeout=self.timeout,
                                                    connect_timeout=self.connect_timeout)
            except AmmeterConnectionError:
                if attempt == self.retries:
                    raise
                time.sleep(self.retry_delay)
        raise AssertionError("unreachable")  # pragma: no cover


def build_ammeters(specs: Dict[str, AmmeterSpec], client_cfg: Optional[dict] = None) -> Dict[str, Ammeter]:
    """Create one ``Ammeter`` per spec. This is the single place to plug in other transports."""
    cfg = client_cfg or {}
    return {
        name: SocketAmmeter(spec,
                            timeout=float(cfg.get("timeout_seconds", 2.0)),
                            connect_timeout=cfg.get("connect_timeout_seconds"),
                            retries=int(cfg.get("retries", 0)),
                            retry_delay=float(cfg.get("retry_delay_seconds", 0.05)))
        for name, spec in specs.items()
    }
