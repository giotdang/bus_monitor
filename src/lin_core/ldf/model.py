"""Immutable, library-independent description of a LIN cluster (from an LDF)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType

from lin_core.protocol import checksum_model_for
from lin_core.types import ChecksumModel, LinVersion


class IssueSeverity(Enum):
    WARNING = 1  # model is usable
    ERROR = 2  # model could not be built (or part of it is missing)


@dataclass(frozen=True, slots=True)
class LdfIssue:
    severity: IssueSeverity
    message: str
    line: int | None = None
    column: int | None = None

    def __str__(self) -> str:
        where = f"line {self.line}: " if self.line is not None else ""
        return f"{self.severity.name.lower()}: {where}{self.message}"


@dataclass(frozen=True, slots=True)
class PhysicalRange:
    """physical = raw * scale + offset, for raw in [raw_min, raw_max]."""

    raw_min: int
    raw_max: int
    scale: float
    offset: float
    unit: str = ""


@dataclass(frozen=True, slots=True)
class LogicalValue:
    raw: int
    text: str


@dataclass(frozen=True, slots=True)
class Encoding:
    name: str
    physical: tuple[PhysicalRange, ...] = ()
    logical: tuple[LogicalValue, ...] = ()


@dataclass(frozen=True, slots=True)
class SignalDef:
    name: str
    width: int  # bits
    init: int | tuple[int, ...]  # tuple for byte-array signals
    publisher: str
    subscribers: tuple[str, ...] = ()
    encoding: Encoding | None = None

    @property
    def is_byte_array(self) -> bool:
        return isinstance(self.init, tuple)


@dataclass(frozen=True, slots=True)
class SignalPlacement:
    offset: int  # bit offset inside the frame (LSB of byte 0 = bit 0)
    signal: SignalDef


class FrameKind(Enum):
    UNCONDITIONAL = 1
    DIAGNOSTIC = 2


@dataclass(frozen=True, slots=True)
class FrameDef:
    id: int
    name: str
    length: int  # bytes
    publisher: str | None  # None for the slave response frame (any slave may answer)
    signals: tuple[SignalPlacement, ...] = ()
    kind: FrameKind = FrameKind.UNCONDITIONAL


@dataclass(frozen=True, slots=True)
class Slot:
    frame_id: int
    delay_ms: float
    label: str  # frame name, or the command name for diagnostic commands (e.g. "AssignNad")


@dataclass(frozen=True, slots=True)
class ScheduleDef:
    name: str
    slots: tuple[Slot, ...]

    @property
    def cycle_ms(self) -> float:
        return sum(slot.delay_ms for slot in self.slots)


@dataclass(frozen=True, slots=True)
class MasterDef:
    name: str
    timebase_ms: float
    jitter_ms: float


@dataclass(frozen=True, slots=True)
class SlaveDef:
    name: str
    protocol: LinVersion | None = None
    configured_nad: int | None = None
    response_error: str | None = None  # signal name


@dataclass(frozen=True)
class LdfModel:
    version: LinVersion
    baudrate: int
    master: MasterDef
    slaves: tuple[SlaveDef, ...]
    signals: Mapping[str, SignalDef]
    frames: Mapping[int, FrameDef]  # by frame id
    schedules: Mapping[str, ScheduleDef]
    channel: str | None = None
    _frames_by_name: Mapping[str, FrameDef] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "signals", MappingProxyType(dict(self.signals)))
        object.__setattr__(self, "frames", MappingProxyType(dict(self.frames)))
        object.__setattr__(self, "schedules", MappingProxyType(dict(self.schedules)))
        by_name = {frame.name: frame for frame in self.frames.values()}
        object.__setattr__(self, "_frames_by_name", MappingProxyType(by_name))

    @property
    def node_names(self) -> tuple[str, ...]:
        return (self.master.name, *(slave.name for slave in self.slaves))

    def frame(self, key: int | str) -> FrameDef:
        """Frame by id or by name. Raises KeyError if unknown."""
        if isinstance(key, int):
            return self.frames[key]
        return self._frames_by_name[key]

    def signal(self, name: str) -> SignalDef:
        return self.signals[name]

    def frames_published_by(self, node: str) -> tuple[FrameDef, ...]:
        return tuple(
            frame
            for frame in sorted(self.frames.values(), key=lambda f: f.id)
            if frame.publisher == node
        )

    def checksum_model(self, frame_id: int) -> ChecksumModel:
        return checksum_model_for(frame_id, self.version)
