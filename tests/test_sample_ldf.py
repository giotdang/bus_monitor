"""Task 0.3: the sample LDF parses with ldfparser and has the documented shape."""

from pathlib import Path

import ldfparser
import pytest


@pytest.fixture
def ldf(demo_ldf_path: Path) -> ldfparser.LDF:
    return ldfparser.parse_ldf(str(demo_ldf_path))


def test_header(ldf: ldfparser.LDF) -> None:
    assert str(ldf.get_protocol_version()) == "2.2"
    assert ldf.get_baudrate() == 19200


def test_nodes(ldf: ldfparser.LDF) -> None:
    assert ldf.get_master().name == "MasterECU"
    assert [s.name for s in ldf.get_slaves()] == ["SeatCtrl", "LightSensor"]


def test_frames(ldf: ldfparser.LDF) -> None:
    frames = {f.name: (f.frame_id, f.length) for f in ldf.get_unconditional_frames()}
    assert frames == {
        "MasterCmd": (0x10, 2),
        "SeatTarget": (0x11, 2),
        "LightConfig": (0x12, 1),
        "SeatStatus": (0x20, 4),
        "SeatTemp": (0x21, 1),
        "LightValue": (0x30, 3),
    }
    assert sorted(f.frame_id for f in ldf.get_diagnostic_frames()) == [0x3C, 0x3D]


def test_schedule_tables(ldf: ldfparser.LDF) -> None:
    tables = {t.name: [e.delay for e in t.schedule] for t in ldf.get_schedule_tables()}
    assert set(tables) == {"NormalTable", "FastSeat", "DiagTable"}
    assert tables["NormalTable"] == pytest.approx([0.010] * 6)
    assert tables["FastSeat"] == pytest.approx([0.010, 0.005, 0.010, 0.005])


def test_encode_with_physical_and_logical_values(ldf: ldfparser.LDF) -> None:
    frame = ldf.get_unconditional_frame("MasterCmd")
    # Cmd_Mode "Eco" = 2 (bits 0-1), Cmd_Counter 5 (bits 2-5) -> 0x16;
    # Cmd_Brightness 50 % / 0.5 = 100 = 0x64.
    data = frame.encode({"Cmd_Mode": "Eco", "Cmd_Counter": 5, "Cmd_Brightness": 50.0})
    assert bytes(data) == bytes([0x16, 0x64])


def test_decode_init_values(ldf: ldfparser.LDF) -> None:
    frame = ldf.get_unconditional_frame("SeatStatus")
    decoded = frame.decode(bytes([0xFF, 0xFF, 0x00, 0x00]))
    assert decoded["Seat_Position"] == "Invalid"
    assert decoded["Seat_Motor"] == "Stopped"
