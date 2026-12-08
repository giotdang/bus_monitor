"""TraceStore: bounded in-memory trace of bus events (NFR-05).

A million ``LinEvent`` objects would take ~200 MB, so events are packed into
one preallocated ring buffer of fixed 22-byte rows (about 22 MB per million
events). Rows are addressed two ways:

- by *position* ``0 .. len-1`` (0 is the oldest event still held), which is what
  the table model wants;
- by *sequence number*, which counts every event ever appended and never
  changes, which is what filtered views keep so they survive the ring wrapping.

``raw_flags`` of an event is not stored (it is a debugging aid of the backend).
"""

from __future__ import annotations

import bisect
import struct
from array import array
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from lin_core.types import ChecksumModel, Direction, EventKind, LinEvent

# t_us, kind, frame_id (0xFF = none), direction, dlc, checksum, checksum flags, data[8]
_ROW = struct.Struct("<qBBBBBB8s")
ROW_BYTES = _ROW.size  # 22
DEFAULT_CAPACITY = 1_000_000

_NO_ID = 0xFF
_HAS_CHECKSUM = 0x80
_KINDS = {k.value: k for k in EventKind}
_DIRECTIONS = {d.value: d for d in Direction}
_MODELS: dict[int, ChecksumModel | None] = {0: None, **{m.value: m for m in ChecksumModel}}

#: Decoded row without building a LinEvent:
#: (t_us, kind, frame_id or None, direction, data, checksum or None, checksum_model or None)
Row = tuple[int, EventKind, int | None, Direction, bytes, int | None, ChecksumModel | None]


@dataclass(frozen=True, slots=True)
class TraceFilter:
    """Simple row filter for TR-05. Empty/None fields do not filter."""

    frame_ids: frozenset[int] = frozenset()
    kinds: frozenset[EventKind] = frozenset()
    direction: Direction | None = None
    errors_only: bool = False

    def matches(self, row: Row) -> bool:
        _, kind, frame_id, direction, *_ = row
        if self.frame_ids and frame_id not in self.frame_ids:
            return False
        if self.kinds and kind not in self.kinds:
            return False
        if self.direction is not None and direction is not self.direction:
            return False
        return not (self.errors_only and kind not in _ERROR_KINDS)


_ERROR_KINDS = frozenset(
    {
        EventKind.NO_RESPONSE,
        EventKind.CHECKSUM_ERROR,
        EventKind.SYNC_ERROR,
        EventKind.BIT_ERROR,
        EventKind.BUS_ERROR,
    }
)


class TraceStore:
    def __init__(self, capacity: int = DEFAULT_CAPACITY) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self._capacity = capacity
        self._buf = bytearray(capacity * ROW_BYTES)  # zero pages are not touched until used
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

    def append(self, event: LinEvent) -> None:
        self.extend((event,))

    def extend(self, events: Iterable[LinEvent]) -> None:
        pack_into = _ROW.pack_into
        buf = self._buf
        capacity = self._capacity
        total = self._total
        for e in events:
            fid = e.frame_id
            model = e.checksum_model
            has_sum = e.checksum is not None
            flags = (model.value if model is not None else 0) | (_HAS_CHECKSUM if has_sum else 0)
            pack_into(
                buf,
                (total % capacity) * ROW_BYTES,
                e.t_us,
                e.kind.value,
                _NO_ID if fid is None else fid,
                e.direction.value,
                len(e.data),
                e.checksum or 0,
                flags,
                e.data,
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
        t_us, kind, fid, direction, dlc, checksum, flags, data = _ROW.unpack_from(
            self._buf, (seq % self._capacity) * ROW_BYTES
        )
        return (
            t_us,
            _KINDS[kind],
            None if fid == _NO_ID else fid,
            _DIRECTIONS[direction],
            data[:dlc],
            checksum if flags & _HAS_CHECKSUM else None,
            _MODELS[flags & 0x7F],
        )

    def row(self, position: int) -> Row:
        return self.row_by_seq(self._seq_of(position))

    def __getitem__(self, position: int) -> LinEvent:
        t_us, kind, fid, direction, data, checksum, model = self.row(position)
        return LinEvent(
            t_us=t_us,
            kind=kind,
            frame_id=fid,
            data=data,
            checksum=checksum,
            checksum_model=model,
            direction=direction,
        )

    def __iter__(self) -> Iterator[LinEvent]:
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

    def refresh(self) -> int:
        """Examine events appended since the last call; return how many matched."""
        store = self._store
        seqs = self._seqs
        # Rows that left the store.
        self._next = max(self._next, store.first_seq)
        self._start = bisect.bisect_left(seqs, store.first_seq, lo=self._start)
        if self._start > 4096 and self._start * 2 > len(seqs):
            del seqs[: self._start]  # reclaim memory
            self._start = 0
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

    def __iter__(self) -> Iterator[LinEvent]:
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

    def __getitem__(self, position: int) -> LinEvent:
        return self._store[self.seq(position) - self._store.first_seq]
