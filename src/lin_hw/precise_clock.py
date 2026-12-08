"""High-precision clock for the scheduler thread on real hardware.

On Windows the default timer resolution is ~15.6 ms, far too coarse for LIN
slots. ``PreciseClock`` raises it to 1 ms with ``timeBeginPeriod`` while in
use, sleeps until shortly before the deadline and busy-waits the rest on
``perf_counter``. On other systems it only does the sleep + busy-wait part.
"""

from __future__ import annotations

import ctypes
import sys
import time

#: Busy-wait this long before each deadline instead of sleeping.
SPIN_S = 0.002


class PreciseClock:
    def __init__(self, spin_s: float = SPIN_S) -> None:
        self._spin_s = spin_s
        self._period_set = False

    def __enter__(self) -> PreciseClock:
        self.begin()
        return self

    def __exit__(self, *exc: object) -> None:
        self.end()

    def begin(self) -> None:
        if sys.platform == "win32" and not self._period_set:
            ctypes.windll.winmm.timeBeginPeriod(1)
            self._period_set = True

    def end(self) -> None:
        if sys.platform == "win32" and self._period_set:
            ctypes.windll.winmm.timeEndPeriod(1)
            self._period_set = False

    def now(self) -> float:
        return time.perf_counter()

    def sleep_until(self, t: float) -> None:
        coarse = t - self._spin_s - time.perf_counter()
        if coarse > 0:
            time.sleep(coarse)
        while time.perf_counter() < t:
            pass


def boost_current_thread() -> None:
    """Raise the calling thread to time-critical priority (Windows only, best effort)."""
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    thread_priority_time_critical = 15
    kernel32.SetThreadPriority(kernel32.GetCurrentThread(), thread_priority_time_critical)
