"""Clocks used by the scheduler and the simulated bus.

``FakeClock`` makes timing logic deterministic in tests: sleeping just moves
time forward. ``MonotonicClock`` is the plain wall clock; the high-precision
Windows clock for real hardware arrives with the scheduler (task 1.5).
"""

from __future__ import annotations

import threading
import time
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float:
        """Seconds on a monotonic time base."""
        ...

    def sleep_until(self, t: float) -> None:
        """Block until ``now() >= t`` (returns at once if already past)."""
        ...


class MonotonicClock:
    def now(self) -> float:
        return time.perf_counter()

    def sleep_until(self, t: float) -> None:
        remaining = t - time.perf_counter()
        if remaining > 0:
            time.sleep(remaining)


class FakeClock:
    """Manually driven clock. ``sleep_until`` jumps forward instead of waiting."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = start
        self._lock = threading.Lock()

    def now(self) -> float:
        with self._lock:
            return self._now

    def sleep_until(self, t: float) -> None:
        with self._lock:
            self._now = max(self._now, t)

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("time cannot go backwards")
        with self._lock:
            self._now += seconds
