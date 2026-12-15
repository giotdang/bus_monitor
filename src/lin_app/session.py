"""Session: one measurement, tying bus, scheduler, responder, dispatcher and trace together.

Qt-free on purpose: the GUI calls ``start`` / ``stop`` from its thread and
``drain`` from a timer, and everything here can be driven the same way from a
test or a script.

Start order: open bus, push the response table, activate the channel, start
reading. Stop order: scheduler, channel (deactivate), then the dispatcher
collects what is left, the log is closed and the bus is closed. Closing on
every stop releases the hardware completely (port and driver), so the channel
is free for this or another tool until the next start; the response table
lives in the responder and is pushed again on start.
"""

from __future__ import annotations

import threading
from enum import Enum

from lin_app.dispatcher import EventDispatcher, LogSink
from lin_core.bus import BusState, LinBus
from lin_core.clock import Clock, MonotonicClock
from lin_core.ldf.model import LdfModel
from lin_core.responder import SlaveResponder
from lin_core.scheduler import Scheduler
from lin_core.stats import Stats
from lin_core.trace_store import DEFAULT_CAPACITY, TraceStore
from lin_core.types import BusConfig, EventKind, LinEvent


class SessionState(Enum):
    IDLE = 1
    RUNNING = 2
    ERROR = 3  # the bus or scheduler failed; call stop() to clean up


class Session:
    def __init__(
        self,
        bus: LinBus,
        config: BusConfig,
        ldf: LdfModel | None = None,
        *,
        scheduler_clock: Clock | None = None,
        trace_capacity: int = DEFAULT_CAPACITY,
    ) -> None:
        self.bus = bus
        self.config = config
        self.ldf = ldf
        self.responder = SlaveResponder(bus, ldf, config)
        self.trace = TraceStore(trace_capacity)
        self.stats = Stats(config.baudrate)
        self.last_error: Exception | None = None
        self._lock = threading.RLock()
        self._state = SessionState.IDLE
        self.dispatcher = EventDispatcher(bus, on_error=self._on_failure)
        self.scheduler = Scheduler(
            bus,
            scheduler_clock or MonotonicClock(),
            on_error=self._on_failure,
        )

    # ------------------------------------------------------------ state

    @property
    def state(self) -> SessionState:
        return self._state

    def _on_failure(self, exc: Exception) -> None:
        # No lock here: this runs on the scheduler or dispatcher thread while
        # stop() may hold the lock and wait for that very thread to finish.
        self.last_error = exc
        self._state = SessionState.ERROR
        # Make the failure visible in the trace. After a dispatcher failure the
        # dispatcher has already queued its own BUS_ERROR event.
        if exc is not self.dispatcher.error:
            self.dispatcher.post(LinEvent(t_us=self._now_us(), kind=EventKind.BUS_ERROR))

    def _now_us(self) -> int:
        try:
            return self.bus.now_us()
        except Exception:
            return 0

    # ------------------------------------------------------------ control

    def set_log(self, log: LogSink | None) -> None:
        self.dispatcher.set_log(log)

    def start(self, *, clear: bool = True) -> None:
        """Open and activate the channel and begin capturing.

        ``clear`` empties trace and statistics first (timestamps restart at 0).
        """
        with self._lock:
            if self._state is SessionState.RUNNING:
                return
            if clear:
                self.trace.clear()
                self.stats.reset()
            self.last_error = None
            try:
                if self.bus.state is BusState.CLOSED:
                    self.bus.open(self.config)
                self.responder.apply_all()
                self.bus.start()
                self.dispatcher.start()
            except Exception as exc:
                self._cleanup()
                self.last_error = exc
                self._state = SessionState.ERROR
                raise
            self._state = SessionState.RUNNING

    def stop(self) -> None:
        """Stop everything and release the channel. Safe to call in any state.

        Every step runs even if an earlier one fails; the first error is raised
        after the bus has been closed.
        """
        with self._lock:
            self._cleanup()
            if self._state is not SessionState.ERROR:
                self._state = SessionState.IDLE

    def close(self) -> None:
        """Stop and release the channel for good (Disconnect)."""
        with self._lock:
            try:
                self.stop()
            finally:
                self._state = SessionState.IDLE

    def _cleanup(self) -> None:
        try:
            self.scheduler.stop()
        finally:
            try:
                self.bus.stop()
            finally:
                try:
                    self.dispatcher.stop()  # reads what the bus still holds
                    self.dispatcher.set_log(None)
                finally:
                    self.bus.close()

    # ------------------------------------------------------------ GUI side

    def drain(self, max_events: int = 20_000) -> list[LinEvent]:
        """Collect new events; also feeds ``trace`` and ``stats``. Call from one thread."""
        events = self.dispatcher.drain(max_events)
        if events:
            self.trace.extend(events)
            self.stats.update(events)
        return events

    def __enter__(self) -> Session:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
