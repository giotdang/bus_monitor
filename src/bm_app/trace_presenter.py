"""What the Trace window shows, as plain data (Qt-free, so it is testable).

- :func:`describe_row` turns a stored trace row into the texts of one table row.
- :func:`decode_row` decodes the signals of a row with the database of the row's own
  network (done on display only, never stored, so a million events cost no extra memory).
- :class:`FixedTable` is the "Fixed" mode: one row per network and frame id (CAN
  11-bit and 29-bit ids apart), updated in place, with count, cycle time and the
  bytes that changed.
- :func:`row_matcher` builds the filter predicate for the text box and the
  network filter.
- Ids read ``0x1A0`` (CAN 11-bit), ``0x18DAF110x`` (CAN 29-bit), ``0x21`` (LIN).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from bm_core.codec import DecodedSignal
from bm_core.db import FrameKey, SignalDatabase, key_of
from bm_core.network import BusKind
from bm_core.trace_store import Row, TraceFilter
from bm_core.types import BusEvent, CanEvent, CanEventKind, Direction, EventKind, LinEvent

_ERROR_TEXT: dict[EventKind | CanEventKind, str] = {
    EventKind.NO_RESPONSE: "No response",
    EventKind.CHECKSUM_ERROR: "Checksum error",
    EventKind.SYNC_ERROR: "Sync error",
    EventKind.BIT_ERROR: "Bit error",
    EventKind.BUS_ERROR: "Bus error",
    EventKind.WAKEUP: "Wakeup",
    EventKind.SLEEP: "Go to sleep",
}
_CAN_NOTE: dict[CanEventKind, str] = {
    CanEventKind.ERROR_FRAME: "Error frame",
    CanEventKind.ERROR_ACTIVE: "Error active",
    CanEventKind.ERROR_PASSIVE: "Error passive",
    CanEventKind.BUS_OFF: "Bus off",
    CanEventKind.BUS_ERROR: "Bus error",
    CanEventKind.MARKER: "Marker",
}
_CAN_ERRORS = frozenset(
    {
        CanEventKind.ERROR_FRAME,
        CanEventKind.ERROR_PASSIVE,
        CanEventKind.BUS_OFF,
        CanEventKind.BUS_ERROR,
    }
)
#: one color per network, by its position in the configuration (the 9th starts over)
NETWORK_COLORS = (
    "#cfe2ff", "#d1f2d9", "#ffe5b4", "#e8d5f5", "#ffd6e0", "#d4f1f4", "#fff3bf", "#e2e3e5",
)  # fmt: skip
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


def format_frame_id(frame_id: int, extended: bool, bus: BusKind) -> str:
    """``0x1A0`` (CAN 11-bit), ``0x18DAF110x`` (CAN 29-bit), ``0x21`` (LIN) (TR-12)."""
    if bus is BusKind.CAN:
        return f"0x{frame_id:08X}x" if extended else f"0x{frame_id:03X}"
    return f"0x{frame_id:02X}"


def format_id(row: Row) -> str:
    """The ID column of a trace row; empty for events that carry no id."""
    if row.frame_id is None or (row.bus is BusKind.CAN and row.kind is not CanEventKind.FRAME):
        return ""
    return format_frame_id(row.frame_id, row.extended, row.bus)


def network_colors(network_ids: Iterable[int]) -> dict[int, str]:
    """Color of each network, by its position in the configuration."""
    return {nid: NETWORK_COLORS[i % len(NETWORK_COLORS)] for i, nid in enumerate(network_ids)}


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
    if row.bus is BusKind.CAN:
        return _describe_can(row, databases)
    t_us, kind, frame_id, direction, data, checksum = (
        row.t_us,
        row.kind,
        row.frame_id,
        row.direction,
        row.data,
        row.checksum,
    )
    is_error = kind in _ERROR_TEXT and kind not in (EventKind.WAKEUP, EventKind.SLEEP)
    if kind is EventKind.FRAME:
        signals = decode_row(row, databases)
        decoded = summarize(signals)
        note = ""
    else:
        signals = []
        decoded = "(not decoded: bad checksum)" if kind is EventKind.CHECKSUM_ERROR else ""
        note = _ERROR_TEXT.get(kind, kind.name.replace("_", " ").capitalize())
    has_data = kind in (EventKind.FRAME, EventKind.CHECKSUM_ERROR)
    sum_text = ""
    if checksum is not None:
        sum_text = f"{checksum:02X} " + ("✓" if kind is EventKind.FRAME else "✗")
    return RowText(
        time_s=f"{t_us / 1e6:.6f}",
        direction=_DIR_TEXT[direction] if has_data else "",
        frame_id=format_id(row),
        frame_name=frame_name(databases.get(row.network), key_of(row)),
        dlc=str(len(data)) if has_data else "-" if frame_id is not None else "",
        data=data.hex(" ").upper() if has_data else "-" if frame_id is not None else "",
        checksum=sum_text if has_data else "-" if frame_id is not None else "",
        decoded=decoded,
        note=note,
        is_error=is_error,
        has_signals=bool(signals),
    )


def _describe_can(row: Row, databases: DatabaseMap) -> RowText:
    time_s = f"{row.t_us / 1e6:.6f}"
    if row.kind is not CanEventKind.FRAME:
        assert isinstance(row.kind, CanEventKind)
        return RowText(
            time_s, "", "", "", "", "", "", "", _CAN_NOTE.get(row.kind, row.kind.name),
            row.kind in _CAN_ERRORS, False,
        )  # fmt: skip
    signals = decode_row(row, databases)
    notes = []
    if row.fd:
        notes.append("FD BRS" if row.brs else "FD")
    if row.payload_lost:
        notes.append("payload overwritten (first 8 bytes)")
    return RowText(
        time_s=time_s,
        direction=_DIR_TEXT[row.direction],
        frame_id=format_id(row),
        frame_name=frame_name(databases.get(row.network), key_of(row)),
        dlc=str(len(row.data)),
        data="Remote" if row.remote else row.data.hex(" ").upper(),
        checksum="",
        decoded=summarize(signals),
        note=", ".join(notes),
        is_error=False,
        has_signals=bool(signals),
    )


def _search_text(db: SignalDatabase | None, key: FrameKey) -> str:
    info = db.frame(key) if db is not None else None
    return "" if info is None else " ".join([info.name, *info.signals]).lower()


def _id_text(frame_id: int, extended: bool, bus: BusKind) -> str:
    """Every way the user may type the id: ``0x10``, ``0x010``, ``0x100x``, ``0x18daf110x``."""
    forms = {f"0x{frame_id:02x}", format_frame_id(frame_id, extended, bus).lower()}
    if extended:
        forms = {f"{form}x" if not form.endswith("x") else form for form in forms}
        forms.add(f"0x{frame_id:x}x")
    return " ".join(sorted(forms))


class _NameCache:
    """Frame and signal names for the text filter, per (network, key). Remembers which
    database object answered, so a reload (a new object) is seen at once."""

    def __init__(self, databases: DatabaseMap) -> None:
        self._databases = databases
        self._names: dict[tuple[int, FrameKey], tuple[SignalDatabase | None, str]] = {}

    def text(self, network: int, key: FrameKey) -> str:
        db = self._databases.get(network)
        cached = self._names.get((network, key))
        if cached is None or cached[0] is not db:
            cached = self._names[(network, key)] = (db, _search_text(db, key))
        return cached[1]


def row_matcher(
    text: str,
    errors_only: bool,
    databases: DatabaseMap,
    networks: frozenset[int] = frozenset(),
) -> Callable[[Row], bool]:
    """Filter for the text box: matches id (``0x10``, ``10``, ``1a0``, ``0x18daf110x``),
    frame name or signal name, looked up in the database of the row's own network
    (TR-15). ``networks``: show only these networks (TR-14); empty = every network.

    Every word must match (AND); case does not matter.
    """
    words = [w.lower() for w in text.split()]
    base = TraceFilter(errors_only=errors_only)
    names = _NameCache(databases)

    def matches(row: Row) -> bool:
        if networks and row.network not in networks:
            return False
        if not base.matches(row):
            return False
        if not words:
            return True
        key = key_of(row)
        if key is None or not format_id(row):
            haystack = ""
        else:
            haystack = f"{_id_text(key.frame_id, key.extended, row.bus)} " + names.text(
                row.network, key
            )
        return all(w in haystack for w in words)

    return matches


def id_matcher(
    text: str,
    errors_only: bool,
    databases: DatabaseMap,
    networks: frozenset[int] = frozenset(),
) -> Callable[[FixedRow], bool]:
    """Same filter as :func:`row_matcher`, for the rows of the Fixed mode."""
    words = [w.lower() for w in text.split()]
    names = _NameCache(databases)

    def matches(row: FixedRow) -> bool:
        if networks and row.network not in networks:
            return False
        if errors_only and row.errors == 0:
            return False
        if not words:
            return True
        haystack = f"{_id_text(row.frame_id, row.extended, row.bus)} " + names.text(
            row.network, row.key
        )
        return all(w in haystack for w in words)

    return matches


# --------------------------------------------------------------------- fixed mode


@dataclass(slots=True)
class FixedRow:
    frame_id: int
    network: int = 0
    extended: bool = False
    bus: BusKind = BusKind.LIN
    direction: Direction = Direction.RX
    count: int = 0
    errors: int = 0
    last_t_us: int = 0
    cycle_sum_us: int = 0
    cycle_min_us: int | None = None
    cycle_max_us: int | None = None
    data: bytes = b""  # last good frame
    changed: frozenset[int] = field(default_factory=frozenset)  # byte positions that differ
    last_error: str = ""
    error_count_by_text: dict[str, int] = field(default_factory=dict)

    @property
    def key(self) -> FrameKey:
        return FrameKey(self.frame_id, self.extended)

    @property
    def cycle_avg_us(self) -> float | None:
        return self.cycle_sum_us / (self.count - 1) if self.count > 1 else None


FixedKey = tuple[int, FrameKey]  # (network, frame key)


class FixedTable:
    """One row per network and frame id, kept up to date from the event stream (TR-16)."""

    def __init__(self) -> None:
        self.rows: dict[FixedKey, FixedRow] = {}

    def clear(self) -> None:
        self.rows.clear()

    def update(self, events: Iterable[BusEvent]) -> set[FixedKey]:
        """Apply events; return the keys whose row changed. CAN controller events
        (error frames, chip states) belong to no id and are left out."""
        touched: set[FixedKey] = set()
        for e in events:
            if isinstance(e, CanEvent):
                if e.kind is not CanEventKind.FRAME:
                    continue
                fkey = FrameKey(e.can_id, e.extended)
                bus = BusKind.CAN
            elif isinstance(e, LinEvent):
                if e.frame_id is None:
                    continue
                fkey = FrameKey(e.frame_id)
                bus = BusKind.LIN
            else:
                continue
            key = (e.network, fkey)
            row = self.rows.get(key)
            if row is None:
                row = self.rows[key] = FixedRow(fkey.frame_id, e.network, fkey.extended, bus)
            touched.add(key)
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
            if e.kind is EventKind.FRAME or (isinstance(e, CanEvent) and not e.remote):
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
            elif isinstance(e, CanEvent):
                row.direction = e.direction  # a remote frame: no data
        return touched

    def sorted_keys(self) -> list[FixedKey]:
        return sorted(self.rows, key=lambda k: (k[0], k[1].frame_id, k[1].extended))


def format_cycle(row: FixedRow) -> str:
    avg = row.cycle_avg_us
    if avg is None or row.cycle_min_us is None or row.cycle_max_us is None:
        return "-"
    return f"{avg / 1000:.1f} / {row.cycle_min_us / 1000:.1f} / {row.cycle_max_us / 1000:.1f}"


def decode_fixed(row: FixedRow, databases: DatabaseMap) -> list[DecodedSignal]:
    db = databases.get(row.network)
    if db is None or not row.data:
        return []
    return db.decode(row.key, row.data)
