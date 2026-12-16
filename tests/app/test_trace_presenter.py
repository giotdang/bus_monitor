"""Task 2.4: what the Trace window shows (Qt-free part)."""

import re
from pathlib import Path

from bm_app.trace_presenter import (
    DatabaseMap,
    FixedTable,
    decode_fixed,
    decode_row,
    describe_row,
    format_cycle,
    format_id,
    id_matcher,
    row_matcher,
)
from bm_core.db import FrameKey, LdfDatabase
from bm_core.db.dbc import DbcDatabase
from bm_core.ldf import LdfModel
from bm_core.trace_store import TraceStore
from bm_core.types import (
    BusEvent,
    CanEvent,
    CanEventKind,
    ChecksumModel,
    Direction,
    EventKind,
    LinEvent,
)

from ..conftest import SAMPLES

LDF = SAMPLES / "demo_lin22.ldf"


def dbs(model: LdfModel | None, network: int = 0) -> DatabaseMap:
    """The database map of one network (old tests use network 0)."""
    return {} if model is None else {network: LdfDatabase(model, str(LDF))}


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


def rows_of(events: list[LinEvent] | list[BusEvent]):  # type: ignore[no-untyped-def]
    store = TraceStore(100)
    store.extend(events)
    return [store.row(i) for i in range(len(store))]


def test_good_frame_is_decoded_and_expandable(demo_model: LdfModel) -> None:
    event = frame_event(demo_model, next(iter(demo_model.frames.values())).name, 1_500_000)
    (row,) = rows_of([event])
    text = describe_row(row, dbs(demo_model))
    assert text.time_s == "1.500000"
    assert text.checksum == "12 ✓"
    assert text.has_signals
    assert "=" in text.decoded
    assert not text.is_error


def test_without_ldf_nothing_is_decoded(demo_model: LdfModel) -> None:
    event = frame_event(demo_model, next(iter(demo_model.frames.values())).name, 0)
    (row,) = rows_of([event])
    text = describe_row(row, dbs(None))
    assert text.decoded == ""
    assert not text.has_signals
    assert text.frame_name == ""


def test_checksum_error_is_not_decoded() -> None:
    event = LinEvent(
        t_us=10, kind=EventKind.CHECKSUM_ERROR, frame_id=0x12, data=b"\x1f\x80", checksum=0
    )
    (row,) = rows_of([event])
    text = describe_row(row, dbs(None))
    assert text.is_error
    assert text.note == "Checksum error"
    assert "not decoded" in text.decoded
    assert text.checksum == "00 ✗"


def test_no_response_row() -> None:
    (row,) = rows_of([LinEvent(t_us=5, kind=EventKind.NO_RESPONSE, frame_id=0x13)])
    text = describe_row(row, dbs(None))
    assert text.is_error
    assert text.note == "No response"
    assert text.data == "-"


def test_text_filter_matches_id_frame_and_signal_names(demo_model: LdfModel) -> None:
    frame = next(f for f in demo_model.frames.values() if f.signals)
    signal_name = frame.signals[0].signal.name
    (row,) = rows_of([frame_event(demo_model, frame.name, 0)])
    assert row_matcher("", False, dbs(demo_model))(row)
    assert row_matcher(f"0x{frame.id:02x}", False, dbs(demo_model))(row)
    assert row_matcher(frame.name.upper(), False, dbs(demo_model))(row)
    assert row_matcher(signal_name.lower(), False, dbs(demo_model))(row)
    assert not row_matcher("no_such_name", False, dbs(demo_model))(row)
    assert not row_matcher("", True, dbs(demo_model))(row)  # errors only hides good frames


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
    assert touched == {(0, FrameKey(0x10))}
    row = table.rows[(0, FrameKey(0x10))]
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
    row = table.rows[(0, FrameKey(0x12))]
    assert row.errors == 1
    assert row.last_error == "Checksum error"
    assert row.data == b"\x1f\x80"
    assert id_matcher("", True, {})(row)
    table.clear()
    assert not table.rows


def renamed_ldf(path: Path) -> LdfDatabase:
    """The sample LDF with signal Light_Lux called Lux_B."""
    path.write_text(re.sub(r"\bLight_Lux\b", "Lux_B", LDF.read_text(encoding="utf-8")), "utf-8")
    return LdfDatabase.load(str(path))


def two_networks(tmp_path: Path) -> DatabaseMap:
    return {1: LdfDatabase.load(str(LDF)), 2: renamed_ldf(tmp_path / "b.ldf")}


def test_rows_decode_with_their_own_network_database(tmp_path: Path) -> None:
    databases = two_networks(tmp_path)
    one, two = rows_of(
        [
            LinEvent(1, EventKind.FRAME, 0x30, data=bytes([5, 0, 0]), checksum=0, network=1),
            LinEvent(2, EventKind.FRAME, 0x30, data=bytes([5, 0, 0]), checksum=0, network=2),
        ]
    )
    assert "Light_Lux=" in describe_row(one, databases).decoded
    assert "Lux_B=" in describe_row(two, databases).decoded
    assert "Light_Lux" not in describe_row(two, databases).decoded


def test_text_filter_uses_row_network_database(tmp_path: Path) -> None:
    databases = two_networks(tmp_path)
    one, two = rows_of(
        [
            LinEvent(1, EventKind.FRAME, 0x30, data=bytes(3), checksum=0, network=1),
            LinEvent(2, EventKind.FRAME, 0x30, data=bytes(3), checksum=0, network=2),
        ]
    )
    match = row_matcher("lux_b", False, databases)
    assert not match(one)
    assert match(two)


def test_can_row_decodes_with_dbc() -> None:
    databases: DatabaseMap = {3: DbcDatabase.load(str(SAMPLES / "demo_body.dbc"))}
    data = bytes([0x10, 0x27, 0x5A, 0x01, 0, 0, 0, 0])
    (row,) = rows_of([CanEvent(1, CanEventKind.FRAME, can_id=0x1A0, data=data, network=3)])
    assert [s.name for s in decode_row(row, databases)] == ["Speed", "Temp", "DoorState"]
    assert describe_row(row, databases).frame_name == "BodyStatus"
    remote = rows_of([CanEvent(1, CanEventKind.FRAME, can_id=0x1A0, remote=True, network=3)])
    assert decode_row(remote[0], databases) == []


# ====================================================================== phase 4 (task 4.4)

DBC = SAMPLES / "demo_body.dbc"


def can(can_id: int, network: int = 1, **kw: object) -> CanEvent:
    fields: dict[str, object] = {"data": bytes(8)}
    fields.update(kw)
    return CanEvent(1, CanEventKind.FRAME, can_id=can_id, network=network, **fields)  # type: ignore[arg-type]


def test_format_id_can_standard_extended_and_lin() -> None:
    std, ext, lin = rows_of(
        [
            can(0x1A0),
            can(0x18DAF110, extended=True),
            LinEvent(3, EventKind.FRAME, 0x21, data=b"\x01", checksum=0, network=2),
        ]
    )
    assert [format_id(r) for r in (std, ext, lin)] == ["0x1A0", "0x18DAF110x", "0x21"]
    assert describe_row(std, {}).frame_id == "0x1A0"
    assert describe_row(ext, {}).frame_id == "0x18DAF110x"
    for text in ("1a0", "0x1a0", "0x1A0"):
        assert row_matcher(text, False, {})(std)
    assert row_matcher("0x18daf110x", False, {})(ext)
    assert not row_matcher("0x18daf110x", False, {})(std)
    assert row_matcher("0x21", False, {})(lin)
    small = rows_of([can(0x10)])[0]
    assert format_id(small) == "0x010"
    assert row_matcher("0x10", False, {})(small)


def test_fd_row_shows_64_bytes_and_len() -> None:
    payload = bytes(range(64))
    (row,) = rows_of([can(0x300, fd=True, brs=True, data=payload)])
    text = describe_row(row, {})
    assert text.dlc == "64"
    assert text.data.split() == [f"{b:02X}" for b in payload]
    assert text.checksum == ""
    (remote,) = rows_of([can(0x300, remote=True, data=b"")])
    assert describe_row(remote, {}).data == "Remote"
    (err,) = rows_of([CanEvent(5, CanEventKind.ERROR_FRAME, network=1)])
    text = describe_row(err, {})
    assert text.is_error
    assert text.note == "Error frame"
    assert text.frame_id == ""
    (passive,) = rows_of([CanEvent(6, CanEventKind.ERROR_PASSIVE, network=1)])
    assert describe_row(passive, {}).is_error
    assert describe_row(passive, {}).note == "Error passive"


def test_network_filter_combines_with_text_and_errors_only() -> None:
    a, b, err = rows_of(
        [
            can(0x1A0, network=1),
            can(0x1A0, network=2),
            CanEvent(5, CanEventKind.ERROR_FRAME, network=2),
        ]
    )
    only2 = row_matcher("", False, {}, frozenset({2}))
    assert not only2(a)
    assert only2(b)
    assert only2(err)
    assert not row_matcher("0x1a0", False, {}, frozenset({1}))(b)
    assert row_matcher("0x1a0", False, {}, frozenset({1}))(a)
    assert row_matcher("", True, {}, frozenset({2}))(err)
    assert not row_matcher("", True, {}, frozenset({2}))(b)
    assert all(row_matcher("", False, {})(r) for r in (a, b, err))  # empty = every network


def test_fixed_rows_keyed_by_network_and_id() -> None:
    table = FixedTable()
    touched = table.update(
        [
            can(0x21, network=1),
            LinEvent(2, EventKind.FRAME, 0x21, data=b"\x01", checksum=0, network=2),
            can(0x100, network=1),
            can(0x100, network=1, extended=True),
            can(0x100, network=1),
            CanEvent(5, CanEventKind.ERROR_FRAME, network=1),  # belongs to no id
        ]
    )
    assert len(table.rows) == 4
    assert touched == set(table.rows)
    assert table.rows[(1, FrameKey(0x100))].count == 2
    assert table.rows[(1, FrameKey(0x100, True))].count == 1
    assert table.sorted_keys() == [
        (1, FrameKey(0x21)),
        (1, FrameKey(0x100)),
        (1, FrameKey(0x100, True)),
        (2, FrameKey(0x21)),
    ]
    assert id_matcher("", False, {}, frozenset({2}))(table.rows[(2, FrameKey(0x21))])
    assert not id_matcher("", False, {}, frozenset({2}))(table.rows[(1, FrameKey(0x21))])
    assert id_matcher("0x100x", False, {})(table.rows[(1, FrameKey(0x100, True))])
    assert not id_matcher("0x100x", False, {})(table.rows[(1, FrameKey(0x100))])


def test_can_rows_decode_with_their_network_dbc() -> None:
    databases: DatabaseMap = {1: DbcDatabase.load(str(DBC))}
    data = bytes([0x10, 0x27, 0x5A, 0x01, 0, 0, 0, 0])
    table = FixedTable()
    table.update([can(0x1A0, data=data), can(0x1A0, network=2, data=data)])
    mine = table.rows[(1, FrameKey(0x1A0))]
    other = table.rows[(2, FrameKey(0x1A0))]
    assert [s.name for s in decode_fixed(mine, databases)] == ["Speed", "Temp", "DoorState"]
    assert decode_fixed(other, databases) == []
    assert id_matcher("bodystatus", False, databases)(mine)
    assert not id_matcher("bodystatus", False, databases)(other)


def test_filter_sees_renamed_frame_after_reload(tmp_path: Path) -> None:
    databases: dict[int, LdfDatabase] = {1: LdfDatabase.load(str(LDF))}
    (row,) = rows_of([LinEvent(1, EventKind.FRAME, 0x30, data=bytes(3), checksum=0, network=1)])
    match = row_matcher("lux_b", False, databases)  # type: ignore[arg-type]
    assert not match(row)
    databases[1] = renamed_ldf(tmp_path / "renamed.ldf")  # what a reload does
    assert match(row)
