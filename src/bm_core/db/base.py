"""What every signal database offers, whatever its file format (LDF, DBC).

Frames are looked up by :class:`FrameKey`, so the same database decodes
events, stored trace rows and Fixed-mode rows alike.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePath
from typing import NamedTuple, Protocol, runtime_checkable

from bm_core.codec import DecodedSignal, Value
from bm_core.network import BusKind
from bm_core.trace_store import Row
from bm_core.types import BusEvent, CanEvent


class FrameKey(NamedTuple):
    """LIN frame id, or CAN id plus the 29-bit flag (11-bit 0x100 and 29-bit 0x100 differ)."""

    frame_id: int
    extended: bool = False


def key_of(item: BusEvent | Row) -> FrameKey | None:
    """The frame key of an event or trace row; ``None`` when it carries no id."""
    if isinstance(item, Row):
        return None if item.frame_id is None else FrameKey(item.frame_id, item.extended)
    if isinstance(item, CanEvent):
        return FrameKey(item.can_id, item.extended)
    return None if item.frame_id is None else FrameKey(item.frame_id)


def format_key(key: FrameKey) -> str:
    """``0x1A0``, or ``0x18DAF110x`` for a 29-bit id (as in the Trace)."""
    return f"0x{key.frame_id:X}" + ("x" if key.extended else "")


@dataclass(frozen=True, slots=True)
class FrameInfo:
    key: FrameKey
    name: str
    length: int  # bytes
    sender: str  # "" when the database names none
    signals: tuple[str, ...]
    fd: bool
    source: str  # the file that defines the frame


class IssueLevel(Enum):
    WARNING = 1
    ERROR = 2


@dataclass(frozen=True, slots=True)
class DatabaseIssue:
    source: str  # file path
    level: IssueLevel
    message: str  # English
    line: int | None = None

    def __str__(self) -> str:
        where = PurePath(self.source).name or self.source
        if self.line is not None:
            where += f" line {self.line}"
        return f"{where}: {self.message}"


class DatabaseLoadError(Exception):
    def __init__(self, issue: DatabaseIssue) -> None:
        super().__init__(str(issue))
        self.issue = issue


@runtime_checkable
class SignalDatabase(Protocol):
    source: str
    kind: BusKind
    issues: tuple[DatabaseIssue, ...]

    def frame(self, key: FrameKey) -> FrameInfo | None: ...

    def decode(self, key: FrameKey, data: bytes) -> list[DecodedSignal]: ...

    def encode(
        self, key: FrameKey, values: Mapping[str, Value], base: bytes | None = None
    ) -> bytes: ...

    def frames(self) -> Iterable[FrameInfo]: ...
