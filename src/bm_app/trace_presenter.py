"""What the Trace window shows, as plain data (Qt-free, so it is testable).

- :func:`describe_row` turns a stored trace row into the texts of one table row.
- :func:`decode_row` decodes the signals of a row with the database of the row's own
  network (done on display only, never stored, so a million events cost no extra memory).
- :class:`FixedTable` is the "Fixed" mode: one row per frame id, updated in place,
  with count, cycle time and the bytes that changed.
- :func:`row_matcher` builds the filter predicate for the text box.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from bm_core.codec import DecodedSignal
from bm_core.db import FrameKey, SignalDatabase, key_of
from bm_core.trace_store import Row, TraceFilter
from bm_core.types import CanEventKind, Direction, EventKind, LinEvent

_ERROR_TEXT: dict[EventKind | CanEventKind, str] = {
    EventKind.NO_RESPONSE: "No response",
    EventKind.CHECKSUM_ERROR: "Checksum error",
    EventKind.SYNC_ERROR: "Sync error",
    EventKind.BIT_ERROR: "Bit error",
    EventKind.BUS_ERROR: "Bus error",
    EventKind.WAKEUP: "Wakeup",
    EventKind.SLEEP: "Go to sleep",
}
_DIR_TEXT = {Direction.TX: "Tx", Direction.RX: "Rx"}
MAX_SUMMARY_SIGNALS = 6

DatabaseMap = Mapping[int, SignalDatabase]  # decoding database by network id


@dataclass(frozen=True, slots=True)
class RowText:
    time_s: str
    direction: str
    frame_id: str
    frame_name: str
    dlc: str
    data: str
    checksum: str
    decoded: str
    note: str
    is_error: bool
    has_signals: bool  # the row can be expanded


def frame_name(db: SignalDatabase | None, key: FrameKey | None) -> str:
    if db is None or key is None:
        return ""
    info = db.frame(key)
    return info.name if info is not None else ""


def _is_good_frame(row: Row) -> bool:
    if row.kind is EventKind.FRAME:
        return True
    return row.kind is CanEventKind.FRAME and not row.remote


def decode_row(row: Row, databases: DatabaseMap) -> list[DecodedSignal]:
    """Signals of a good frame; empty for errors, remote frames, unknown ids or no database."""
    db = databases.get(row.network)
    key = key_of(row)
    if db is None or key is None or not _is_good_frame(row):
        return []
    return db.decode(key, row.data)


def summarize(signals: list[DecodedSignal], limit: int = MAX_SUMMARY_SIGNALS) -> str:
    parts = [f"{s.name}={s.display}" for s in signals[:limit]]
    if len(signals) > limit:
        parts.append(f"… +{len(signals) - limit}")
    return ", ".join(parts)


def describe_row(row: Row, databases: DatabaseMap) -> RowText:
    t_us, kind, frame_id, direction, data, checksum = (
        row.t_us,
        row.kind,
        row.frame_id,
        row.direction,
        row.data,
        row.checksum,
    )
    is_error = kind in _ERROR_TEXT and kind not in (EventKind.WAKEUP, EventKind.SLEEP)
    if kind is EventKind.FRAME or kind is CanEventKind.FRAME:
        signals = decode_row(row, databases)
        decoded = summarize(signals)
        note = ""
    else:
        signals = []
        decoded = "(not decoded: bad checksum)" if kind is EventKind.CHECKSUM_ERROR else ""
        note = _ERROR_TEXT.get(kind, kind.name.replace("_", " ").capitalize())
    has_data = kind in (EventKind.FRAME, EventKind.CHECKSUM_ERROR, CanEventKind.FRAME)
    sum_text = ""
    if checksum is not None:
        sum_text = f"{checksum:02X} " + ("✓" if kind is EventKind.FRAME else "✗")
    return RowText(
        time_s=f"{t_us / 1e6:.6f}",
        direction=_DIR_TEXT[direction] if has_data else "",
        frame_id="" if frame_id is None else f"0x{frame_id:02X}",
        frame_name=frame_name(databases.get(row.network), key_of(row)),
        dlc=str(len(data)) if has_data else "-" if frame_id is not None else "",
        data=data.hex(" ").upper() if has_data else "-" if frame_id is not None else "",
        checksum=sum_text if has_data else "-" if frame_id is not None else "",
        decoded=decoded,
        note=note,
        is_error=is_error,
        has_signals=bool(signals),
    )


def _search_text(db: SignalDatabase | None, key: FrameKey) -> str:
    info = db.frame(key) if db is not None else None
    return "" if info is None else " ".join([info.name, *info.signals]).lower()


def row_matcher(text: str, errors_only: bool, databases: DatabaseMap) -> Callable[[Row], bool]:
    """Filter for the text box: matches id (``0x10`` or ``10``), frame name or signal name,
    looked up in the database of the row's own network (TR-15).

    Every word must match (AND); case does not matter.
    """
    words = [w.lower() for w in text.split()]
    base = TraceFilter(errors_only=errors_only)
    names: dict[tuple[int, FrameKey], str] = {}  # (network, key) -> names, filled lazily

    def matches(row: Row) -> bool:
        if not base.matches(row):
            return False
        if not words:
            return True
        key = key_of(row)
        if key is None:
            haystack = ""
        else:
            cached = names.get((row.network, key))
            if cached is None:
                cached = names[(row.network, key)] = _search_text(databases.get(row.network), key)
            haystack = f"0x{key.frame_id:02x} {cached}"
        return all(w in haystack for w in words)

    return matches


def id_matcher(
    text: str, errors_only: bool, db: SignalDatabase | None
) -> Callable[[FixedRow], bool]:
    """Same text filter as :func:`row_matcher`, for the rows of the Fixed mode."""
    words = [w.lower() for w in text.split()]

    def matches(row: FixedRow) -> bool:
        if errors_only and row.errors == 0:
            return False
        if not words:
            return True
        haystack = f"0x{row.frame_id:02x} {_search_text(db, FrameKey(row.frame_id))}"
        return all(w in haystack for w in words)

    return matches


# --------------------------------------------------------------------- fixed mode


@dataclass(slots=True)
class FixedRow:
    frame_id: int
    direction: Direction = Direction.RX
    count: int = 0
    errors: int = 0
    last_t_us: int = 0
    cycle_sum_us: int = 0
    cycle_min_us: int | None = None
    cycle_max_us: int | None = None
    data: bytes = b""  # last good response
    changed: frozenset[int] = field(default_factory=frozenset)  # byte positions that differ
    last_error: str = ""
    error_count_by_text: dict[str, int] = field(default_factory=dict)

    @property
    def cycle_avg_us(self) -> float | None:
        return self.cycle_sum_us / (self.count - 1) if self.count > 1 else None


class FixedTable:
    """One row per frame id, kept up to date from the event stream."""

    def __init__(self) -> None:
        self.rows: dict[int, FixedRow] = {}

    def clear(self) -> None:
        self.rows.clear()

    def update(self, events: Iterable[LinEvent]) -> set[int]:
        """Apply events; return the ids whose row changed."""
        touched: set[int] = set()
        for e in events:
            if e.frame_id is None:
                continue
            row = self.rows.get(e.frame_id)
            if row is None:
                row = self.rows[e.frame_id] = FixedRow(e.frame_id)
            touched.add(e.frame_id)
            if row.count:
                cycle = e.t_us - row.last_t_us
                row.cycle_sum_us += cycle
                row.cycle_min_us = (
                    cycle if row.cycle_min_us is None else min(row.cycle_min_us, cycle)
                )
                row.cycle_max_us = (
                    cycle if row.cycle_max_us is None else max(row.cycle_max_us, cycle)
                )
            row.count += 1
            row.last_t_us = e.t_us
            if e.kind is EventKind.FRAME:
                if row.data:
                    row.changed = frozenset(
                        i for i, b in enumerate(e.data) if i >= len(row.data) or row.data[i] != b
                    )
                row.data = e.data
                row.direction = e.direction
            elif e.kind in _ERROR_TEXT:
                row.errors += 1
                text = _ERROR_TEXT[e.kind]
                row.last_error = text
                row.error_count_by_text[text] = row.error_count_by_text.get(text, 0) + 1
        return touched

    def sorted_ids(self) -> list[int]:
        return sorted(self.rows)


def format_cycle(row: FixedRow) -> str:
    avg = row.cycle_avg_us
    if avg is None or row.cycle_min_us is None or row.cycle_max_us is None:
        return "-"
    return f"{avg / 1000:.1f} / {row.cycle_min_us / 1000:.1f} / {row.cycle_max_us / 1000:.1f}"


def decode_fixed(row: FixedRow, db: SignalDatabase | None) -> list[DecodedSignal]:
    if db is None or not row.data:
        return []
    return db.decode(FrameKey(row.frame_id), row.data)
