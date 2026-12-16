"""Task 1.7: TraceStore, filtered views and statistics."""

import time

import pytest

from bm_core.network import BusKind
from bm_core.stats import MIN_SPAN_US, Stats
from bm_core.trace_store import ROW_BYTES, TraceFilter, TraceStore
from bm_core.types import (
    CanEvent,
    CanEventKind,
    ChecksumModel,
    Direction,
    EventKind,
    LinEvent,
)


def frame(t: int, fid: int = 0x10, data: bytes = b"\x01\x02", **kw: object) -> LinEvent:
    return LinEvent(t_us=t, kind=EventKind.FRAME, frame_id=fid, data=data, **kw)  # type: ignore[arg-type]


# ----------------------------------------------------------------- store


def test_roundtrip_of_every_field() -> None:
    store = TraceStore(10)
    events = [
        LinEvent(
            t_us=123_456_789_012,
            kind=EventKind.FRAME,
            frame_id=0x3F,
            data=bytes(range(8)),
            checksum=0xAB,
            checksum_model=ChecksumModel.ENHANCED,
            direction=Direction.TX,
        ),
        LinEvent(t_us=5, kind=EventKind.NO_RESPONSE, frame_id=0x00),
        LinEvent(t_us=6, kind=EventKind.WAKEUP),  # no frame id
        LinEvent(
            t_us=7,
            kind=EventKind.FRAME,
            frame_id=1,
            data=b"\x00",
            checksum=0,
            checksum_model=ChecksumModel.CLASSIC,
        ),  # checksum value 0 is not "no checksum"
        LinEvent(t_us=8, kind=EventKind.FRAME, frame_id=2, data=b"\x01", checksum=0x10),
    ]
    store.extend(events)
    assert len(store) == 5
    assert list(store) == events
    assert store[-1] == events[-1]
    assert store[0].frame_id == 0x3F


def test_buffer_preallocated() -> None:
    assert len(TraceStore(1000)._buf) == ROW_BYTES * 1000
    assert len(TraceStore(1000)._buf) == 32_000


def test_ring_drops_oldest() -> None:
    store = TraceStore(5)
    assert store.capacity == 5
    store.extend(frame(t) for t in range(12))
    assert len(store) == 5
    assert [e.t_us for e in store] == [7, 8, 9, 10, 11]
    assert (store.total_appended, store.first_seq, store.dropped) == (12, 7, 7)


def test_clear_keeps_counting() -> None:
    store = TraceStore(5)
    store.extend(frame(t) for t in range(3))
    store.clear()
    assert len(store) == 0
    store.append(frame(99))
    assert [e.t_us for e in store] == [99]
    assert store.total_appended == 4
    assert store.dropped == 0


def test_index_errors() -> None:
    store = TraceStore(3)
    store.append(frame(1))
    with pytest.raises(IndexError):
        store[1]
    with pytest.raises(IndexError, match="no longer"):
        store.row_by_seq(5)
    with pytest.raises(ValueError, match="positive"):
        TraceStore(0)


def test_rows_slice() -> None:
    store = TraceStore(100)
    store.extend(frame(t) for t in range(10))
    assert [r[0] for r in store.rows(3, 6)] == [3, 4, 5]
    assert [r[0] for r in store.rows(8)] == [8, 9]


def test_one_million_events_fast_and_small() -> None:
    # NFR-05: a million events held in memory, ~22 MB, quick to append and read.
    store = TraceStore()
    batch = [frame(i * 6000, i % 60, bytes([i & 255] * 4)) for i in range(1000)]
    start = time.perf_counter()
    for _ in range(1000):
        store.extend(batch)
    elapsed = time.perf_counter() - start
    assert len(store) == 1_000_000
    assert elapsed < 3.0, f"append took {elapsed:.2f} s"
    assert store[999_999].t_us == 999 * 6000
    start = time.perf_counter()
    for position in range(0, 1_000_000, 1000):
        store[position]
    assert time.perf_counter() - start < 0.5


# ----------------------------------------------------------------- views


def test_filter_matches() -> None:
    store = TraceStore(100)
    store.extend(
        [
            frame(1, 0x10),
            frame(2, 0x20, direction=Direction.TX),
            LinEvent(t_us=3, kind=EventKind.NO_RESPONSE, frame_id=0x20),
            LinEvent(t_us=4, kind=EventKind.CHECKSUM_ERROR, frame_id=0x10, data=b"\x01"),
            LinEvent(t_us=5, kind=EventKind.WAKEUP),
        ]
    )

    def times(f: TraceFilter) -> list[int]:
        return [e.t_us for e in store.view(f)]

    assert times(TraceFilter()) == [1, 2, 3, 4, 5]
    assert times(TraceFilter(frame_ids=frozenset({0x20}))) == [2, 3]
    assert times(TraceFilter(kinds=frozenset({EventKind.FRAME, EventKind.WAKEUP}))) == [1, 2, 5]
    assert times(TraceFilter(direction=Direction.TX)) == [2]
    assert times(TraceFilter(errors_only=True)) == [3, 4]
    assert times(TraceFilter(frame_ids=frozenset({0x10}), errors_only=True)) == [4]


def test_view_updates_incrementally_and_follows_the_ring() -> None:
    store = TraceStore(10)
    view = store.view(lambda row: row.frame_id == 0x10)
    assert len(view) == 0
    store.extend(frame(t, 0x10 if t % 2 == 0 else 0x20) for t in range(6))
    assert view.refresh() == 3
    assert [view[i].t_us for i in range(len(view))] == [0, 2, 4]
    store.extend(frame(t, 0x10 if t % 2 == 0 else 0x20) for t in range(6, 16))
    assert view.refresh() == 5
    # The ring holds t = 6..15; matching rows still inside: 6, 8, 10, 12, 14.
    assert [view[i].t_us for i in range(len(view))] == [6, 8, 10, 12, 14]
    assert view.row(-1)[0] == 14
    store.clear()
    view.refresh()
    assert len(view) == 0
    with pytest.raises(IndexError):
        view[0]


def test_view_survives_long_runs_without_growing_forever() -> None:
    store = TraceStore(50)
    view = store.view(TraceFilter())
    for batch in range(300):
        store.extend(frame(batch * 100 + i) for i in range(100))
        view.refresh()
    assert len(view) == 50
    assert len(view._seqs) < 10_000  # reclaimed


# ----------------------------------------------------------------- stats


def test_per_id_counters_and_period() -> None:
    stats = Stats(19200)
    stats.update(frame(10_000 * k, 0x10) for k in range(101))  # every 10 ms
    stats.update([frame(5_000, 0x20)])
    row = stats.by_id[0x10]
    assert row.count == 101
    assert row.last_period_us == 10_000
    assert row.mean_period_us == pytest.approx(10_000, rel=0.01)  # TR-03: within 1 %
    assert stats.by_id[0x20].mean_period_us is None
    assert row.last_event is not None
    assert row.last_event.t_us == 1_000_000


def test_errors_counted_by_kind() -> None:
    stats = Stats()
    stats.update(
        [
            frame(1000, 0x10),
            LinEvent(t_us=2000, kind=EventKind.NO_RESPONSE, frame_id=0x10),
            LinEvent(t_us=3000, kind=EventKind.NO_RESPONSE, frame_id=0x11),
            LinEvent(t_us=4000, kind=EventKind.CHECKSUM_ERROR, frame_id=0x10, data=b"\x01"),
            LinEvent(t_us=5000, kind=EventKind.WAKEUP),
        ]
    )
    snap = stats.snapshot()
    assert (snap.total_events, snap.frames, snap.errors) == (5, 1, 3)
    assert snap.errors_by_kind == {EventKind.NO_RESPONSE: 2, EventKind.CHECKSUM_ERROR: 1}
    row = stats.by_id[0x10]
    assert (row.count, row.errors) == (3, 2)
    assert row.last_event is not None
    assert row.last_event.kind is EventKind.CHECKSUM_ERROR  # last event with a response
    assert row.last_any is not None
    assert row.last_any.kind is EventKind.CHECKSUM_ERROR


def test_frames_per_second_and_bus_load_over_a_sliding_window() -> None:
    stats = Stats(19200)
    # 2 s of 8-byte frames every 10 ms (124 bits = 6458 us each): load 64.6 %, 100 frames/s.
    stats.update(frame(10_000 * k, 0x10, bytes(8)) for k in range(200))
    snap = stats.snapshot()
    assert snap.frames_per_s == pytest.approx(100, abs=1)
    assert snap.bus_load == pytest.approx(0.6458, abs=0.01)
    # Then the bus goes quiet for 3 s and one more frame arrives: window empties.
    stats.update([frame(5_000_000, 0x10, bytes(8))])
    snap = stats.snapshot()
    assert snap.frames_per_s == pytest.approx(1, abs=0.1)
    assert snap.bus_load < 0.01


def test_first_events_do_not_show_absurd_rates() -> None:
    stats = Stats()
    stats.update([frame(0), frame(100)])
    assert stats.snapshot().frames_per_s <= 2 * 1_000_000 / MIN_SPAN_US


def test_reset_and_validation() -> None:
    stats = Stats(9600)
    stats.update([frame(0)])
    stats.reset()
    assert stats.snapshot().total_events == 0
    assert stats.by_id == {}
    with pytest.raises(ValueError, match="positive"):
        Stats(0)


def test_clear_gives_the_buffer_back() -> None:
    store = TraceStore(1000)
    store.extend(LinEvent(t_us=i, kind=EventKind.NO_RESPONSE, frame_id=1) for i in range(10))
    old_buffer = store._buf
    store.clear()
    assert len(store) == 0
    assert store._buf is not old_buffer
    store.append(LinEvent(t_us=99, kind=EventKind.NO_RESPONSE, frame_id=2))
    assert store[0].frame_id == 2


# ------------------------------------------------ phase 1, task 1.4: networks and CAN


def test_row_is_32_bytes() -> None:
    assert ROW_BYTES == 32


def test_roundtrip_lin_and_can() -> None:
    store = TraceStore(16)
    lin = LinEvent(
        5,
        EventKind.FRAME,
        0x21,
        b"\x01\x02",
        checksum=0x5A,
        checksum_model=ChecksumModel.ENHANCED,
        direction=Direction.TX,
        network=1,
    )
    can = CanEvent(
        9,
        CanEventKind.FRAME,
        can_id=0x18DAF110,
        extended=True,
        fd=True,
        brs=True,
        esi=True,
        data=bytes(range(64)),
        network=2,
    )
    remote = CanEvent(11, CanEventKind.FRAME, can_id=0x7FF, remote=True, network=2)
    err = CanEvent(12, CanEventKind.BUS_OFF, network=3)
    store.extend([lin, can, remote, err])
    assert [store[i] for i in range(4)] == [lin, can, remote, err]
    row = store.row(1)
    assert (row.network, row.bus, row.frame_id, row.extended, row.fd) == (
        2,
        BusKind.CAN,
        0x18DAF110,
        True,
        True,
    )
    assert not row.payload_lost


def test_lin_row_without_id_or_checksum() -> None:
    store = TraceStore(4)
    event = LinEvent(1, EventKind.WAKEUP, network=4)
    store.append(event)
    assert store[0] == event
    assert store.row(0).frame_id is None


def test_fd_payload_lost_when_pool_wraps() -> None:
    store = TraceStore(8, fd_pool_bytes=128)
    for i in range(3):
        store.append(
            CanEvent(i, CanEventKind.FRAME, can_id=i, fd=True, data=bytes(range(i, i + 64)))
        )
    assert store.row(0).payload_lost
    assert store.row(0).data == bytes(range(8))  # the 8 bytes kept in the row
    assert not store.row(2).payload_lost
    assert store.row(2).data == bytes(range(2, 66))


def test_clear_resets_fd_pool() -> None:
    store = TraceStore(8, fd_pool_bytes=128)
    store.append(CanEvent(0, CanEventKind.FRAME, fd=True, data=bytes(64)))
    store.clear()
    store.append(CanEvent(1, CanEventKind.FRAME, fd=True, data=bytes(range(64))))
    assert store[0].data == bytes(range(64))


def test_filter_by_network() -> None:
    store = TraceStore(8)
    store.extend(LinEvent(i, EventKind.FRAME, 1, network=1 + i % 2) for i in range(6))
    view = store.view(TraceFilter(networks=frozenset({2})))
    assert [e.t_us for e in view] == [1, 3, 5]


def test_filter_errors_only_includes_can_errors() -> None:
    store = TraceStore(8)
    store.extend(
        [
            CanEvent(0, CanEventKind.FRAME),
            CanEvent(1, CanEventKind.ERROR_FRAME),
            LinEvent(2, EventKind.CHECKSUM_ERROR, 1),
        ]
    )
    view = store.view(TraceFilter(errors_only=True))
    assert [e.t_us for e in view] == [1, 2]


def test_view_with_network_filter_survives_wrap() -> None:
    store = TraceStore(4)
    view = store.view(TraceFilter(networks=frozenset({2})))
    for i in range(10):
        store.append(LinEvent(i, EventKind.FRAME, 1, network=1 + i % 2))
        view.refresh()
    assert len(view) == 2
    assert all(view[i].network == 2 for i in range(len(view)))
    assert [view[i].t_us for i in range(2)] == [7, 9]


def test_stale_view_never_returns_another_network() -> None:
    store = TraceStore(4)
    view = store.view(TraceFilter(networks=frozenset({2})))
    store.append(LinEvent(0, EventKind.FRAME, 1, network=2))
    view.refresh()
    for i in range(1, 5):  # wraps by one; the view is not refreshed
        store.append(LinEvent(i, EventKind.FRAME, 1, network=1))
    with pytest.raises(IndexError):
        view[0]


# ----------------------------------------------------------------- phase 3: full ring


def test_view_drop_overwritten_keeps_remaining_rows() -> None:
    store = TraceStore(4)
    view = store.view(TraceFilter())
    store.extend(frame(t) for t in range(4))
    view.refresh()
    first_seq = view.seq(0)
    store.extend(frame(t) for t in range(4, 7))  # pushes 3 rows out
    assert view.overwritten() == 3
    assert view.drop_overwritten() == 3
    assert len(view) == 1
    assert view.seq(0) == first_seq + 3  # sequence numbers never change
    assert view[0].t_us == 3
    assert view.drop_overwritten() == 0
    assert view.refresh() == 3
    assert [e.t_us for e in view] == [3, 4, 5, 6]
    assert view.position_of(view.seq(2)) == 2
    assert view.position_of(first_seq) is None  # dropped


def test_fd_slot_counter_wraps() -> None:
    store = TraceStore(16, fd_pool_bytes=3 * 64)  # 3 slots: not a divisor of 2**32
    store._fd_written = 2**32 - 2
    payloads = [bytes([i]) * 12 for i in range(5)]
    store.extend(
        CanEvent(t, CanEventKind.FRAME, can_id=0x100, fd=True, data=payloads[t]) for t in range(5)
    )
    rows = list(store.rows())
    assert [r.payload_lost for r in rows] == [True, True, False, False, False]
    assert [r.data for r in rows[2:]] == payloads[2:]
    assert [r.data for r in rows[:2]] == [p[:8] for p in payloads[:2]]
