"""Task 1.5: schedule-table runner."""

import threading
import time

import pytest

from lin_core.clock import FakeClock, MonotonicClock
from lin_core.ldf import ScheduleDef, Slot
from lin_core.scheduler import JitterStats, Scheduler, SlotInfo, periodic_table

TABLE_A = ScheduleDef("A", (Slot(0x10, 10, "F10"), Slot(0x20, 5, "F20"), Slot(0x11, 15, "F11")))
TABLE_B = ScheduleDef("B", (Slot(0x30, 20, "F30"),))


class Recorder:
    def __init__(self, clock: FakeClock | MonotonicClock) -> None:
        self.clock = clock
        self.sent: list[tuple[float, int]] = []

    def __call__(self, frame_id: int) -> None:
        self.sent.append((self.clock.now(), frame_id))


def make(clock: FakeClock) -> tuple[Scheduler, Recorder]:
    rec = Recorder(clock)
    return Scheduler(None, clock, send=rec), rec


def test_slots_in_order_on_absolute_deadlines() -> None:
    clock = FakeClock()
    sched, rec = make(clock)
    sched.start_sync(TABLE_A)
    for _ in range(3 * 1000):
        sched.step()
    ids = [fid for _, fid in rec.sent]
    assert ids[:6] == [0x10, 0x20, 0x11, 0x10, 0x20, 0x11]
    # Slot k of cycle n starts at n * 30 ms + offset(k); no drift after 1000 cycles.
    expected_offsets = [0.0, 0.010, 0.015]
    for n in (0, 1, 999):
        for k, offset in enumerate(expected_offsets):
            t, _ = rec.sent[3 * n + k]
            assert t == pytest.approx(n * 0.030 + offset, abs=1e-9)


def test_switch_happens_at_end_of_current_slot() -> None:
    clock = FakeClock()
    sched, rec = make(clock)
    sched.start_sync(TABLE_A)
    sched.step()  # 0x10 at 0 ms
    sched.switch(TABLE_B)
    info = sched.step()  # the 0x10 slot has ended: B starts here
    assert info.table == "B"
    assert info.frame_id == 0x30
    assert info.scheduled_s == pytest.approx(0.010)  # end of the 0x10 slot
    sched.step()
    assert [fid for _, fid in rec.sent] == [0x10, 0x30, 0x30]
    assert rec.sent[2][0] == pytest.approx(0.030)


def test_oneshot_goes_before_next_table_slot() -> None:
    clock = FakeClock()
    rec = Recorder(clock)
    sched = Scheduler(None, clock, send=rec, oneshot_delay_ms=4)
    sched.start_sync(TABLE_A)
    sched.step()  # 0x10
    sched._thread = threading.Thread()  # pretend running so the one-shot is queued
    sched._thread.start()
    sched._thread.join()
    with sched._lock:
        sched._oneshots.append(0x3C)
    info = sched.step()
    assert (info.frame_id, info.index, info.label) == (0x3C, -1, "one-shot")
    nxt = sched.step()
    assert nxt.frame_id == 0x20  # table resumes where it was
    assert nxt.scheduled_s == pytest.approx(0.010 + 0.004)


def test_oneshot_when_idle_is_sent_now() -> None:
    clock = FakeClock()
    sched, rec = make(clock)
    sched.add_oneshot(0x12)
    assert rec.sent == [(0.0, 0x12)]


def test_current_slot_and_callback() -> None:
    clock = FakeClock()
    seen: list[SlotInfo] = []
    sched = Scheduler(None, clock, on_slot=seen.append, send=lambda _: None)
    sched.start_sync(TABLE_A)
    sched.step()
    sched.step()
    assert sched.current is seen[-1]
    assert (seen[-1].index, seen[-1].label) == (1, "F20")


def test_resync_after_stall() -> None:
    clock = FakeClock()
    rec = Recorder(clock)

    def slow_send(frame_id: int) -> None:
        rec(frame_id)
        if len(rec.sent) == 2:
            clock.advance(0.100)  # PC stalls 100 ms during the second header

    sched = Scheduler(None, clock, send=slow_send)
    sched.start_sync(TABLE_A)
    for _ in range(4):
        sched.step()
    times = [t for t, _ in rec.sent]
    # The third slot was due at 15 ms; at 110 ms it is more than a slot late, so the
    # grid restarts from now and the next slot keeps its full length.
    assert times[2] == pytest.approx(0.110)
    assert times[3] == pytest.approx(0.110 + 0.015)
    summary = sched.stats.summary()
    assert summary is not None
    assert summary.resyncs == 1
    assert summary.max_us == pytest.approx(95_000)  # real lateness is still reported


def test_periodic_table() -> None:
    table = periodic_table(0x10, 50)
    assert [(s.frame_id, s.delay_ms) for s in table.slots] == [(0x10, 50)]
    with pytest.raises(ValueError, match="positive"):
        periodic_table(0x10, 0)


def test_rejects_bad_tables() -> None:
    sched = Scheduler(None, FakeClock(), send=lambda _: None)
    with pytest.raises(ValueError, match="no slots"):
        sched.start_sync(ScheduleDef("E", ()))
    with pytest.raises(ValueError, match="without delay"):
        sched.start_sync(ScheduleDef("Z", (Slot(0x10, 0, "F"),)))
    with pytest.raises(ValueError, match="bus or a send"):
        Scheduler(None, FakeClock())
    with pytest.raises(RuntimeError, match="no schedule"):
        sched.step()


def test_jitter_stats() -> None:
    stats = JitterStats(window=1000)
    assert stats.summary() is None
    for value in range(100):
        stats.add(float(value))
    summary = stats.summary()
    assert summary is not None
    assert (summary.count, summary.min_us, summary.max_us) == (100, 0.0, 99.0)
    assert summary.mean_us == pytest.approx(49.5)
    assert summary.p99_us == 99.0


# ----------------------------------------------------------------- threaded


def test_thread_runs_switches_and_stops() -> None:
    clock = MonotonicClock()
    rec = Recorder(clock)
    fast_a = ScheduleDef("FA", (Slot(0x10, 2, "a"), Slot(0x11, 2, "b")))
    fast_b = ScheduleDef("FB", (Slot(0x30, 2, "c"),))
    sched = Scheduler(None, clock, send=rec)
    sched.run(fast_a)
    assert sched.running
    time.sleep(0.05)
    sched.run(fast_b)  # run while running = switch
    time.sleep(0.05)
    sched.add_oneshot(0x3C)
    time.sleep(0.02)
    start = time.perf_counter()
    sched.stop()
    assert time.perf_counter() - start < 0.5
    assert not sched.running
    ids = [fid for _, fid in rec.sent]
    assert {0x10, 0x11} <= set(ids[:10])
    assert ids[-1] in (0x30, 0x3C)
    assert 0x3C in ids
    count = len(rec.sent)
    time.sleep(0.02)
    assert len(rec.sent) == count  # nothing after stop


def test_send_error_stops_and_reports() -> None:
    errors: list[Exception] = []

    def failing(frame_id: int) -> None:
        raise RuntimeError("bus stopped")

    sched = Scheduler(None, MonotonicClock(), on_error=errors.append, send=failing)
    sched.run(TABLE_A)
    for _ in range(100):
        if errors:
            break
        time.sleep(0.01)
    sched.stop()
    assert len(errors) == 1
    assert "bus stopped" in str(errors[0])


def test_thread_setup_runs_on_scheduler_thread() -> None:
    names: list[str] = []
    sched = Scheduler(
        None,
        MonotonicClock(),
        send=lambda _: None,
        thread_setup=lambda: names.append(threading.current_thread().name),
    )
    sched.run(TABLE_B)
    time.sleep(0.01)
    sched.stop()
    assert names == ["lin-scheduler"]
