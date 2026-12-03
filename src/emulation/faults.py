"""Error simulation (BON-1): a fault-injecting TCP proxy in front of a device.

    framework  --TCP-->  FaultProxy (injects faults)  --TCP-->  emulator or real device

Why a proxy: faults happen on the real network path (real timeouts, resets, empty and corrupted
replies), the existing emulators stay untouched (CON-1), and the same proxy works in front of
real hardware. Every injected fault is counted, so tests can check that the framework classified
each one correctly.

Fault types and what the framework is expected to record:

    delay       extra latency before replying            -> higher latency / jitter (still ok)
    timeout     hold the connection, never reply           -> connection_error (client timeout)
    reset       abort the connection (TCP RST)             -> connection_error (retried if enabled)
    drop        close without a reply                      -> protocol_error (empty response)
    error       reply "ERROR: simulated fault"             -> protocol_error (rejected)
    garbage     reply non-numeric bytes                    -> protocol_error (non-numeric)
    nan         reply "nan"                                -> protocol_error (non-finite)
    spike       multiply the real reading by spike_factor  -> ok, flagged out of range / outlier
    outage      requests [outage_after, outage_after + outage_length) are reset
"""
from __future__ import annotations

import logging
import random
import socket
import struct
import sys
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, fields
from typing import Any, Dict, Optional

from src.core.models import AmmeterSpec
from src.utils.config import ConfigError

log = logging.getLogger(__name__)

# Mutually exclusive per-request faults, drawn with one random number per request.
EXCLUSIVE_FAULTS = ("timeout", "reset", "drop", "error", "garbage", "nan", "spike")
GARBAGE_REPLY = b"#\x00garbled\xff"
# struct linger {on, seconds=0} makes close() send RST: two u_short on Windows, two int elsewhere.
LINGER_ABORT = struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0)


@dataclass(frozen=True)
class FaultProfile:
    delay_ms: float = 0.0
    delay_jitter_ms: float = 0.0
    timeout_rate: float = 0.0
    reset_rate: float = 0.0
    drop_rate: float = 0.0
    error_rate: float = 0.0
    garbage_rate: float = 0.0
    nan_rate: float = 0.0
    spike_rate: float = 0.0
    spike_factor: float = 10.0
    outage_after: Optional[int] = None
    outage_length: int = 0
    hold_s: float = 10.0          # how long a "timeout" fault keeps the connection silent

    @classmethod
    def from_config(cls, raw: Optional[Dict[str, Any]], name: str = "profile") -> "FaultProfile":
        raw = dict(raw or {})
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ConfigError(f"Fault profile '{name}': unknown setting(s) {', '.join(unknown)}")
        profile = cls(**raw)
        profile.validate(name)
        return profile

    def validate(self, name: str = "profile") -> None:
        for fault in EXCLUSIVE_FAULTS:
            rate = getattr(self, f"{fault}_rate")
            if not 0.0 <= rate <= 1.0:
                raise ConfigError(f"Fault profile '{name}': {fault}_rate must be in [0, 1], got {rate}")
        total = sum(getattr(self, f"{fault}_rate") for fault in EXCLUSIVE_FAULTS)
        if total > 1.0 + 1e-9:
            raise ConfigError(f"Fault profile '{name}': fault rates add up to {total:g} (> 1)")
        if self.delay_ms < 0 or self.delay_jitter_ms < 0 or self.hold_s <= 0:
            raise ConfigError(f"Fault profile '{name}': delays must be >= 0 and hold_s > 0")
        if self.outage_after is not None and (self.outage_after < 0 or self.outage_length < 1):
            raise ConfigError(f"Fault profile '{name}': outage needs outage_after >= 0 and outage_length >= 1")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class FaultProxy:
    """Listens on its own port and forwards each request to ``upstream`` - or injects a fault."""

    def __init__(self, upstream: AmmeterSpec, profile: FaultProfile, seed: Optional[int] = None,
                 host: str = "127.0.0.1", port: int = 0, upstream_timeout: float = 5.0):
        self.upstream = upstream
        self.profile = profile
        self.host = host
        self.port = port
        self.upstream_timeout = upstream_timeout
        self.injected: Counter = Counter()     # fault name -> times injected
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._request_number = 0
        self._stop = threading.Event()
        self._server: Optional[socket.socket] = None

    @property
    def spec(self) -> AmmeterSpec:
        """The device as seen through the proxy: same contract, the proxy's port."""
        return AmmeterSpec(self.upstream.name, self.host, self.port, self.upstream.command,
                           self.upstream.unit, self.upstream.expected_range, self.upstream.method)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> "FaultProxy":
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.bind((self.host, self.port))
        self._server.listen()
        self._server.settimeout(0.2)
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._serve, name=f"fault-proxy-{self.upstream.name}", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def __enter__(self) -> "FaultProxy":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ------------------------------------------------------------------ fault decision
    def _next_fault(self) -> str:
        """Which fault (or 'none') applies to the next request. Thread-safe, reproducible."""
        with self._lock:
            number = self._request_number
            self._request_number += 1
            p = self.profile
            if p.outage_after is not None and p.outage_after <= number < p.outage_after + p.outage_length:
                return "outage"
            draw = self._rng.random()
            threshold = 0.0
            for fault in EXCLUSIVE_FAULTS:
                threshold += getattr(p, f"{fault}_rate")
                if draw < threshold:
                    return fault
            return "none"

    def _delay(self) -> float:
        with self._lock:
            jitter = self._rng.uniform(-1, 1) * self.profile.delay_jitter_ms
        return max(0.0, self.profile.delay_ms + jitter) / 1000.0

    # ------------------------------------------------------------------ serving
    def _serve(self) -> None:
        with self._server:
            while not self._stop.is_set():
                try:
                    conn, _ = self._server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                # One thread per connection: a held ("timeout") connection must not block others.
                threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        fault = self._next_fault()
        with self._lock:
            self.injected[fault] += 1
        try:
            if fault in ("reset", "outage"):
                # SO_LINGER with timeout 0 makes close() send RST: a hard connection failure.
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, LINGER_ABORT)
                conn.close()
                return
            request = self._read_request(conn)
            if fault == "timeout":
                self._stop.wait(self.profile.hold_s)          # silent until the client gives up
                return
            delay = self._delay()
            if delay:
                time.sleep(delay)
            if fault == "drop":
                return
            if fault == "error":
                conn.sendall(b"ERROR: simulated fault")
            elif fault == "garbage":
                conn.sendall(GARBAGE_REPLY)
            elif fault == "nan":
                conn.sendall(b"nan")
            else:
                reply = self._forward(request)
                if fault == "spike":
                    reply = str(float(reply) * self.profile.spike_factor).encode("utf-8")
                conn.sendall(reply)
        except (OSError, ValueError) as exc:
            log.debug("fault proxy %s: %s", self.upstream.name, exc)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _read_request(conn: socket.socket) -> bytes:
        """The client half-closes after its command, so read until EOF (bounded)."""
        conn.settimeout(2.0)
        data = b""
        while len(data) < 4096:
            chunk = conn.recv(1024)
            if not chunk:
                break
            data += chunk
        return data

    def _forward(self, request: bytes) -> bytes:
        with socket.create_connection((self.upstream.host, self.upstream.port)) as upstream:
            upstream.settimeout(self.upstream_timeout)
            upstream.sendall(request)
            upstream.shutdown(socket.SHUT_WR)
            chunks = []
            while chunk := upstream.recv(1024):
                chunks.append(chunk)
        return b"".join(chunks)


def start_fault_proxies(specs: Dict[str, AmmeterSpec], assignments: Dict[str, str],
                        profiles: Dict[str, FaultProfile], seed: Optional[int] = None) -> Dict[str, FaultProxy]:
    """Start one proxy per ammeter that has a profile assigned. Returns {ammeter: proxy}."""
    proxies = {}
    for index, (ammeter, profile_name) in enumerate(assignments.items()):
        if ammeter not in specs:
            raise ConfigError(f"error_simulation: unknown ammeter '{ammeter}'")
        if profile_name not in profiles:
            raise ConfigError(f"error_simulation: unknown fault profile '{profile_name}' "
                              f"(defined: {', '.join(profiles) or 'none'})")
        proxies[ammeter] = FaultProxy(specs[ammeter], profiles[profile_name],
                                      seed=None if seed is None else seed + index).start()
    return proxies
