"""Phase 2, task 2.2: DBC files through cantools (reference values written by hand)."""

import time
from pathlib import Path

import pytest

from bm_core.db import DatabaseLoadError, FrameKey, SignalDatabase
from bm_core.db.dbc import DbcDatabase

from ..conftest import SAMPLES

DEMO = SAMPLES / "demo_body.dbc"


@pytest.fixture(scope="module")
def db() -> DbcDatabase:
    return DbcDatabase.load(str(DEMO))


def by_name(db: DbcDatabase, key: FrameKey, data: bytes) -> dict[str, object]:
    return {s.name: s for s in db.decode(key, data)}


def test_standard_frame_reference_values(db: DbcDatabase) -> None:
    assert isinstance(db, SignalDatabase)
    sig = by_name(db, FrameKey(0x1A0), bytes([0x10, 0x27, 0x5A, 0x01, 0, 0, 0, 0]))
    assert sig["Speed"].physical == 100.0  # type: ignore[attr-defined]
    assert sig["Speed"].unit == "km/h"  # type: ignore[attr-defined]
    assert sig["Temp"].physical == 5.0  # type: ignore[attr-defined]
    assert sig["DoorState"].logical == "Open"  # type: ignore[attr-defined]
    assert sig["DoorState"].raw == 1  # type: ignore[attr-defined]
    info = db.frame(FrameKey(0x1A0))
    assert info is not None
    assert info.name == "BodyStatus"
    assert info.sender == "BCM"
    assert info.length == 8
    assert info.signals == ("Speed", "Temp", "DoorState")


def test_extended_id_is_a_different_key(db: DbcDatabase) -> None:
    info = db.frame(FrameKey(0x18DAF110, True))
    assert info is not None
    assert info.name == "DiagFrame"
    assert db.frame(FrameKey(0x18DAF110)) is None
    sig = by_name(db, FrameKey(0x18DAF110, True), bytes([0xAB] + [0] * 7))
    assert sig["Counter"].raw == 0xAB  # type: ignore[attr-defined]


def test_multiplexed_signals(db: DbcDatabase) -> None:
    low = db.decode(FrameKey(0x200), bytes([0, 7, 0, 0, 0, 0, 0, 0]))
    assert [s.name for s in low] == ["Mode", "Low"]
    assert low[1].raw == 7
    high = by_name(db, FrameKey(0x200), bytes([1, 0x10, 0x27, 0, 0, 0, 0, 0]))
    assert high["High"].physical == 1000.0  # type: ignore[attr-defined]


def test_unknown_multiplexer_value_shows_only_the_multiplexer(db: DbcDatabase) -> None:
    signals = db.decode(FrameKey(0x200), bytes([9, 0, 0, 0, 0, 0, 0, 0]))
    assert [s.name for s in signals] == ["Mode"]
    assert signals[0].raw == 9


def test_short_data_decodes_signals_that_fit(db: DbcDatabase) -> None:
    assert [s.name for s in db.decode(FrameKey(0x1A0), bytes([0x10, 0x27]))] == ["Speed"]


def test_fd_frame(db: DbcDatabase) -> None:
    info = db.frame(FrameKey(0x300))
    assert info is not None
    assert info.fd is True
    assert info.length == 64
    data = bytes(60) + bytes([1, 0, 0, 0])
    assert by_name(db, FrameKey(0x300), data)["Big"].raw == 1  # type: ignore[attr-defined]


def test_unknown_frame_decodes_to_nothing(db: DbcDatabase) -> None:
    assert db.frame(FrameKey(0x7FF)) is None
    assert db.decode(FrameKey(0x7FF), bytes(8)) == []


def test_syntax_error_reports_file_and_line(tmp_path: Path) -> None:
    bad = tmp_path / "bad.dbc"
    bad.write_text(
        'VERSION ""\n\nBO_ 416 Body: 8 ECU\n'
        ' SG_ Speed : 0|16@1+ (0.1,0) [0|6553.5] "km/h" Vector__XXX\n'
        ' SG_ Broken 16|8@1+ (1,0) [0|255] "" Vector__XXX\n',
        encoding="utf-8",
    )
    with pytest.raises(DatabaseLoadError) as info:
        DbcDatabase.load(str(bad))
    assert info.value.issue.line == 5
    assert info.value.issue.source == str(bad)


def test_missing_file_is_a_load_error(tmp_path: Path) -> None:
    with pytest.raises(DatabaseLoadError) as info:
        DbcDatabase.load(str(tmp_path / "nope.dbc"))
    assert "nope.dbc" in str(info.value.issue)


def test_load_2000_signals_under_2s(tmp_path: Path) -> None:
    lines = ['VERSION ""', "", "BU_: ECU", ""]
    for m in range(250):
        lines.append(f"BO_ {0x100 + m} M{m}: 8 ECU")
        lines += [
            f' SG_ S{m}_{s} : {s * 8}|8@1+ (0.5,-10) [0|100] "V" Vector__XXX' for s in range(8)
        ]
        lines.append("")
    path = tmp_path / "big.dbc"
    path.write_text("\n".join(lines), encoding="utf-8")
    start = time.perf_counter()
    db = DbcDatabase.load(str(path))
    assert time.perf_counter() - start < 2.0
    assert sum(len(f.signals) for f in db.frames()) == 2000


def test_nan_float_signal_keeps_the_other_signals() -> None:
    import struct

    db = DbcDatabase.from_string(
        'VERSION ""\n\nBU_: ECU\n\nBO_ 16 F: 8 ECU\n'
        ' SG_ Val : 0|32@1- (1,0) [0|0] "" X\n'
        ' SG_ Cnt : 32|8@1+ (1,0) [0|255] "" X\n\n'
        "SIG_VALTYPE_ 16 Val : 1;\n"
    )
    data = struct.pack("<f", float("nan")) + bytes([7, 0, 0, 0])
    names = {s.name: s for s in db.decode(FrameKey(0x10), data)}
    assert names["Cnt"].raw == 7
    assert "Val" in names


# ------------------------------------------------------------ encode (phase 5)


def test_encode_sets_one_signal_and_keeps_the_rest(db: DbcDatabase) -> None:
    first = db.encode(FrameKey(0x1A0), {"Speed": 100.0})
    assert len(first) == 8
    data = db.encode(FrameKey(0x1A0), {"Temp": 20.0}, base=first)
    sig = by_name(db, FrameKey(0x1A0), data)
    assert sig["Speed"].physical == 100.0  # type: ignore[attr-defined]
    assert sig["Temp"].physical == 20.0  # type: ignore[attr-defined]


def test_encode_accepts_a_logical_value(db: DbcDatabase) -> None:
    data = db.encode(FrameKey(0x1A0), {"DoorState": "Open"})
    sig = by_name(db, FrameKey(0x1A0), data)
    assert sig["DoorState"].raw == 1  # type: ignore[attr-defined]


def test_encode_rejects_an_unknown_signal(db: DbcDatabase) -> None:
    with pytest.raises(KeyError, match="BodyStatus"):
        db.encode(FrameKey(0x1A0), {"Nope": 1})


def test_encode_rejects_an_out_of_range_value(db: DbcDatabase) -> None:
    with pytest.raises(ValueError, match="BodyStatus"):
        db.encode(FrameKey(0x1A0), {"Speed": 1e6})


def test_encode_fd_frame_keeps_its_length(db: DbcDatabase) -> None:
    data = db.encode(FrameKey(0x300), {"Big": 5})
    assert len(data) == 64
    sig = by_name(db, FrameKey(0x300), data)
    assert sig["Big"].physical == 5  # type: ignore[attr-defined]


def test_encode_unknown_frame_raises(db: DbcDatabase) -> None:
    with pytest.raises(KeyError):
        db.encode(FrameKey(0x7FE), {})


def test_encode_keeps_bytes_no_signal_covers(db: DbcDatabase) -> None:
    """Hand-typed filler must survive a signal edit (the dock edits Data and signals)."""
    data = db.encode(FrameKey(0x1A0), {"Speed": 100.0}, base=bytes(8))
    assert data[4:] == bytes(4)
    kept = db.encode(FrameKey(0x1A0), {"Speed": 100.0}, base=b"\xaa" * 8)
    assert kept[4:] == b"\xaa" * 4
