"""Latest value of every signal seen on the bus (Qt-free).

Only the last good frame of each id in a batch is decoded, so a burst of
thousands of events costs a handful of decodes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from bm_core.db import FrameKey, SignalDatabase, key_of
from bm_core.types import BusEvent, CanEvent, CanEventKind, EventKind


@dataclass(frozen=True, slots=True)
class SignalValue:
    name: str
    frame: str
    value: str  # display text: logical name, or physical value with unit, or raw
    raw: str
    t_us: int
    changes: int  # how many times the value changed since the last clear


class SignalMonitor:
    def __init__(self, db: SignalDatabase | None = None) -> None:
        self._db = db
        self._values: dict[tuple[str, str], SignalValue] = {}  # (frame, signal)

    @property
    def database(self) -> SignalDatabase | None:
        return self._db

    def set_database(self, db: SignalDatabase | None) -> None:
        self._db = db
        self.clear()

    def clear(self) -> None:
        self._values.clear()

    def update(self, events: Iterable[BusEvent]) -> int:
        """Apply events of one network; returns how many signals were refreshed."""
        db = self._db
        if db is None:
            return 0
        last: dict[FrameKey, BusEvent] = {}
        for event in events:
            key = key_of(event)
            if key is not None and _is_good_frame(event):
                last[key] = event
        refreshed = 0
        for key, event in last.items():
            info = db.frame(key)
            if info is None:
                continue
            for signal in db.decode(key, event.data):
                raw = (
                    signal.raw.hex(" ").upper()
                    if isinstance(signal.raw, bytes)
                    else f"0x{signal.raw:02X}"
                )
                old = self._values.get((info.name, signal.name))
                changed = old is None or old.raw != raw
                self._values[(info.name, signal.name)] = SignalValue(
                    signal.name,
                    info.name,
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


def _is_good_frame(event: BusEvent) -> bool:
    if isinstance(event, CanEvent):
        return event.kind is CanEventKind.FRAME and not event.remote
    return event.kind is EventKind.FRAME
