"""TraceStore: bounded in-memory trace of bus events from every network (NFR-16).

A million event objects would take ~200 MB, so events are packed into one
preallocated ring buffer of fixed 32-byte rows (about 32 MB per million
events). The first 8 data bytes live in the row; a CAN FD payload longer than
that goes to a second ring of 64-byte slots (``fd_pool_bytes``). When that ring
wraps, old FD rows keep their first 8 bytes and report ``payload_lost``.

Rows are addressed two ways:

- by *position* ``0 .. len-1`` (0 is the oldest event still held), which is what
  the table model wants;
- by *sequence number*, which counts every event ever appended and never
  changes, which is what filtered views keep so they survive the ring wrapping.

``raw_flags`` of a LIN event is not stored (it is a debugging aid of the backend).
"""

from __future__ import annotations

import bisect
import struct
from array import array
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import NamedTuple

from bm_core.network import BusKind
from bm_core.types import (
    BusEvent,
    CanEvent,
    CanEventKind,
    ChecksumModel,
    Direction,
    EventKind,
    LinEvent,
)

# t_us, network, kind code, flags, frame id, length, checksum, data[8], fd slot, padding
_ROW = struct.Struct("<qBBHIBB8sIxx")
ROW_BYTES = _ROW.size  # 32
DEFAULT_CAPACITY = 1_000_000
FD_SLOT = 64
DEFAULT_FD_POOL_BYTES = 16 * 1024 * 1024
_SLOT_MASK = 0xFFFFFFFF  # the row keeps the FD slot number modulo 2**32

_CAN = 0x80  # kind code bit: the row is a CAN event
_F_EXTENDED = 1 << 0
_F_REMOTE = 1 << 1
_F_FD = 1 << 2
_F_BRS = 1 << 3
_F_ESI = 1 << 4
_F_TX = 1 << 5
_F_HAS_CHECKSUM = 1 << 6
_F_MODEL_SHIFT = 7  # 2 bits: 0 none, else ChecksumModel value
_F_HAS_ID = 1 << 9

_LIN_KINDS = {k.value: k for k in EventKind}
_CAN_KINDS = {k.value: k for k in CanEventKind}
_MODELS: dict[int, ChecksumModel | None] = {0: None, **{m.value: m for m in ChecksumModel}}


class Row(NamedTuple):
    """One stored event, decoded without building an event object."""

    t_us: int
    network: int
    bus: BusKind
    kind: EventKind | CanEventKind
    frame_id: int | None  # LIN frame id or CAN id; None for LIN events without an id
    extended: bool
    remote: bool
    fd: bool
    brs: bool
    esi: bool
    direction: Direction
    data: bytes
    checksum: int | None
    checksum_model: ChecksumModel | None
    payload_lost: bool  # FD payload overwritten in the FD ring; ``data`` holds 8 bytes


_ERROR_KINDS: frozenset[EventKind | CanEventKind] = frozenset(
    {
        EventKind.NO_RESPONSE,
        EventKind.CHECKSUM_ERROR,
        EventKind.SYNC_ERROR,
        EventKind.BIT_ERROR,
        EventKind.BUS_ERROR,
        CanEventKind.ERROR_FRAME,
        CanEventKind.ERROR_PASSIVE,
        CanEventKind.BUS_OFF,
        CanEventKind.BUS_ERROR,
    }
)


@dataclass(frozen=True, slots=True)
class TraceFilter:
    """Simple row filter (TR-05, TR-14). Empty/None fields do not filter."""

    frame_ids: frozenset[int] = frozenset()
    kinds: frozenset[EventKind | CanEventKind] = frozenset()
    direction: Direction | None = None
    errors_only: bool = False
    networks: frozenset[int] = frozenset()

    def matches(self, row: Row) -> bool:
        if self.networks and row.network not in self.networks:
            return False
        if self.frame_ids and row.frame_id not in self.frame_ids:
            return False
        if self.kinds and row.kind not in self.kinds:
            return False
        if self.direction is not None and row.direction is not self.direction:
            return False
        return not (self.errors_only and row.kind not in _ERROR_KINDS)


class TraceStore:
    def __init__(
        self, capacity: int = DEFAULT_CAPACITY, fd_pool_bytes: int = DEFAULT_FD_POOL_BYTES
    ) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if fd_pool_bytes < FD_SLOT:
            raise ValueError(f"fd_pool_bytes must be at least {FD_SLOT}")
        self._capacity = capacity
        self._buf = bytearray(capacity * ROW_BYTES)  # zero pages are not touched until used
        self._fd_slots = fd_pool_bytes // FD_SLOT
        self._fd_pool = bytearray(self._fd_slots * FD_SLOT)
        self._fd_written = 0  # FD payloads stored since creation
        self._total = 0  # events appended since creation
        self._first_seq = 0  # oldest sequence number still held
        self._dropped_by_ring = 0

    # ------------------------------------------------------------ size

    @property
    def capacity(self) -> int:
        return self._capacity

    def __len__(self) -> int:
        return self._total - self._first_seq

    @property
    def total_appended(self) -> int:
        return self._total

    @property
    def first_seq(self) -> int:
        return self._first_seq

    @property
    def dropped(self) -> int:
        """Events pushed out of the ring (not counting ``clear``)."""
        return self._dropped_by_ring

    # ------------------------------------------------------------ writing

    def append(self, event: BusEvent) -> None:
        self.extend((event,))

    def extend(self, events: Iterable[BusEvent]) -> None:
        pack_into = _ROW.pack_into
        buf = self._buf
        capacity = self._capacity
        total = self._total
        for e in events:
            data = e.data
            slot = 0
            if isinstance(e, LinEvent):
                fid = e.frame_id
                model = e.checksum_model
                flags = (
                    (_F_TX if e.direction is Direction.TX else 0)
                    | (_F_HAS_CHECKSUM if e.checksum is not None else 0)
                    | ((model.value if model is not None else 0) << _F_MODEL_SHIFT)
                    | (_F_HAS_ID if fid is not None else 0)
                )
                kind = e.kind.value
                fid_value = fid or 0
                checksum = e.checksum or 0
            else:
                flags = (
                    _F_HAS_ID
                    | (_F_EXTENDED if e.extended else 0)
                    | (_F_REMOTE if e.remote else 0)
                    | (_F_FD if e.fd else 0)
                    | (_F_BRS if e.brs else 0)
                    | (_F_ESI if e.esi else 0)
                    | (_F_TX if e.direction is Direction.TX else 0)
                )
                kind = _CAN | e.kind.value
                fid_value = e.can_id
                checksum = 0
                if len(data) > 8:
                    written = self._fd_written
                    at = (written % self._fd_slots) * FD_SLOT
                    self._fd_pool[at : at + len(data)] = data
                    slot = written & _SLOT_MASK
                    self._fd_written = written + 1
            pack_into(
                buf,
                (total % capacity) * ROW_BYTES,
                e.t_us,
                e.network,
                kind,
                flags,
                fid_value,
                len(data),
                checksum,
                data[:8],
                slot,
            )
            total += 1
        pushed_out = max(0, total - self._capacity - self._first_seq)
        self._total = total
        if pushed_out:
            self._first_seq += pushed_out
            self._dropped_by_ring += pushed_out

    def clear(self) -> None:
        """Forget all held events (the sequence numbers keep counting).

        The buffer is replaced by a fresh zeroed one, so the memory the old
        events occupied is given back (the new pages are not touched until used).
        """
        self._first_seq = self._total
        self._buf = bytearray(self._capacity * ROW_BYTES)
        self._fd_pool = bytearray(self._fd_slots * FD_SLOT)

    # ------------------------------------------------------------ reading

    def _seq_of(self, position: int) -> int:
        n = len(self)
        if position < 0:
            position += n
        if not 0 <= position < n:
            raise IndexError("trace position out of range")
        return self._first_seq + position

    def row_by_seq(self, seq: int) -> Row:
        if not self._first_seq <= seq < self._total:
            raise IndexError(f"event {seq} is no longer in the trace")
        t_us, network, kind, flags, fid, length, checksum, data, slot = _ROW.unpack_from(
            self._buf, (seq % self._capacity) * ROW_BYTES
        )
        lost = False
        if length > 8:
            written = self._fd_written
            age = ((written & _SLOT_MASK) - slot) & _SLOT_MASK  # payloads stored since
            if 0 < age <= self._fd_slots:
                at = ((written - age) % self._fd_slots) * FD_SLOT
                data = bytes(self._fd_pool[at : at + length])
            else:
                lost = True
        else:
            data = data[:length]
        is_can = bool(kind & _CAN)
        return Row(
            t_us,
            network,
            BusKind.CAN if is_can else BusKind.LIN,
            _CAN_KINDS[kind & 0x7F] if is_can else _LIN_KINDS[kind],
            fid if flags & _F_HAS_ID else None,
            bool(flags & _F_EXTENDED),
            bool(flags & _F_REMOTE),
            bool(flags & _F_FD),
            bool(flags & _F_BRS),
            bool(flags & _F_ESI),
            Direction.TX if flags & _F_TX else Direction.RX,
            data,
            checksum if flags & _F_HAS_CHECKSUM else None,
            _MODELS[(flags >> _F_MODEL_SHIFT) & 0x3],
            lost,
        )

    def row(self, position: int) -> Row:
        return self.row_by_seq(self._seq_of(position))

    def __getitem__(self, position: int) -> BusEvent:
        return event_of(self.row(position))

    def __iter__(self) -> Iterator[BusEvent]:
        for position in range(len(self)):
            yield self[position]

    def rows(self, start: int = 0, stop: int | None = None) -> Iterator[Row]:
        n = len(self)
        stop = n if stop is None else min(stop, n)
        for position in range(max(0, start), stop):
            yield self.row_by_seq(self._first_seq + position)

    # ------------------------------------------------------------ views

    def view(self, trace_filter: TraceFilter | Callable[[Row], bool]) -> TraceView:
        predicate = trace_filter.matches if isinstance(trace_filter, TraceFilter) else trace_filter
        return TraceView(self, predicate)


class TraceView:
    """Positions of the rows that match a filter, kept up to date incrementally.

    Call :meth:`refresh` after new events were appended; only the new rows are
    examined. When the ring drops old events they leave the view too.
    """

    def __init__(self, store: TraceStore, predicate: Callable[[Row], bool]) -> None:
        self._store = store
        self._predicate = predicate
        self._seqs: array[int] = array("q")
        self._start = 0  # index of the first live entry in _seqs
        self._next = store.first_seq
        self.refresh()

    def overwritten(self) -> int:
        """How many rows at the head of the view the store no longer holds (no change)."""
        start = bisect.bisect_left(self._seqs, self._store.first_seq, lo=self._start)
        return start - self._start

    def drop_overwritten(self) -> int:
        """Forget the rows the ring overwrote (or ``clear`` dropped); return how many.

        The remaining rows keep their sequence numbers; positions shift by the count.
        """
        store = self._store
        seqs = self._seqs
        self._next = max(self._next, store.first_seq)
        dropped = self.overwritten()
        self._start += dropped
        if self._start > 4096 and self._start * 2 > len(seqs):
            del seqs[: self._start]  # reclaim memory
            self._start = 0
        return dropped

    def position_of(self, seq: int) -> int | None:
        """Position of the row with this sequence number, None when it is not in the view."""
        seqs = self._seqs
        i = bisect.bisect_left(seqs, seq, lo=self._start)
        if i < len(seqs) and seqs[i] == seq:
            return i - self._start
        return None

    def refresh(self) -> int:
        """Drop overwritten rows, examine events appended since the last call;
        return how many matched."""
        store = self._store
        seqs = self._seqs
        self.drop_overwritten()
        added = 0
        predicate = self._predicate
        for seq in range(self._next, store.total_appended):
            if predicate(store.row_by_seq(seq)):
                seqs.append(seq)
                added += 1
        self._next = store.total_appended
        return added

    def __len__(self) -> int:
        return len(self._seqs) - self._start

    def __iter__(self) -> Iterator[BusEvent]:
        for position in range(len(self)):
            yield self[position]

    def seq(self, position: int) -> int:
        n = len(self)
        if position < 0:
            position += n
        if not 0 <= position < n:
            raise IndexError("view position out of range")
        return self._seqs[self._start + position]

    def row(self, position: int) -> Row:
        return self._store.row_by_seq(self.seq(position))

    def __getitem__(self, position: int) -> BusEvent:
        return event_of(self.row(position))


def event_of(row: Row) -> BusEvent:
    """Rebuild the event a row was stored from (a lost FD payload gives its first 8 bytes)."""
    if row.bus is BusKind.CAN:
        assert isinstance(row.kind, CanEventKind)
        return CanEvent(
            t_us=row.t_us,
            kind=row.kind,
            can_id=row.frame_id or 0,
            extended=row.extended,
            remote=row.remote,
            fd=row.fd,
            brs=row.brs,
            esi=row.esi,
            data=row.data,  # 8 bytes when the FD payload was lost (a valid FD length)
            direction=row.direction,
            network=row.network,
        )
    assert isinstance(row.kind, EventKind)
    return LinEvent(
        t_us=row.t_us,
        kind=row.kind,
        frame_id=row.frame_id,
        data=row.data,
        checksum=row.checksum,
        checksum_model=row.checksum_model,
        direction=row.direction,
        network=row.network,
    )
