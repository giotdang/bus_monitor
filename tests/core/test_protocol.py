"""Task 1.1: protected identifier, checksum and frame timing."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from lin_core.protocol import (
    checksum,
    checksum_model_for,
    frame_id_from_pid,
    frame_timing,
    pid,
    verify_checksum,
)
from lin_core.types import ChecksumModel, LinVersion

frame_ids = st.integers(min_value=0, max_value=0x3F)
payloads = st.binary(min_size=1, max_size=8)


# Values from the LIN 2.2A protected identifier table.
@pytest.mark.parametrize(
    ("frame_id", "expected"),
    [
        (0x00, 0x80),
        (0x01, 0xC1),
        (0x10, 0x50),
        (0x20, 0x20),
        (0x30, 0xF0),
        (0x3C, 0x3C),
        (0x3D, 0x7D),
        (0x3E, 0xFE),
        (0x3F, 0xBF),
    ],
)
def test_pid_known_values(frame_id: int, expected: int) -> None:
    assert pid(frame_id) == expected


def test_pid_is_unique_for_all_ids() -> None:
    assert len({pid(i) for i in range(64)}) == 64


def test_frame_id_from_pid_rejects_non_byte() -> None:
    with pytest.raises(ValueError, match="one byte"):
        frame_id_from_pid(0x100)


@given(frame_ids)
def test_pid_roundtrip(frame_id: int) -> None:
    assert frame_id_from_pid(pid(frame_id)) == frame_id


@given(frame_ids, st.integers(min_value=6, max_value=7))
def test_pid_single_parity_flip_is_rejected(frame_id: int, bit: int) -> None:
    with pytest.raises(ValueError, match="parity"):
        frame_id_from_pid(pid(frame_id) ^ (1 << bit))


@pytest.mark.parametrize("bad", [-1, 0x40, 0xFF])
def test_pid_rejects_out_of_range(bad: int) -> None:
    with pytest.raises(ValueError, match="must be 0"):
        pid(bad)


def test_spec_checksum_arithmetic_example() -> None:
    # LIN 2.x spec worked example: bytes 4A 55 93 E5 -> carry sum 0x19 -> checksum 0xE6.
    # (The example's 0x4A is used only as a byte value, so it goes through the classic sum.)
    assert checksum(bytes([0x4A, 0x55, 0x93, 0xE5]), ChecksumModel.CLASSIC) == 0xE6


def test_enhanced_checksum_includes_pid() -> None:
    # id 0x0A -> PID 0xCA; CA+55+93+E5 with carry = 0x99 -> checksum 0x66.
    assert pid(0x0A) == 0xCA
    assert checksum(bytes([0x55, 0x93, 0xE5]), ChecksumModel.ENHANCED, 0x0A) == 0x66


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (bytes([0x00]), 0xFF),
        (bytes([0xFF]), 0x00),
        (bytes([0x01, 0x02, 0x03]), 0xF9),
        (bytes([0xFF, 0xFF]), 0x00),  # 0x1FE -> 0xFF with carry -> inverted 0x00
        (bytes([0x80, 0x80]), 0xFE),  # 0x100 -> 0x01 with carry -> inverted 0xFE
    ],
)
def test_classic_checksum_vectors(data: bytes, expected: int) -> None:
    assert checksum(data, ChecksumModel.CLASSIC) == expected


@given(payloads, frame_ids)
def test_checksum_makes_carry_sum_ff(data: bytes, frame_id: int) -> None:
    # Receiver rule: carry-sum of (PID +) data + checksum == 0xFF.
    for model, prefix in (
        (ChecksumModel.CLASSIC, b""),
        (ChecksumModel.ENHANCED, bytes([pid(frame_id)])),
    ):
        total = 0
        for byte in prefix + data + bytes([checksum(data, model, frame_id)]):
            total += byte
            if total > 0xFF:
                total -= 0xFF
        assert total == 0xFF


def test_verify_checksum() -> None:
    data = bytes([0x55, 0x93, 0xE5])
    assert verify_checksum(data, 0x66, ChecksumModel.ENHANCED, 0x0A)
    assert not verify_checksum(data, 0xE6, ChecksumModel.ENHANCED, 0x0A)


def test_enhanced_checksum_requires_frame_id() -> None:
    with pytest.raises(ValueError, match="frame id"):
        checksum(b"\x01", ChecksumModel.ENHANCED)


def test_checksum_rejects_long_data() -> None:
    with pytest.raises(ValueError, match="at most 8"):
        checksum(bytes(9), ChecksumModel.CLASSIC)


@pytest.mark.parametrize(
    ("frame_id", "version", "expected"),
    [
        (0x10, LinVersion.V2_1, ChecksumModel.ENHANCED),
        (0x10, LinVersion.V2_2, ChecksumModel.ENHANCED),
        (0x10, LinVersion.V1_3, ChecksumModel.CLASSIC),
        (0x3C, LinVersion.V2_2, ChecksumModel.CLASSIC),
        (0x3D, LinVersion.V2_0, ChecksumModel.CLASSIC),
        (0x3B, LinVersion.V2_0, ChecksumModel.ENHANCED),
    ],
)
def test_checksum_model_for(frame_id: int, version: LinVersion, expected: ChecksumModel) -> None:
    assert checksum_model_for(frame_id, version) is expected


def test_frame_timing_8_bytes_19200() -> None:
    # 34 + 10 * 9 = 124 bits at 19200 bit/s = 6458.33 us; max = 1.4x.
    timing = frame_timing(8, 19200)
    assert timing.nominal_us == pytest.approx(6458.333, abs=0.01)
    assert timing.max_us == pytest.approx(9041.667, abs=0.01)


def test_frame_timing_2_bytes_9600() -> None:
    # 34 + 30 = 64 bits at 9600 bit/s = 6666.67 us.
    assert frame_timing(2, 9600).nominal_us == pytest.approx(6666.667, abs=0.01)


@pytest.mark.parametrize(
    ("length", "baud", "message"),
    [(9, 19200, "data length"), (-1, 19200, "data length"), (2, 0, "baudrate")],
)
def test_frame_timing_rejects_bad_input(length: int, baud: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        frame_timing(length, baud)
