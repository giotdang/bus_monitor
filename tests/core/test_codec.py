"""Task 1.3: signal codec."""

from pathlib import Path

import ldfparser
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from lin_core.codec import (
    DecodedSignal,
    decode,
    encode,
    extract_raw,
    initial_data,
    insert_raw,
    raw_to_value,
    value_to_raw,
)
from lin_core.ldf import FrameDef, LdfModel, SignalDef, SignalPlacement, load_ldf

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"


def _load() -> LdfModel:
    model = load_ldf(SAMPLE).model
    assert model is not None
    return model


MODEL = _load()
REFERENCE = ldfparser.parse_ldf(str(SAMPLE))


@pytest.fixture
def model() -> LdfModel:
    return MODEL


# ----------------------------------------------------------------- bit level


@pytest.mark.parametrize(
    ("data", "offset", "width", "expected"),
    [
        (bytes([0x16, 0x64]), 0, 2, 2),  # Cmd_Mode
        (bytes([0x16, 0x64]), 2, 4, 5),  # Cmd_Counter
        (bytes([0x16, 0x64]), 8, 8, 0x64),  # Cmd_Brightness
        (bytes([0x34, 0x12, 0x06, 0x00]), 0, 16, 0x1234),  # little-endian 16 bit
        (bytes([0x34, 0x12, 0x06, 0x00]), 16, 2, 2),
        (bytes([0x34, 0x12, 0x06, 0x00]), 18, 1, 1),
        (bytes([0x80, 0x01]), 7, 2, 3),  # spans a byte boundary
        (bytes([0xFF] * 8), 0, 64, 2**64 - 1),
    ],
)
def test_extract_raw_vectors(data: bytes, offset: int, width: int, expected: int) -> None:
    assert extract_raw(data, offset, width) == expected


def test_insert_raw_spanning_bytes() -> None:
    data = bytearray(2)
    insert_raw(data, 7, 2, 3)
    assert bytes(data) == bytes([0x80, 0x01])
    insert_raw(data, 7, 2, 0)
    assert bytes(data) == bytes(2)


@pytest.mark.parametrize(
    ("offset", "width", "value", "message"),
    [(15, 2, 0, "outside"), (0, 4, 16, "does not fit"), (-1, 1, 0, "outside")],
)
def test_insert_raw_rejects(offset: int, width: int, value: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        insert_raw(bytearray(2), offset, width, value)


def test_extract_raw_rejects_out_of_frame() -> None:
    with pytest.raises(ValueError, match="outside"):
        extract_raw(b"\x00", 4, 8)


# ----------------------------------------------------------------- conversion


def test_physical_and_logical_decode(model: LdfModel) -> None:
    pos = model.signal("Seat_Position")
    assert raw_to_value(pos, 1234) == DecodedSignal("Seat_Position", 1234, 123.4, "mm")
    assert raw_to_value(pos, 65535).logical == "Invalid"
    temp = model.signal("Seat_Temp")
    assert raw_to_value(temp, 80).physical == 0.0  # 80 * 0.5 - 40
    assert raw_to_value(temp, 80).display == "0 degC"
    assert raw_to_value(model.signal("Seat_Motor"), 1).display == "Forward"
    assert raw_to_value(model.signal("Seat_Error"), 1).display == "1"


def test_value_to_raw(model: LdfModel) -> None:
    assert value_to_raw(model.signal("Seat_Position"), 123.4) == 1234
    assert value_to_raw(model.signal("Seat_Position"), "Invalid") == 65535
    assert value_to_raw(model.signal("Seat_Temp"), -40) == 0
    assert value_to_raw(model.signal("Seat_Temp"), 85) == 250
    assert value_to_raw(model.signal("Seat_Temp"), 100, raw=True) == 100
    assert value_to_raw(model.signal("Seat_Error"), True) == 1
    assert value_to_raw(model.signal("Cmd_Counter"), 15) == 15


@pytest.mark.parametrize(
    ("name", "value", "error", "message"),
    [
        ("Seat_Temp", 86.0, ValueError, "out of range"),
        ("Seat_Motor", "Sideways", ValueError, "unknown logical value"),
        ("Seat_Error", "On", ValueError, "choices: none"),
        ("Cmd_Counter", 16, ValueError, "does not fit"),
        ("Cmd_Counter", 1.5, ValueError, "integer"),
        ("Cmd_Counter", b"\x01", TypeError, "scalar"),
    ],
)
def test_value_to_raw_errors(
    model: LdfModel, name: str, value: object, error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        value_to_raw(model.signal(name), value)  # type: ignore[arg-type]


# ----------------------------------------------------------------- frames


def test_initial_data(model: LdfModel) -> None:
    assert initial_data(model.frame("SeatStatus")) == bytes([0xFF, 0xFF, 0x00, 0x00])
    assert initial_data(model.frame("LightConfig")) == bytes([128])
    assert initial_data(model.frame("SeatTemp")) == bytes([80])


def test_encode_master_cmd_by_physical_and_logical(model: LdfModel) -> None:
    frame = model.frame("MasterCmd")
    data = encode(frame, {"Cmd_Mode": "Eco", "Cmd_Counter": 5, "Cmd_Brightness": 50.0})
    assert data == bytes([0x16, 0x64])


def test_encode_keeps_base_for_other_signals(model: LdfModel) -> None:
    frame = model.frame("MasterCmd")
    data = encode(frame, {"Cmd_Counter": 7}, base=bytes([0x16, 0x64]))
    assert data == bytes([0x1E, 0x64])


def test_encode_errors(model: LdfModel) -> None:
    frame = model.frame("MasterCmd")
    with pytest.raises(KeyError, match="no signal"):
        encode(frame, {"Nope": 1})
    with pytest.raises(ValueError, match="2 bytes"):
        encode(frame, {}, base=b"\x00")


def test_decode_seat_status(model: LdfModel) -> None:
    decoded = decode(model.frame("SeatStatus"), bytes([0xD2, 0x04, 0x05, 0x00]))
    assert [(d.name, d.display) for d in decoded] == [
        ("Seat_Position", "123.4 mm"),
        ("Seat_Motor", "Forward"),
        ("Seat_Error", "1"),
        ("Seat_RespErr", "0"),
    ]


def test_decode_short_response_skips_missing_signals(model: LdfModel) -> None:
    decoded = decode(model.frame("SeatStatus"), bytes([0xD2, 0x04]))
    assert [d.name for d in decoded] == ["Seat_Position"]


def test_byte_array_signal() -> None:
    sig = SignalDef(name="Serial", width=24, init=(1, 2, 3), publisher="S")
    frame = FrameDef(id=0x05, name="F", length=4, publisher="S", signals=(SignalPlacement(8, sig),))
    assert initial_data(frame) == bytes([0, 1, 2, 3])
    data = encode(frame, {"Serial": b"\xaa\xbb\xcc"})
    assert data == bytes([0, 0xAA, 0xBB, 0xCC])
    (decoded,) = decode(frame, data)
    assert decoded.raw == b"\xaa\xbb\xcc"
    assert decoded.display == "AA BB CC"
    with pytest.raises(ValueError, match="needs 3 bytes"):
        encode(frame, {"Serial": b"\x01"})
    with pytest.raises(TypeError, match="byte array"):
        encode(frame, {"Serial": 5})


# ----------------------------------------------------------------- properties


def _raw_values(frame: FrameDef) -> st.SearchStrategy[dict[str, int]]:
    return st.fixed_dictionaries(
        {
            p.signal.name: st.integers(min_value=0, max_value=(1 << p.signal.width) - 1)
            for p in frame.signals
        }
    )


@pytest.mark.parametrize("frame_id", sorted(MODEL.frames))
@settings(max_examples=50, deadline=None)
@given(data=st.data())
def test_roundtrip_and_matches_ldfparser(frame_id: int, data: st.DataObject) -> None:
    frame = MODEL.frame(frame_id)
    values = data.draw(_raw_values(frame))
    payload = encode(frame, values, raw=True)
    assert {d.name: d.raw for d in decode(frame, payload)} == values
    reference = REFERENCE.get_frame(frame.name)
    assert bytes(reference.encode_raw(values)) == payload
