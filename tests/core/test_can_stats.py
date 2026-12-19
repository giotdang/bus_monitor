"""Phase 4, task 4.6: statistics and bus load for CAN networks."""

import pytest

from bm_core.stats import Stats
from bm_core.types import CanEvent, CanEventKind


def frames(count: int, period_us: int, **kw: object) -> list[CanEvent]:
    return [
        CanEvent(i * period_us, CanEventKind.FRAME, can_id=0x123, **kw)  # type: ignore[arg-type]
        for i in range(count)
    ]


def test_can_bus_load_at_500k() -> None:
    stats = Stats.for_can(500_000)
    stats.update(frames(1001, 1000, data=bytes(8)))  # 1000 frames per second
    snap = stats.snapshot()
    expected = 1000 * (47 + 64) * 1.2 / 500_000
    assert snap.bus_load == pytest.approx(expected, rel=0.01)
    assert snap.frames_per_s == pytest.approx(1000, rel=0.01)
    assert snap.errors == 0


def test_can_extended_frames_take_longer() -> None:
    std = Stats.for_can(500_000)
    ext = Stats.for_can(500_000)
    std.update(frames(1001, 1000, data=bytes(8)))
    ext.update(frames(1001, 1000, data=bytes(8), extended=True))
    ratio = ext.snapshot().bus_load / std.snapshot().bus_load
    assert ratio == pytest.approx((67 + 64) / (47 + 64), rel=0.01)


def test_can_fd_brs_counts_data_phase_at_data_bitrate() -> None:
    slow = Stats.for_can(500_000, 2_000_000)
    fast = Stats.for_can(500_000, 2_000_000)
    slow.update(frames(1001, 1000, data=bytes(64), fd=True))
    fast.update(frames(1001, 1000, data=bytes(64), fd=True, brs=True))
    data_bits = 9 + 8 * 64 + 21  # ESI + DLC + stuff count, data, CRC-21
    nominal_bits = 30  # arbitration and control, then delimiters, ACK, EOF, IFS
    expected_fast = 1000 * 1.2 * (nominal_bits / 500_000 + data_bits / 2_000_000)
    expected_slow = 1000 * 1.2 * (nominal_bits + data_bits) / 500_000
    assert fast.snapshot().bus_load == pytest.approx(expected_fast, rel=0.01)
    assert slow.snapshot().bus_load == pytest.approx(min(1.0, expected_slow), rel=0.01)


def test_can_error_frames_count_as_errors_and_take_20_bits() -> None:
    stats = Stats.for_can(500_000)
    stats.update(
        [CanEvent(i * 1000, CanEventKind.ERROR_FRAME) for i in range(1001)]
        + [CanEvent(1_000_001, CanEventKind.BUS_OFF)]
    )
    snap = stats.snapshot()
    assert snap.errors == 1002
    assert snap.errors_by_kind[CanEventKind.ERROR_FRAME] == 1001
    assert snap.frames == 0
    assert snap.bus_load == pytest.approx(1000 * 20 / 500_000, rel=0.02)
    stats.reset()
    assert stats.snapshot().total_events == 0
    assert Stats.for_can(500_000).snapshot().bus_load == 0
