"""Task 1.4: clocks."""

import pytest

from lin_core.clock import FakeClock, MonotonicClock


def test_fake_clock_sleep_jumps_forward() -> None:
    clock = FakeClock(start=1.0)
    clock.sleep_until(1.5)
    assert clock.now() == 1.5
    clock.sleep_until(1.2)  # already past: no change
    assert clock.now() == 1.5
    clock.advance(0.25)
    assert clock.now() == 1.75


def test_fake_clock_rejects_backwards() -> None:
    with pytest.raises(ValueError, match="backwards"):
        FakeClock().advance(-1)


def test_monotonic_clock_sleeps() -> None:
    clock = MonotonicClock()
    start = clock.now()
    clock.sleep_until(start + 0.01)
    assert clock.now() >= start + 0.01
    clock.sleep_until(start)  # past: returns immediately
