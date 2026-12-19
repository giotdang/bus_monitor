"""Periodic CAN frames on absolute deadlines (CTX-04, CTX-06).

Each row is sent at ``t_enable + n * period``, so the period never drifts.
Changing a row's frame takes effect at its next deadline without moving the
grid. A row whose send fails is switched off and reported; the others go on.
Runs on its own thread (:meth:`start`) or step by step (:meth:`step`, for tests).
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from bm_core.can.bus import CanTx
from bm_core.clock import Clock
from bm_core.scheduler import JitterStats

MIN_PERIOD_MS = 1
MAX_PERIOD_MS = 10_000
_COARSE_WAIT_S = 0.002  # wake this long before a deadline, then sleep precisely


@dataclass(slots=True)
class _Row:
    tx: CanTx
    period_s: float
    enabled: bool
    deadline: float = 0.0
    stats: JitterStats = field(default_factory=JitterStats)
    error: Exception | None = None  # why the row was switched off, for the dock


class CyclicSender:
    def __init__(
        self,
        send: Callable[[CanTx], None],
        clock: Clock,
        on_error: Callable[[int, Exception], None] | None = None,
    ) -> None:
        self._send = send
        self._clock = clock
        self._on_error = on_error
        self._rows: dict[int, _Row] = {}
        self._handles = itertools.count(1)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ rows

    def add(self, tx: CanTx, period_ms: float, *, enabled: bool = True) -> int:
        if not MIN_PERIOD_MS <= period_ms <= MAX_PERIOD_MS:
            raise ValueError(f"period must be {MIN_PERIOD_MS}..{MAX_PERIOD_MS} ms, got {period_ms}")
        with self._lock:
            handle = next(self._handles)
            self._rows[handle] = _Row(tx, period_ms / 1000, enabled, self._clock.now())
        self._wake.set()
        return handle

    def update(self, handle: int, tx: CanTx) -> None:
        """New frame content for the next send; the deadline grid stays."""
        with self._lock:
            self._rows[handle].tx = tx

    def set_enabled(self, handle: int, on: bool) -> None:
        with self._lock:
            row = self._rows[handle]
            if on and not row.enabled:
                row.deadline = self._clock.now()  # a new grid starts now
                row.error = None
            row.enabled = on
        self._wake.set()

    def enabled(self, handle: int) -> bool:
        with self._lock:
            return self._rows[handle].enabled

    def error(self, handle: int) -> Exception | None:
        """Why the row was switched off by a failed send, or None."""
        with self._lock:
            row = self._rows.get(handle)
            return None if row is None else row.error

    def remove(self, handle: int) -> None:
        with self._lock:
            self._rows.pop(handle, None)
        self._wake.set()

    def stats(self, handle: int) -> JitterStats:
        with self._lock:
            return self._rows[handle].stats

    def handles(self) -> list[int]:
        with self._lock:
            return list(self._rows)

    # ------------------------------------------------------------ stepping

    def next_deadline(self) -> float | None:
        with self._lock:
            due = [r.deadline for r in self._rows.values() if r.enabled]
        return min(due) if due else None

    def step(self) -> tuple[int, CanTx] | None:
        """Wait for the earliest deadline and send that row; None when nothing is enabled."""
        with self._lock:
            enabled = [(r.deadline, h) for h, r in self._rows.items() if r.enabled]
            if not enabled:
                return None
            deadline, handle = min(enabled)
            row = self._rows[handle]
        grid = deadline
        if self._clock.now() > deadline + row.period_s:
            grid = self._clock.now()  # stalled for more than a period: no burst of late frames
            row.stats.resyncs += 1
        self._clock.sleep_until(grid)
        with self._lock:
            if self._rows.get(handle) is not row or not row.enabled:
                return None  # removed or switched off while waiting
            tx = row.tx
            row.deadline = grid + row.period_s
        actual = self._clock.now()
        try:
            self._send(tx)
        except Exception as exc:
            with self._lock:
                row.enabled = False
                row.error = exc
            if self._on_error is not None:
                self._on_error(handle, exc)
            return None
        row.stats.add((actual - deadline) * 1e6)
        return handle, tx

    # ------------------------------------------------------------ thread

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="can-cyclic", daemon=True)
        self._thread.start()

    def stop(self, timeout_s: float = 2.0) -> None:
        """Stop the thread; rows keep their enabled flag."""
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout_s)

    def stop_all(self) -> None:
        """Measurement Stop: stop the thread and switch every row off (MEA-03)."""
        self.stop()
        with self._lock:
            for row in self._rows.values():
                row.enabled = False  # not a failure: the table keeps its own ticks

    def _loop(self) -> None:
        while not self._stop.is_set():
            due = self.next_deadline()
            if due is None:
                self._wake.wait()
                self._wake.clear()
                continue
            wait = due - self._clock.now()
            if wait > _COARSE_WAIT_S:
                self._wake.wait(wait - _COARSE_WAIT_S / 2)
                self._wake.clear()
                continue
            self.step()
