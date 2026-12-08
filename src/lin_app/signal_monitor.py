"""Latest value of every signal seen on the bus (Qt-free).

Only the last good frame of each id in a batch is decoded, so a burst of
thousands of events costs a handful of decodes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from lin_core.codec import decode
from lin_core.ldf.model import LdfModel
from lin_core.types import EventKind, LinEvent


@dataclass(frozen=True, slots=True)
class SignalValue:
    name: str
    frame: str
    value: str  # display text: logical name, or physical value with unit, or raw
    raw: str
    t_us: int
    changes: int  # how many times the value changed since the last clear


class SignalMonitor:
    def __init__(self, ldf: LdfModel | None = None) -> None:
        self._ldf = ldf
        self._values: dict[str, SignalValue] = {}

    def set_ldf(self, ldf: LdfModel | None) -> None:
        self._ldf = ldf
        self.clear()

    def clear(self) -> None:
        self._values.clear()

    def update(self, events: Iterable[LinEvent]) -> int:
        """Apply events; returns how many signals were refreshed."""
        ldf = self._ldf
        if ldf is None:
            return 0
        last: dict[int, LinEvent] = {}
        for event in events:
            if event.kind is EventKind.FRAME and event.frame_id in ldf.frames:
                last[event.frame_id] = event  # type: ignore[index]
        refreshed = 0
        for frame_id, event in last.items():
            frame = ldf.frames[frame_id]
            for signal in decode(frame, event.data):
                raw = (
                    signal.raw.hex(" ").upper()
                    if isinstance(signal.raw, bytes)
                    else f"0x{signal.raw:02X}"
                )
                old = self._values.get(signal.name)
                changed = old is None or old.raw != raw
                self._values[signal.name] = SignalValue(
                    signal.name,
                    frame.name,
                    signal.display,
                    raw,
                    event.t_us,
                    (old.changes if old else 0) + (1 if changed and old else 0),
                )
                refreshed += 1
        return refreshed

    def values(self) -> list[SignalValue]:
        """Sorted by frame, then signal name."""
        return sorted(self._values.values(), key=lambda v: (v.frame, v.name))
