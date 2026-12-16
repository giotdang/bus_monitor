"""EventDispatcher: the single reader of ``Bus.read_events`` for one network.

One background thread pulls events from the bus, writes every one of them to
the log sink (so the log never depends on display filters, LOG-01) and queues
them for the GUI, which collects them in batches with :meth:`drain`. Every event
is tagged with the id of the network the bus belongs to.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from bm_core.bus import Bus
from bm_core.network import BusKind
from bm_core.types import BusEvent, CanEvent, CanEventKind, EventKind, LinEvent, with_network

POLL_S = 0.05


class LogSink(Protocol):
    """Where the dispatcher writes events (ASC / CSV writers implement this)."""

    def write(self, events: Sequence[BusEvent]) -> None: ...

    def close(self) -> None: ...


class EventDispatcher:
    def __init__(
        self,
        bus: Bus[Any, Any],
        log: LogSink | None = None,
        on_error: Callable[[Exception], None] | None = None,
        poll_s: float = POLL_S,
        *,
        network: int = 0,
    ) -> None:
        self._bus = bus
        self.network = network
        self._log = log
        self._on_error = on_error
        self._poll_s = poll_s
        self._log_lock = threading.Lock()
        self._queue: queue.Queue[list[BusEvent]] = queue.Queue()
        self._carry: list[BusEvent] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: Exception | None = None  # fatal: the bus failed, reading stopped
        self.log_error: Exception | None = None  # the log failed; capturing went on

    # ------------------------------------------------------------ control

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.error = None
        self._thread = threading.Thread(target=self._loop, name="lin-dispatcher", daemon=True)
        self._thread.start()

    def stop(self, timeout_s: float = 2.0) -> None:
        """Stop reading, then collect whatever the bus still holds so nothing is lost."""
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout_s)
        self._thread = None
        if self.error is None:
            try:
                while events := self._bus.read_events(0):
                    self._deliver(events)
            except Exception as exc:
                self._fail(exc)

    def set_log(self, log: LogSink | None) -> None:
        """Swap the log sink; the previous one is closed. Safe while running."""
        with self._log_lock:
            previous, self._log = self._log, log
            self.log_error = None
        if previous is not None and previous is not log:
            previous.close()

    # ------------------------------------------------------------ output

    def drain(self, max_events: int = 20_000) -> list[BusEvent]:
        """Events collected since the last call, at most ``max_events`` (GUI side)."""
        out = self._carry
        self._carry = []
        while len(out) < max_events:
            try:
                out.extend(self._queue.get_nowait())
            except queue.Empty:
                break
        if len(out) > max_events:
            self._carry = out[max_events:]
            del out[max_events:]
        return out

    @property
    def pending(self) -> int:
        """Batches (plus carried events) waiting for ``drain``; for diagnostics."""
        return self._queue.qsize() + (1 if self._carry else 0)

    def post(self, event: BusEvent) -> None:
        """Insert an application-made event (e.g. BUS_ERROR) into the stream."""
        self._deliver([event])

    # ------------------------------------------------------------ internals

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                events = self._bus.read_events(self._poll_s)
            except Exception as exc:
                self._fail(exc)
                return
            if events:
                self._deliver(events)

    def _deliver(self, events: list[BusEvent]) -> None:
        network = self.network
        if network:
            events = [with_network(e, network) for e in events]
        with self._log_lock:
            log = self._log
            if log is not None:
                try:
                    log.write(events)
                except Exception as exc:  # disk full, file removed, ...
                    self.log_error = exc
                    self._log = None
        self._queue.put(events)

    def _fail(self, exc: Exception) -> None:
        self.error = exc
        try:
            t_us = self._bus.now_us()
        except Exception:
            t_us = 0
        self._queue.put([self.error_event(t_us)])
        if self._on_error is not None:
            self._on_error(exc)

    def error_event(self, t_us: int) -> BusEvent:
        """The event that marks a failure of this network in the trace."""
        if getattr(self._bus, "kind", BusKind.LIN) is BusKind.CAN:
            return CanEvent(t_us=t_us, kind=CanEventKind.BUS_ERROR, network=self.network)
        return LinEvent(t_us=t_us, kind=EventKind.BUS_ERROR, network=self.network)
