"""LIN protocol arithmetic: protected identifier, checksum, frame timing.

References: LIN specification 2.2A, sections 2.3.1.3 (protected identifier),
2.3.1.5 (checksum) and 2.3.2 (frame slots).
"""

from __future__ import annotations

from dataclasses import dataclass

from lin_core.types import (
    MAX_DATA_LENGTH,
    ChecksumModel,
    LinVersion,
    check_frame_id,
)

#: First identifier reserved for diagnostic / user-defined frames; these always use
#: the classic checksum.
FIRST_CLASSIC_ONLY_ID = 0x3C

#: Bits of a frame header: break (>= 13) + delimiter (1) + sync (10) + PID (10).
HEADER_BITS = 34

#: Nominal frame time may be stretched by 40 % (LIN 2.x, T_frame_max = 1.4 * T_frame_nominal).
FRAME_TOLERANCE = 1.4


def _bit(value: int, n: int) -> int:
    return (value >> n) & 1


def pid(frame_id: int) -> int:
    """Protected identifier: 6-bit id plus parity bits P0 (bit 6) and P1 (bit 7)."""
    check_frame_id(frame_id)
    p0 = _bit(frame_id, 0) ^ _bit(frame_id, 1) ^ _bit(frame_id, 2) ^ _bit(frame_id, 4)
    p1 = 1 ^ (_bit(frame_id, 1) ^ _bit(frame_id, 3) ^ _bit(frame_id, 4) ^ _bit(frame_id, 5))
    return frame_id | (p0 << 6) | (p1 << 7)


def frame_id_from_pid(protected_id: int) -> int:
    """Inverse of :func:`pid`. Raises ValueError if the parity bits are wrong."""
    if not 0 <= protected_id <= 0xFF:
        raise ValueError(f"PID must be one byte, got {protected_id!r}")
    frame_id = protected_id & 0x3F
    if pid(frame_id) != protected_id:
        raise ValueError(f"PID 0x{protected_id:02X} has invalid parity")
    return frame_id


def checksum_model_for(frame_id: int, version: LinVersion) -> ChecksumModel:
    """Checksum model the LIN spec prescribes for ``frame_id`` under ``version``."""
    check_frame_id(frame_id)
    if version is LinVersion.V1_3 or frame_id >= FIRST_CLASSIC_ONLY_ID:
        return ChecksumModel.CLASSIC
    return ChecksumModel.ENHANCED


def _carry_sum(values: bytes | bytearray) -> int:
    total = 0
    for value in values:
        total += value
        if total > 0xFF:
            total -= 0xFF  # add the carry back in ("sum with carry")
    return total


def checksum(data: bytes, model: ChecksumModel, frame_id: int | None = None) -> int:
    """Checksum byte of a response.

    ``frame_id`` is required for the enhanced model, whose sum includes the PID.
    """
    if len(data) > MAX_DATA_LENGTH:
        raise ValueError(f"LIN data is at most 8 bytes, got {len(data)}")
    if model is ChecksumModel.ENHANCED:
        if frame_id is None:
            raise ValueError("enhanced checksum needs the frame id")
        payload = bytes([pid(frame_id)]) + data
    else:
        payload = data
    return 0xFF - _carry_sum(payload)


def verify_checksum(
    data: bytes, received: int, model: ChecksumModel, frame_id: int | None = None
) -> bool:
    return checksum(data, model, frame_id) == received


@dataclass(frozen=True, slots=True)
class FrameTiming:
    """Duration of a complete frame (header + response) in microseconds."""

    nominal_us: float
    max_us: float


def frame_timing(data_length: int, baudrate: int) -> FrameTiming:
    """Nominal and maximum duration of a frame with ``data_length`` data bytes.

    T_header = 34 bits, T_response = 10 * (N + 1) bits (data + checksum),
    maximum = 1.4 * nominal.
    """
    if not 0 <= data_length <= MAX_DATA_LENGTH:
        raise ValueError(f"data length must be 0..8, got {data_length}")
    if baudrate <= 0:
        raise ValueError(f"baudrate must be positive, got {baudrate}")
    bits = HEADER_BITS + 10 * (data_length + 1)
    nominal = bits * 1_000_000 / baudrate
    return FrameTiming(nominal_us=nominal, max_us=nominal * FRAME_TOLERANCE)
