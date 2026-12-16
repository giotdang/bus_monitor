"""Software schedule-table runner for the master role.

The Vector XL API has no hardware schedule table, so the PC decides when each
header goes out. Slot k of a table starts at ``t0 + sum(delays before k)``:
deadlines are absolute, so late wake-ups never accumulate into drift.

The scheduler only calls a ``send`` function (``LinBus.send_header`` by
default), so it runs unchanged on every backend, and can also drive a virtual
master (``SimulatedBus.inject_header``) when the app plays a slave.
"""

from __future__ import annotations

import collections
import statistics
import threading
from collections.abc import Callable
from dataclasses import dataclass

from bm_core.bus import LinBus
from bm_core.clock import Clock
from bm_core.ldf.model import ScheduleDef, Slot
from bm_core.types import check_frame_id

#: Slot length used for one-shot headers inserted between table slots (TX-01).
DEFAULT_ONESHOT_DELAY_MS = 10.0
#: Lateness samples kept for jitter statistics.
JITTER_WINDOW = 10_000


def periodic_table(frame_id: int, period_ms: float) -> ScheduleDef:
    """A one-slot table that sends ``frame_id`` every ``period_ms`` (TX-01)."""
    check_frame_id(frame_id)
    if period_ms <= 0:
        raise ValueError("period must be positive")
    name = f"Periodic 0x{frame_id:02X} / {period_ms:g} ms"
    return ScheduleDef(name=name, slots=(Slot(frame_id, period_ms, f"0x{frame_id:02X}"),))


@dataclass(frozen=True, slots=True)
class SlotInfo:
    table: str
    index: int  # index in the table, -1 for a one-shot header
    frame_id: int
    label: str
    scheduled_s: float
    actual_s: float

    @property
    def lateness_us(self) -> float:
        return (self.actual_s - self.scheduled_s) * 1_000_000


@dataclass(frozen=True, slots=True)
class JitterSummary:
    count: int
    min_us: float
    max_us: float
    mean_us: float
    p99_us: float
    resyncs: int
    p50_us: float = 0.0


class JitterStats:
    """Lateness of header calls relative to their deadline (NFR-04 measurement)."""

    def __init__(self, window: int = JITTER_WINDOW) -> None:
        self._samples: collections.deque[float] = collections.deque(maxlen=window)
        self._count = 0
        self.resyncs = 0
        self._lock = threading.Lock()

    def add(self, lateness_us: float) -> None:
        with self._lock:
            self._samples.append(lateness_us)
            self._count += 1

    def summary(self) -> JitterSummary | None:
        with self._lock:
            if not self._samples:
                return None
            samples = sorted(self._samples)
            count, resyncs = self._count, self.resyncs
        p99 = samples[min(len(samples) - 1, int(len(samples) * 0.99))]
        return JitterSummary(
            count=count,
            min_us=samples[0],
            max_us=samples[-1],
            mean_us=statistics.fmean(samples),
            p99_us=p99,
            resyncs=resyncs,
            p50_us=samples[len(samples) // 2],
        )


class Scheduler:
    def __init__(
        self,
        bus: LinBus | None,
        clock: Clock,
        on_slot: Callable[[SlotInfo], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        *,
        send: Callable[[int], None] | None = None,
        thread_setup: Callable[[], None] | None = None,
        oneshot_delay_ms: float = DEFAULT_ONESHOT_DELAY_MS,
    ) -> None:
        """``send`` overrides ``bus.send_header``; ``thread_setup`` runs first on the
        scheduler thread (e.g. raise its priority on Windows)."""
        if send is None:
            if bus is None:
                raise ValueError("need a bus or a send function")
            send = bus.send_header
        self._send = send
        self._clock = clock
        self._on_slot = on_slot
        self._on_error = on_error
        self._thread_setup = thread_setup
        self._oneshot_delay_s = oneshot_delay_ms / 1000
        self.stats = JitterStats()

        self._lock = threading.Lock()
        self._table: ScheduleDef | None = None
        self._pending: ScheduleDef | None = None
        self._oneshots: collections.deque[int] = collections.deque()
        self._index = 0
        self._deadline = 0.0
        self._current: SlotInfo | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ public API

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def table(self) -> ScheduleDef | None:
        with self._lock:
            return self._table

    @property
    def current(self) -> SlotInfo | None:
        """The slot most recently sent (SCH-03)."""
        with self._lock:
            return self._current

    def run(self, table: ScheduleDef) -> None:
        """Start running ``table``; if already running, switch to it (SCH-02)."""
        _check_table(table)
        if self.running:
            self.switch(table)
            return
        self._reset(table)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="lin-scheduler", daemon=True)
        self._thread.start()

    def switch(self, table: ScheduleDef) -> None:
        """Change table at the end of the current slot."""
        _check_table(table)
        with self._lock:
            if self._table is None:
                self._table = table
            else:
                self._pending = table

    def stop(self, timeout_s: float = 2.0) -> None:
        """Stop after the current slot. Returns once the thread has ended."""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout_s)
        self._thread = None

    def add_oneshot(self, frame_id: int) -> None:
        """Send ``frame_id`` once, before the next table slot (TX-01).

        When no table is running the header is sent immediately.
        """
        check_frame_id(frame_id)
        if not self.running:
            self._send(frame_id)
            return
        with self._lock:
            self._oneshots.append(frame_id)

    # ------------------------------------------------------------ stepping

    def start_sync(self, table: ScheduleDef) -> None:
        """Prepare to run ``table`` with :meth:`step` on the caller's thread (tests, tools)."""
        _check_table(table)
        self._reset(table)

    def step(self) -> SlotInfo:
        """Wait for the next deadline, send one header and return what was sent."""
        with self._lock:
            if self._pending is not None:
                # Switch requested: the slot just sent has ended, start the new table.
                self._table, self._pending, self._index = self._pending, None, 0
            table = self._table
            if table is None:
                raise RuntimeError("no schedule table")
            if self._oneshots:
                frame_id = self._oneshots.popleft()
                slot = Slot(frame_id, self._oneshot_delay_s * 1000, "one-shot")
                index = -1
            else:
                index = self._index
                slot = table.slots[index]
            deadline = self._deadline

        delay_s = slot.delay_ms / 1000
        grid = deadline
        if self._clock.now() > deadline + delay_s:
            # Missed more than a whole slot (PC stalled): restart the grid from now
            # instead of firing a burst of overdue headers.
            grid = self._clock.now()
            self.stats.resyncs += 1
        self._clock.sleep_until(grid)
        actual = self._clock.now()
        self._send(slot.frame_id)
        info = SlotInfo(table.name, index, slot.frame_id, slot.label, deadline, actual)
        self.stats.add(info.lateness_us)

        with self._lock:
            self._current = info
            self._deadline = grid + delay_s
            if index >= 0:
                self._index = (index + 1) % len(table.slots)
        if self._on_slot is not None:
            self._on_slot(info)
        return info

    # ------------------------------------------------------------ internals

    def _reset(self, table: ScheduleDef) -> None:
        with self._lock:
            self._table = table
            self._pending = None
            self._index = 0
            self._current = None
            self._deadline = self._clock.now()

    def _loop(self) -> None:
        if self._thread_setup is not None:
            self._thread_setup()
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as exc:  # bus stopped, driver error, ...
                self._stop.set()
                if self._on_error is not None:
                    self._on_error(exc)


def _check_table(table: ScheduleDef) -> None:
    if not table.slots:
        raise ValueError(f"schedule table {table.name!r} has no slots")
    if any(slot.delay_ms <= 0 for slot in table.slots):
        raise ValueError(f"schedule table {table.name!r} has a slot without delay")
