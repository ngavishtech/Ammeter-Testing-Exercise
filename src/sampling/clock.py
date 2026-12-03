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
    """``perf_counter`` is monotonic and high-resolution on every OS.

    ``time.time()`` is neither: it can jump (NTP) and ticks every 15.6 ms on Windows.
    """

    def now(self) -> float:
        return time.perf_counter()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)
