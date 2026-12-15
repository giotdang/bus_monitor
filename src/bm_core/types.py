"""Shared value types for the whole application.

Everything here is immutable and free of I/O so it can cross thread boundaries
(dispatcher -> GUI queue) without copying or locking.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import Enum

MAX_FRAME_ID = 0x3F
MAX_DATA_LENGTH = 8
MAX_CAN_STD_ID = 0x7FF
MAX_CAN_EXT_ID = 0x1FFF_FFFF
MAX_CAN_DATA_LENGTH = 8
#: payload lengths a CAN FD frame can have
CAN_FD_LENGTHS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


class Role(Enum):
    """Role of this application on the bus."""

    MASTER = 1
    SLAVE = 2


class LinVersion(Enum):
    V1_3 = "1.3"
    V2_0 = "2.0"
    V2_1 = "2.1"
    V2_2 = "2.2"

    @classmethod
    def parse(cls, text: str) -> LinVersion:
        """Parse "2.2", "2.2A", "2.1" ... into a version. LIN 2.2A maps to V2_2."""
        normalized = text.strip().upper().removesuffix("A")
        for member in cls:
            if member.value == normalized:
                return member
        raise ValueError(f"unsupported LIN version: {text!r}")


class ChecksumModel(Enum):
    CLASSIC = 1  # data bytes only (LIN 1.x, diagnostic frames)
    ENHANCED = 2  # PID + data bytes (LIN 2.x)


class Direction(Enum):
    RX = 1  # response came from another node
    TX = 2  # response was sent by this channel


class Fault(Enum):
    """Deliberate response faults for testing an ECU (TX-07) or the app itself."""

    NO_RESPONSE = 1  # stay silent after the header
    WRONG_CHECKSUM = 2  # answer with the other checksum model


class EventKind(Enum):
    FRAME = 1
    NO_RESPONSE = 2
    CHECKSUM_ERROR = 3
    SYNC_ERROR = 4
    BIT_ERROR = 5
    BUS_ERROR = 6
    WAKEUP = 7
    SLEEP = 8
    MARKER = 9


def check_frame_id(frame_id: int) -> int:
    """Return ``frame_id`` if it is a valid 6-bit LIN identifier, else raise ValueError."""
    if not 0 <= frame_id <= MAX_FRAME_ID:
        raise ValueError(f"LIN frame id must be 0..0x3F, got {frame_id!r}")
    return frame_id


@dataclass(frozen=True, slots=True)
class LinConfig:
    """How a channel is opened."""

    channel: str  # e.g. "VN1611 #1234 LIN1" or "sim:0"
    role: Role
    baudrate: int = 19200
    version: LinVersion = LinVersion.V2_1

    def __post_init__(self) -> None:
        if not 1000 <= self.baudrate <= 20000:
            raise ValueError(f"LIN baudrate must be 1000..20000 bit/s, got {self.baudrate}")


@dataclass(frozen=True, slots=True)
class LinEvent:
    """One bus event, as delivered by every LinBus backend."""

    t_us: int  # hardware timestamp in microseconds since Start
    kind: EventKind
    frame_id: int | None = None
    data: bytes = b""
    checksum: int | None = None
    checksum_model: ChecksumModel | None = None
    direction: Direction = Direction.RX
    raw_flags: int = 0  # original backend flags, kept for debugging
    network: int = 0  # NetworkDef.id; set by the dispatcher, 0 = not tagged

    def __post_init__(self) -> None:
        if self.frame_id is not None:
            check_frame_id(self.frame_id)
        if len(self.data) > MAX_DATA_LENGTH:
            raise ValueError(f"LIN data is at most 8 bytes, got {len(self.data)}")
        if self.checksum is not None and not 0 <= self.checksum <= 0xFF:
            raise ValueError(f"checksum must be one byte, got {self.checksum!r}")

    @property
    def dlc(self) -> int:
        return len(self.data)

    @property
    def is_error(self) -> bool:
        return self.kind in _ERROR_KINDS


_ERROR_KINDS = frozenset(
    {
        EventKind.NO_RESPONSE,
        EventKind.CHECKSUM_ERROR,
        EventKind.SYNC_ERROR,
        EventKind.BIT_ERROR,
        EventKind.BUS_ERROR,
    }
)


class CanEventKind(Enum):
    FRAME = 1
    ERROR_FRAME = 2
    ERROR_ACTIVE = 3  # controller state changes
    ERROR_PASSIVE = 4
    BUS_OFF = 5
    BUS_ERROR = 6  # the backend failed (driver error, device unplugged)
    MARKER = 7


_CAN_ERROR_KINDS = frozenset(
    {
        CanEventKind.ERROR_FRAME,
        CanEventKind.ERROR_PASSIVE,
        CanEventKind.BUS_OFF,
        CanEventKind.BUS_ERROR,
    }
)


@dataclass(frozen=True, slots=True)
class CanEvent:
    """One CAN / CAN FD bus event, as delivered by every CanBus backend."""

    t_us: int  # microseconds since the bus started
    kind: CanEventKind
    can_id: int = 0
    extended: bool = False
    remote: bool = False
    fd: bool = False
    brs: bool = False  # bit rate switch (FD)
    esi: bool = False  # error state indicator (FD)
    data: bytes = b""
    direction: Direction = Direction.RX
    network: int = 0

    def __post_init__(self) -> None:
        limit = MAX_CAN_EXT_ID if self.extended else MAX_CAN_STD_ID
        if not 0 <= self.can_id <= limit:
            width = "29-bit" if self.extended else "11-bit"
            raise ValueError(f"{width} CAN id must be 0..{limit:#x}, got {self.can_id!r}")
        if self.fd:
            if len(self.data) not in CAN_FD_LENGTHS:
                raise ValueError(f"CAN FD data length must be one of {CAN_FD_LENGTHS}")
        elif len(self.data) > MAX_CAN_DATA_LENGTH:
            raise ValueError(f"classic CAN data is at most 8 bytes, got {len(self.data)}")

    @property
    def dlc(self) -> int:
        return len(self.data)

    @property
    def is_error(self) -> bool:
        return self.kind in _CAN_ERROR_KINDS


BusEvent = LinEvent | CanEvent


def with_network(event: BusEvent, network: int) -> BusEvent:
    """``event`` tagged with the network it came from."""
    if event.network == network:
        return event
    return dataclasses.replace(event, network=network)
