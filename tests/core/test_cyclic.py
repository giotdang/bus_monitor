"""Phase 3, task 3.2: periodic CAN frames on absolute deadlines."""

import threading
import time

import pytest

from bm_core.can import CanTx
from bm_core.can.cyclic import CyclicSender
from bm_core.clock import FakeClock, MonotonicClock


class Recorder:
    def __init__(self, clock: FakeClock | MonotonicClock) -> None:
        self.clock = clock
        self.sent: list[tuple[float, CanTx]] = []
        self.fail_ids: set[int] = set()

    def __call__(self, tx: CanTx) -> None:
        if tx.can_id in self.fail_ids:
            raise RuntimeError("tx queue full")
        self.sent.append((self.clock.now(), tx))


def make() -> tuple[CyclicSender, Recorder, FakeClock, list[tuple[int, Exception]]]:
    clock = FakeClock()
    rec = Recorder(clock)
    errors: list[tuple[int, Exception]] = []
    sender = CyclicSender(rec, clock, on_error=lambda h, e: errors.append((h, e)))
    return sender, rec, clock, errors


def run_until(sender: CyclicSender, clock: FakeClock, t: float) -> None:
    while (due := sender.next_deadline()) is not None and due <= t + 1e-12:
        sender.step()
    clock.sleep_until(t)


def test_period_is_absolute_and_does_not_drift() -> None:
    sender, rec, clock, _ = make()
    sender.add(CanTx(0x100, b"\x01"), 10)
    run_until(sender, clock, 0.995)
    assert len(rec.sent) == 100
    for n in (0, 1, 50, 99):
        assert rec.sent[n][0] == pytest.approx(n * 0.010, abs=1e-9)


def test_update_data_takes_effect_next_cycle_without_phase_shift() -> None:
    sender, rec, clock, _ = make()
    handle = sender.add(CanTx(0x100, b"\x01"), 10)
    run_until(sender, clock, 0.0251)
    sender.update(handle, CanTx(0x100, b"\x02"))
    run_until(sender, clock, 0.0451)
    times = [round(t, 9) for t, _ in rec.sent]
    assert times == [0.0, 0.01, 0.02, 0.03, 0.04]
    assert [tx.data for _, tx in rec.sent] == [b"\x01"] * 3 + [b"\x02"] * 2


def test_two_rows_with_different_periods() -> None:
    sender, rec, clock, _ = make()
    sender.add(CanTx(0x100), 10)
    sender.add(CanTx(0x200), 25)
    run_until(sender, clock, 0.0999)
    ids = [tx.can_id for _, tx in rec.sent]
    assert ids.count(0x100) == 10
    assert ids.count(0x200) == 4
    times = [t for t, _ in rec.sent]
    assert times == sorted(times)


def test_send_error_stops_only_that_row() -> None:
    sender, rec, clock, errors = make()
    good = sender.add(CanTx(0x100), 10)
    bad = sender.add(CanTx(0x200), 10)
    rec.fail_ids.add(0x200)
    run_until(sender, clock, 0.0451)
    assert [h for h, _ in errors] == [bad]
    assert not sender.enabled(bad)
    assert sender.enabled(good)
    assert [tx.can_id for _, tx in rec.sent] == [0x100] * 5


def test_period_range() -> None:
    sender, _, _, _ = make()
    with pytest.raises(ValueError, match="period"):
        sender.add(CanTx(1), 0.5)
    with pytest.raises(ValueError, match="period"):
        sender.add(CanTx(1), 10_001)


def test_disabled_row_does_not_send_and_restarts_on_its_own_grid() -> None:
    sender, rec, clock, _ = make()
    handle = sender.add(CanTx(0x100), 10, enabled=False)
    run_until(sender, clock, 0.05)
    assert rec.sent == []
    sender.set_enabled(handle, True)
    run_until(sender, clock, 0.0701)
    assert [round(t, 9) for t, _ in rec.sent] == [0.05, 0.06, 0.07]


def test_stop_all_stops_sending_on_the_thread() -> None:
    clock = MonotonicClock()
    rec = Recorder(clock)
    sender = CyclicSender(rec, clock)
    sender.add(CanTx(0x100), 2)
    sender.start()
    time.sleep(0.05)
    sender.stop_all()
    count = len(rec.sent)
    assert count > 5
    time.sleep(0.03)
    assert len(rec.sent) == count
    assert not sender.running
    assert threading.active_count() >= 1


def test_step_records_why_a_row_was_switched_off() -> None:
    from bm_core.can.bus import SendRejected

    clock = FakeClock()

    def send(_tx: CanTx) -> None:
        raise SendRejected("listen-only, sending is off")

    sender = CyclicSender(send, clock)
    handle = sender.add(CanTx(0x1A0, bytes(8)), 10)
    assert sender.error(handle) is None
    sender.step()
    assert sender.enabled(handle) is False
    error = sender.error(handle)
    assert isinstance(error, SendRejected)
    assert "listen-only" in str(error)
    sender.set_enabled(handle, True)
    assert sender.error(handle) is None  # switching the row on again clears it
