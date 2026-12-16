"""Task 2.7: latest signal values."""

from bm_app.signal_monitor import SignalMonitor
from bm_core.db import LdfDatabase
from bm_core.ldf import LdfModel
from bm_core.types import ChecksumModel, Direction, EventKind, LinEvent


def frame(ldf: LdfModel, name: str, t_us: int, data: bytes) -> LinEvent:
    return LinEvent(
        t_us=t_us,
        kind=EventKind.FRAME,
        frame_id=ldf.frame(name).id,
        data=data,
        checksum=0,
        checksum_model=ChecksumModel.ENHANCED,
        direction=Direction.RX,
    )


def test_latest_value_wins_inside_a_batch(demo_model: LdfModel) -> None:
    monitor = SignalMonitor(LdfDatabase(demo_model, "demo"))
    monitor.update(
        [
            frame(demo_model, "LightValue", 1, bytes([1, 0, 0])),
            frame(demo_model, "LightValue", 2, bytes([9, 0, 0])),
        ]
    )
    lux = next(v for v in monitor.values() if v.name == "Light_Lux")
    assert lux.t_us == 2
    assert lux.frame == "LightValue"
    assert "9" in lux.value


def test_changes_are_counted(demo_model: LdfModel) -> None:
    monitor = SignalMonitor(LdfDatabase(demo_model, "demo"))
    for t, value in enumerate((1, 1, 2, 3)):
        monitor.update([frame(demo_model, "LightValue", t, bytes([value, 0, 0]))])
    lux = next(v for v in monitor.values() if v.name == "Light_Lux")
    assert lux.changes == 2  # 1 -> 2 and 2 -> 3


def test_errors_and_unknown_frames_are_ignored(demo_model: LdfModel) -> None:
    monitor = SignalMonitor(LdfDatabase(demo_model, "demo"))
    bad = LinEvent(t_us=1, kind=EventKind.CHECKSUM_ERROR, frame_id=0x30, data=b"\x01\x00\x00")
    unknown = LinEvent(t_us=2, kind=EventKind.FRAME, frame_id=0x3E, data=b"\x01", checksum=0)
    assert monitor.update([bad, unknown]) == 0
    assert monitor.values() == []


def test_without_ldf_nothing_is_tracked(demo_model: LdfModel) -> None:
    monitor = SignalMonitor(None)
    assert monitor.update([frame(demo_model, "LightValue", 1, bytes(3))]) == 0
    monitor.set_database(LdfDatabase(demo_model, "demo"))
    monitor.update([frame(demo_model, "LightValue", 2, bytes(3))])
    assert monitor.values()
    monitor.clear()
    assert not monitor.values()


def test_same_signal_name_in_two_messages_is_kept_apart() -> None:
    from bm_core.db.dbc import DbcDatabase
    from bm_core.types import CanEvent, CanEventKind

    db = DbcDatabase.from_string(
        'VERSION ""\n\nBU_: ECU\n\n'
        'BO_ 16 A: 8 ECU\n SG_ Counter : 0|8@1+ (1,0) [0|255] "" X\n\n'
        'BO_ 17 B: 8 ECU\n SG_ Counter : 0|8@1+ (1,0) [0|255] "" X\n'
    )
    monitor = SignalMonitor(db)
    monitor.update(
        [
            CanEvent(1, CanEventKind.FRAME, can_id=0x10, data=bytes([1] + [0] * 7)),
            CanEvent(2, CanEventKind.FRAME, can_id=0x11, data=bytes([2] + [0] * 7)),
        ]
    )
    assert sorted((v.frame, v.name, v.raw) for v in monitor.values()) == [
        ("A", "Counter", "0x01"),
        ("B", "Counter", "0x02"),
    ]
