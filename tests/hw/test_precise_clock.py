"""Task 1.5: PreciseClock sanity (real timing; bounds are loose on purpose)."""

import statistics
import time

from lin_hw.precise_clock import PreciseClock, boost_current_thread


def test_precise_clock_hits_deadlines() -> None:
    lateness: list[float] = []
    with PreciseClock() as clock:
        boost_current_thread()
        t = clock.now()
        for _ in range(40):
            t += 0.005
            clock.sleep_until(t)
            lateness.append(clock.now() - t)
    assert min(lateness) >= 0
    # Busy-waiting the last 2 ms keeps typical lateness well under a millisecond.
    assert statistics.median(lateness) < 0.001
    assert max(lateness) < 0.050  # shared CI runners can be preempted


def test_past_deadline_returns_immediately() -> None:
    clock = PreciseClock()
    start = time.perf_counter()
    clock.sleep_until(start - 1)
    assert time.perf_counter() - start < 0.01
