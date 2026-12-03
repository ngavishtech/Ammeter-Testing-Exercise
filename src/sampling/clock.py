"""Time source for the sampler. Injected so tests can use a deterministic fake clock."""
from __future__ import annotations

import time

try:
    from typing import Protocol
except ImportError:  # pragma: no cover - Python < 3.8
    Protocol = object


class Clock(Protocol):
    def now(self) -> float:
        """Monotonic time in seconds (only differences are meaningful)."""

    def sleep(self, seconds: float) -> None:
        """Block for ``seconds``."""


class MonotonicClock:
    """High-resolution monotonic clock with a precise sleep.

    ``perf_counter`` is monotonic and high-resolution on every OS; ``time.time()`` is neither
    (it can jump with NTP and ticks every 15.6 ms on Windows).

    ``time.sleep(x)`` may return late: the OS is allowed to delay ("coalesce") timers, and on
    macOS - especially virtualized CI runners - a 90 ms sleep was measured returning 40-70 ms
    late, and even 5 ms timers slipped by ~10 ms there. The slack grows with the timer length, so
    ``sleep`` waits in 1 ms chunks (``max_chunk_s``) and busy-waits only the final ``spin_s``.
    Cost: measured 3-5 % of one CPU core while waiting - negligible for a measurement tool.
    """

    def __init__(self, max_chunk_s: float = 0.001, spin_s: float = 0.001):
        self.max_chunk_s = max_chunk_s
        self.spin_s = spin_s

    def now(self) -> float:
        return time.perf_counter()

    def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        deadline = time.perf_counter() + seconds
        while True:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return
            if remaining > self.spin_s:
                time.sleep(min(remaining - self.spin_s, self.max_chunk_s))
            # else: busy-wait the last spin_s for sub-millisecond precision
