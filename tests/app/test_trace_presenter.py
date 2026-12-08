"""Task 2.4: what the Trace window shows (Qt-free part)."""

from lin_app.trace_presenter import (
    FixedTable,
    describe_row,
    format_cycle,
    id_matcher,
    row_matcher,
)
from lin_core.ldf import LdfModel
from lin_core.trace_store import TraceStore
from lin_core.types import ChecksumModel, Direction, EventKind, LinEvent


def frame_event(demo: LdfModel, name: str, t_us: int, data: bytes | None = None) -> LinEvent:
    frame = demo.frame(name)
    payload = data if data is not None else bytes(frame.length)
    return LinEvent(
        t_us=t_us,
        kind=EventKind.FRAME,
        frame_id=frame.id,
        data=payload,
        checksum=0x12,
        checksum_model=ChecksumModel.ENHANCED,
        direction=Direction.RX,
    )


def rows_of(events: list[LinEvent]):  # type: ignore[no-untyped-def]
    store = TraceStore(100)
    store.extend(events)
    return [store.row(i) for i in range(len(store))]


def test_good_frame_is_decoded_and_expandable(demo_model: LdfModel) -> None:
    event = frame_event(demo_model, next(iter(demo_model.frames.values())).name, 1_500_000)
    (row,) = rows_of([event])
    text = describe_row(row, demo_model)
    assert text.time_s == "1.500000"
    assert text.checksum == "12 ✓"
    assert text.has_signals
    assert "=" in text.decoded
    assert not text.is_error


def test_without_ldf_nothing_is_decoded(demo_model: LdfModel) -> None:
    event = frame_event(demo_model, next(iter(demo_model.frames.values())).name, 0)
    (row,) = rows_of([event])
    text = describe_row(row, None)
    assert text.decoded == ""
    assert not text.has_signals
    assert text.frame_name == ""


def test_checksum_error_is_not_decoded() -> None:
    event = LinEvent(
        t_us=10, kind=EventKind.CHECKSUM_ERROR, frame_id=0x12, data=b"\x1f\x80", checksum=0
    )
    (row,) = rows_of([event])
    text = describe_row(row, None)
    assert text.is_error
    assert text.note == "Checksum error"
    assert "not decoded" in text.decoded
    assert text.checksum == "00 ✗"


def test_no_response_row() -> None:
    (row,) = rows_of([LinEvent(t_us=5, kind=EventKind.NO_RESPONSE, frame_id=0x13)])
    text = describe_row(row, None)
    assert text.is_error
    assert text.note == "No response"
    assert text.data == "-"


def test_text_filter_matches_id_frame_and_signal_names(demo_model: LdfModel) -> None:
    frame = next(f for f in demo_model.frames.values() if f.signals)
    signal_name = frame.signals[0].signal.name
    (row,) = rows_of([frame_event(demo_model, frame.name, 0)])
    assert row_matcher("", False, demo_model)(row)
    assert row_matcher(f"0x{frame.id:02x}", False, demo_model)(row)
    assert row_matcher(frame.name.upper(), False, demo_model)(row)
    assert row_matcher(signal_name.lower(), False, demo_model)(row)
    assert not row_matcher("no_such_name", False, demo_model)(row)
    assert not row_matcher("", True, demo_model)(row)  # errors only hides good frames


def test_fixed_table_counts_cycle_and_changed_bytes() -> None:
    table = FixedTable()

    def ev(t: int, data: bytes) -> LinEvent:
        return LinEvent(
            t_us=t, kind=EventKind.FRAME, frame_id=0x10, data=data, checksum=0,
            checksum_model=ChecksumModel.ENHANCED,
        )  # fmt: skip

    touched = table.update(
        [ev(0, b"\x01\x02\x03"), ev(10_000, b"\x01\x09\x03"), ev(30_000, b"\x01\x09\x04")]
    )
    assert touched == {0x10}
    row = table.rows[0x10]
    assert row.count == 3
    assert row.cycle_min_us == 10_000
    assert row.cycle_max_us == 20_000
    assert format_cycle(row) == "15.0 / 10.0 / 20.0"
    assert row.changed == frozenset({2})  # only the last byte differs from the previous frame


def test_fixed_table_counts_errors_and_keeps_last_good_data() -> None:
    table = FixedTable()
    good = LinEvent(t_us=0, kind=EventKind.FRAME, frame_id=0x12, data=b"\x1f\x80", checksum=1)
    bad = LinEvent(t_us=10, kind=EventKind.CHECKSUM_ERROR, frame_id=0x12, data=b"\x00", checksum=0)
    table.update([good, bad])
    row = table.rows[0x12]
    assert row.errors == 1
    assert row.last_error == "Checksum error"
    assert row.data == b"\x1f\x80"
    assert id_matcher("", True, None)(row)
    table.clear()
    assert not table.rows
