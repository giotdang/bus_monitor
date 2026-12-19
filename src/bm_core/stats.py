"""Live statistics over bus events (TR-03 fixed view, TR-07 status bar).

All times come from the events' hardware timestamps, never from the PC clock,
so statistics are identical when a log is replayed faster than real time.

Bus load of a CAN frame is estimated (CAN-07): classic ``(47 + 8n) * 1.2`` bits
for an 11-bit id and ``(67 + 8n) * 1.2`` for a 29-bit id (1.2 = stuff bits);
CAN FD counts arbitration and frame end at the bitrate and the data phase
(ESI, DLC, data, stuff count, CRC-17/21) at the data bitrate when BRS is set;
an error frame is 20 bits.
"""

from __future__ import annotations

import collections
from collections.abc import Iterable
from dataclasses import dataclass

from bm_core.protocol import HEADER_BITS
from bm_core.types import BusEvent, CanEvent, CanEventKind, EventKind, LinEvent

#: Window for frames/s and bus load.
WINDOW_US = 1_000_000
#: Shortest span used as denominator, so the first events do not show absurd rates.
MIN_SPAN_US = 100_000

ERROR_KINDS: frozenset[EventKind | CanEventKind] = frozenset(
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
STUFF_FACTOR = 1.2
ERROR_FRAME_BITS = 20
_CLASSIC_OVERHEAD = {False: 47, True: 67}  # bits besides the data, 11-bit / 29-bit id
_FD_NOMINAL = {False: 30, True: 50}  # arbitration + control before BRS, then frame end
_FD_DATA_OVERHEAD = 9  # ESI, DLC, stuff count

_WITH_RESPONSE = (EventKind.FRAME, EventKind.CHECKSUM_ERROR)


@dataclass(slots=True)
class IdStats:
    """One row of the fixed-by-ID view (TR-03)."""

    frame_id: int
    count: int = 0
    errors: int = 0
    first_t_us: int = 0
    last_t_us: int = 0
    last_period_us: int | None = None
    last_event: LinEvent | None = None  # last event that carried a response
    last_any: LinEvent | None = None

    @property
    def mean_period_us(self) -> float | None:
        """Average distance between occurrences; None until seen twice."""
        if self.count < 2:
            return None
        return (self.last_t_us - self.first_t_us) / (self.count - 1)


@dataclass(frozen=True, slots=True)
class StatsSnapshot:
    total_events: int
    frames: int  # good frames
    errors: int
    errors_by_kind: dict[EventKind | CanEventKind, int]
    frames_per_s: float  # good frames in the last second of bus time
    bus_load: float  # 0.0 .. 1.0, estimated from frame lengths over the last second


class Stats:
    def __init__(self, baudrate: int = 19200, *, data_bitrate: int | None = None) -> None:
        """``baudrate``: LIN baud rate, or the CAN (nominal) bitrate for :meth:`for_can`."""
        if baudrate <= 0 or (data_bitrate is not None and data_bitrate <= 0):
            raise ValueError("baudrate must be positive")
        self._baudrate = baudrate
        self._data_bitrate = data_bitrate
        self._bit_us = 1_000_000 / baudrate
        self._data_bit_us = 1_000_000 / (data_bitrate or baudrate)
        self.by_id: dict[int, IdStats] = {}  # LIN frames only
        self._kinds: collections.Counter[EventKind | CanEventKind] = collections.Counter()
        self._frames = 0
        self._total = 0
        self._first_us: int | None = None
        self._latest_us = 0
        # (t_us, busy_us, is_good_frame) of the events inside the window
        self._window: collections.deque[tuple[int, float, bool]] = collections.deque()
        self._window_busy = 0.0
        self._window_frames = 0

    @classmethod
    def for_can(cls, bitrate: int, data_bitrate: int | None = None) -> Stats:
        """Statistics of a CAN network (``data_bitrate``: CAN FD data phase)."""
        return cls(bitrate, data_bitrate=data_bitrate)

    def reset(self) -> None:
        self.__init__(self._baudrate, data_bitrate=self._data_bitrate)  # type: ignore[misc]

    def update(self, events: Iterable[BusEvent]) -> None:
        for event in events:
            self._add(event)

    def _busy_us(self, event: BusEvent) -> float:
        """Estimated time the event kept the bus busy."""
        if isinstance(event, CanEvent):
            return self._can_busy_us(event)
        if event.kind in _WITH_RESPONSE:
            return (HEADER_BITS + 10 * (len(event.data) + 1)) * self._bit_us
        if event.kind in (EventKind.NO_RESPONSE, EventKind.SYNC_ERROR):
            return HEADER_BITS * self._bit_us
        return 0.0

    def _can_busy_us(self, event: CanEvent) -> float:
        if event.kind is CanEventKind.ERROR_FRAME:
            return ERROR_FRAME_BITS * self._bit_us
        if event.kind is not CanEventKind.FRAME:
            return 0.0  # controller state changes take no bus time
        n = 0 if event.remote else len(event.data)
        if not event.fd:
            return (_CLASSIC_OVERHEAD[event.extended] + 8 * n) * STUFF_FACTOR * self._bit_us
        crc = 17 if n <= 16 else 21
        data_bits = _FD_DATA_OVERHEAD + 8 * n + crc
        data_bit_us = self._data_bit_us if event.brs else self._bit_us
        nominal = _FD_NOMINAL[event.extended] * self._bit_us
        return (nominal + data_bits * data_bit_us) * STUFF_FACTOR

    def _add(self, event: BusEvent) -> None:
        t = event.t_us
        self._total += 1
        self._kinds[event.kind] += 1
        if self._first_us is None:
            self._first_us = t
        self._latest_us = max(self._latest_us, t)

        good = event.kind is EventKind.FRAME or event.kind is CanEventKind.FRAME
        self._frames += good
        busy = self._busy_us(event)
        self._window.append((t, busy, good))
        self._window_busy += busy
        self._window_frames += good
        limit = self._latest_us - WINDOW_US
        window = self._window
        while window and window[0][0] <= limit:
            _, old_busy, old_good = window.popleft()
            self._window_busy -= old_busy
            self._window_frames -= old_good

        if not isinstance(event, LinEvent) or event.frame_id is None:
            return
        row = self.by_id.get(event.frame_id)
        if row is None:
            row = self.by_id[event.frame_id] = IdStats(event.frame_id, first_t_us=t)
        row.count += 1
        if event.kind in ERROR_KINDS:
            row.errors += 1
        if row.count > 1:
            row.last_period_us = t - row.last_t_us
        row.last_t_us = t
        row.last_any = event
        if event.kind in _WITH_RESPONSE:
            row.last_event = event

    # ------------------------------------------------------------ results

    def snapshot(self) -> StatsSnapshot:
        span_us = WINDOW_US
        if self._first_us is not None:
            span_us = min(WINDOW_US, max(MIN_SPAN_US, self._latest_us - self._first_us))
        errors_by_kind = {k: n for k, n in self._kinds.items() if k in ERROR_KINDS}
        return StatsSnapshot(
            total_events=self._total,
            frames=self._frames,
            errors=sum(errors_by_kind.values()),
            errors_by_kind=errors_by_kind,
            frames_per_s=self._window_frames * 1_000_000 / span_us,
            bus_load=min(1.0, max(0.0, self._window_busy) / span_us),
        )
