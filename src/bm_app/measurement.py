"""Measurement: several networks run together with one merged trace (Qt-free).

``NetworkRuntime`` runs one network: its bus, dispatcher and statistics, and
for LIN the scheduler and responder (what ``Session`` did for the single LIN
bus of earlier versions). ``Measurement`` owns the runtimes of every enabled
network and the trace they share.

Rules (see the multi-network design):

- Connect opens every enabled network; one that fails is reported and left
  out, the others stay connected (MEA-01).
- Start activates every connected network; Stop only deactivates (the app
  keeps the channels); Disconnect releases every channel even when a step
  fails (MEA-02..04).
- A failure while running stops only that network and leaves an error event
  in the trace; the measurement keeps running (MEA-05).
- Each bus counts time from its own start. Start records, per network, how far
  after the measurement's start the bus started (``offset_us``) and adds it to
  every event, so the trace has one time base (A4: a few hundred µs of error
  between devices is accepted).
"""

from __future__ import annotations

import contextlib
import dataclasses
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePath
from typing import Any

from bm_app.dispatcher import EventDispatcher
from bm_app.registry import NetworkSetupError, create_bus_for_network
from bm_core.bus import Bus, BusState, LinBus
from bm_core.clock import Clock, MonotonicClock
from bm_core.config import MeasurementConfig
from bm_core.ldf.loader import load_ldf
from bm_core.ldf.model import LdfModel
from bm_core.network import BusKind, LinParams, NetworkDef, validate_networks
from bm_core.responder import SlaveResponder
from bm_core.scheduler import Scheduler
from bm_core.stats import Stats
from bm_core.trace_store import DEFAULT_CAPACITY, TraceStore
from bm_core.types import BusEvent, LinConfig, LinEvent

BusFactory = Callable[[NetworkDef, LdfModel | None], Bus[Any, Any]]


class NetworkState(Enum):
    DISCONNECTED = 1
    CONNECTED = 2  # channel claimed, not active
    RUNNING = 3
    ERROR = 4  # the bus or scheduler failed; Stop/Disconnect clean up, Start retries


class NetworkRuntime:
    def __init__(
        self,
        definition: NetworkDef,
        bus: Bus[Any, Any],
        ldf: LdfModel | None = None,
        *,
        scheduler_clock: Clock | None = None,
    ) -> None:
        self.definition = definition
        self.bus = bus
        self.ldf = ldf
        self.last_error: Exception | None = None
        self.offset_us = 0
        self._state = NetworkState.DISCONNECTED
        self._lock = threading.RLock()
        self.config: LinConfig | None = None
        self.scheduler: Scheduler | None = None
        self.responder: SlaveResponder | None = None
        baudrate = 19200
        if isinstance(definition.params, LinParams) and isinstance(bus, LinBus):
            params = definition.params
            baudrate = params.baudrate
            channel = definition.channel.channel_id if definition.channel else definition.name
            self.config = LinConfig(channel, params.role, params.baudrate, params.version)
            self.responder = SlaveResponder(bus, ldf, self.config)
            self.scheduler = Scheduler(
                bus, scheduler_clock or MonotonicClock(), on_error=self._on_failure
            )
        self.stats = Stats(baudrate)
        self.dispatcher = EventDispatcher(bus, on_error=self._on_failure, network=definition.id)
        self._halted = False

    # ------------------------------------------------------------ state

    @property
    def id(self) -> int:
        return self.definition.id

    @property
    def name(self) -> str:
        return self.definition.name

    @property
    def kind(self) -> BusKind:
        return self.definition.kind

    @property
    def state(self) -> NetworkState:
        return self._state

    def _on_failure(self, exc: Exception) -> None:
        # No lock: runs on the scheduler or dispatcher thread while stop() may hold
        # the lock and wait for that very thread.
        self.last_error = exc
        self._state = NetworkState.ERROR
        if exc is not self.dispatcher.error:  # the dispatcher queued its own error event
            self.dispatcher.post(self.dispatcher.error_event(self._now_us()))

    def _now_us(self) -> int:
        try:
            return self.bus.now_us()
        except Exception:
            return 0

    # ------------------------------------------------------------ control

    def open(self) -> None:
        """Claim the channel (Connect)."""
        with self._lock:
            if self.bus.state is BusState.CLOSED:
                self.bus.open(self._open_config())
            if self._state is NetworkState.DISCONNECTED:
                self._state = NetworkState.CONNECTED

    def _open_config(self) -> Any:
        if self.config is not None:
            return self.config
        raise NetworkSetupError(f"{self.name}: no bus configuration for {self.kind.value}")

    def start(self, offset_us: int = 0, *, clear: bool = True) -> None:
        """Activate the channel and capture; event times get ``offset_us`` added.

        ``clear`` resets the statistics first.
        """
        with self._lock:
            if self._state is NetworkState.RUNNING:
                return
            self.last_error = None
            self._halted = False
            self.offset_us = offset_us
            if clear:
                self.stats.reset()
            try:
                if self.bus.state is BusState.CLOSED:
                    self.bus.open(self._open_config())
                if self.responder is not None:
                    self.responder.apply_all()
                self.bus.start()
                # RUNNING before the threads start: a reader failing at once sets ERROR
                # and must not be overwritten here.
                self._state = NetworkState.RUNNING
                self.dispatcher.start()
            except Exception as exc:
                self._cleanup()
                self.last_error = exc
                self._state = NetworkState.ERROR
                raise

    def stop(self) -> None:
        """Stop monitoring; the channel stays claimed. Safe in any state.

        Every step runs even if an earlier one fails; the first error is raised.
        """
        with self._lock:
            self._cleanup()
            if self._state is not NetworkState.ERROR:
                self._state = (
                    NetworkState.DISCONNECTED
                    if self.bus.state is BusState.CLOSED
                    else NetworkState.CONNECTED
                )

    def halt(self) -> None:
        """After a failure while running: stop this network once, keep the ERROR state."""
        with self._lock:
            if self._halted:
                return
            self._halted = True
            with contextlib.suppress(Exception):  # the first error is already in last_error
                self._cleanup()
            self._state = NetworkState.ERROR

    def close(self) -> None:
        """Stop and release the channel completely (Disconnect), even when stopping fails."""
        with self._lock:
            try:
                self.stop()
            finally:
                try:
                    self.bus.close()
                finally:
                    self._state = NetworkState.DISCONNECTED

    def _cleanup(self) -> None:
        try:
            if self.scheduler is not None:
                self.scheduler.stop()
        finally:
            try:
                self.bus.stop()
            finally:
                self.dispatcher.stop()  # reads what the bus still holds

    def drain(self, max_events: int = 20_000) -> list[BusEvent]:
        """New events with the start offset applied; also feeds ``stats``."""
        events = self.dispatcher.drain(max_events)
        if not events:
            return events
        offset = self.offset_us
        if offset:
            events = [dataclasses.replace(e, t_us=e.t_us + offset) for e in events]
        self.stats.update(e for e in events if isinstance(e, LinEvent))
        return events


# ---------------------------------------------------------------------- Measurement


class MeasurementState(Enum):
    IDLE = 1  # nothing connected
    CONNECTED = 2
    RUNNING = 3


@dataclass(frozen=True, slots=True)
class ConnectReport:
    """Networks that could not be connected or started: network id -> message (English).

    ``warnings``: networks that are connected but whose saved setup (responder,
    simulated nodes) could not be restored completely.
    """

    failed: dict[int, str] = field(default_factory=dict)
    warnings: dict[int, str] = field(default_factory=dict)


class Measurement:
    def __init__(
        self,
        config: MeasurementConfig,
        *,
        bus_factory: BusFactory = create_bus_for_network,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
        trace_capacity: int = DEFAULT_CAPACITY,
        scheduler_clock: Clock | None = None,
    ) -> None:
        self.config = config
        self.trace = TraceStore(trace_capacity)
        self.networks: dict[int, NetworkRuntime] = {}
        self._bus_factory = bus_factory
        self._clock_ns = clock_ns
        self._scheduler_clock = scheduler_clock
        self._state = MeasurementState.IDLE
        self._lock = threading.RLock()

    @property
    def state(self) -> MeasurementState:
        return self._state

    def runtime(self, network_id: int) -> NetworkRuntime:
        return self.networks[network_id]

    def lin_runtimes(self) -> list[NetworkRuntime]:
        return [r for r in self.networks.values() if r.kind is BusKind.LIN]

    # ------------------------------------------------------------ connect

    def connect(self) -> ConnectReport:
        """Claim the channel of every enabled network; failures are reported, not raised.

        Configuration problems (two networks on one channel, ...) refuse the whole
        connect with :class:`NetworkSetupError`.
        """
        with self._lock:
            if self._state is not MeasurementState.IDLE:
                return ConnectReport()
            issues = validate_networks(self.config.networks)
            if issues:
                raise NetworkSetupError("\n".join(i.message for i in issues))
            failed: dict[int, str] = {}
            warnings: dict[int, str] = {}
            for net in self.config.networks:
                if not net.enabled:
                    continue
                try:
                    runtime = self._open_network(net)
                except Exception as exc:
                    failed[net.id] = str(exc) or type(exc).__name__
                else:
                    self.networks[net.id] = runtime
                    try:
                        self._apply_lin_state(runtime)
                    except Exception as exc:  # a stale setup must not leak the claimed channels
                        warnings[net.id] = f"{net.name}: setup not restored: {exc}"
            if self.networks:
                self._state = MeasurementState.CONNECTED
            return ConnectReport(failed, warnings)

    def _open_network(self, net: NetworkDef) -> NetworkRuntime:
        ldf = _load_network_ldf(net) if net.kind is BusKind.LIN else None
        bus = self._bus_factory(net, ldf)
        runtime = NetworkRuntime(net, bus, ldf, scheduler_clock=self._scheduler_clock)
        try:
            runtime.open()
        except BaseException:
            bus.close()
            raise
        return runtime

    def _apply_lin_state(self, runtime: NetworkRuntime) -> None:
        state = self.config.lin_state.get(runtime.id)
        responder = runtime.responder
        if state is None or responder is None:
            return
        if state.simulated_nodes:
            responder.simulate_nodes(state.simulated_nodes)
        for r in state.responses:
            responder.set_raw(r.frame_id, r.data, r.checksum)
            responder.inject_fault(r.frame_id, r.fault)
            responder.enable(r.frame_id, r.enabled)

    # ------------------------------------------------------------ run

    def start(self, *, clear: bool = True) -> ConnectReport:
        """Start every connected network. A network that fails to start is reported and
        left in ERROR; the others run. Raises only when no network could start."""
        with self._lock:
            if self._state is MeasurementState.RUNNING:
                return ConnectReport()
            if not self.networks:
                raise NetworkSetupError("No network is connected")
            if clear:
                self.trace.clear()
            t0 = self._clock_ns()
            failed: dict[int, str] = {}
            first_error: Exception | None = None
            for runtime in self.networks.values():
                try:
                    runtime.start((self._clock_ns() - t0) // 1000, clear=clear)
                except Exception as exc:
                    failed[runtime.id] = str(exc) or type(exc).__name__
                    first_error = first_error or exc
            if len(failed) == len(self.networks) and first_error is not None:
                raise first_error
            self._state = MeasurementState.RUNNING
            return ConnectReport(failed)

    def stop(self) -> None:
        """Stop every network (channels stay claimed); the first error is raised at the end."""
        with self._lock:
            first_error: Exception | None = None
            for runtime in self.networks.values():
                try:
                    runtime.stop()
                except Exception as exc:
                    first_error = first_error or exc
            if self.networks:
                self._state = MeasurementState.CONNECTED
            if first_error is not None:
                raise first_error

    def disconnect(self) -> None:
        """Release every channel, even when stopping fails; the first error is raised."""
        with self._lock:
            first_error: Exception | None = None
            for runtime in self.networks.values():
                try:
                    runtime.close()
                except Exception as exc:
                    first_error = first_error or exc
            self.networks = {}
            self._state = MeasurementState.IDLE
            if first_error is not None:
                raise first_error

    # ------------------------------------------------------------ GUI side

    def drain(self, max_events: int = 20_000) -> list[BusEvent]:
        """New events of every network, in time order, added to ``trace``. Call from one thread.

        A network that failed while running is stopped here (once); the others go on.
        """
        events: list[BusEvent] = []
        for runtime in self.networks.values():
            if runtime.state is NetworkState.ERROR and self._state is MeasurementState.RUNNING:
                runtime.halt()
            events.extend(runtime.drain(max_events))
        if events:
            events.sort(key=_time_then_network)
            self.trace.extend(events)
        return events

    def clear(self) -> None:
        """Clear button: empty the shared trace and every network's statistics."""
        self.trace.clear()
        for runtime in self.networks.values():
            runtime.stats.reset()


def _time_then_network(event: BusEvent) -> tuple[int, int]:
    return (event.t_us, event.network)


def _load_network_ldf(net: NetworkDef) -> LdfModel | None:
    """The first LDF of a LIN network drives decoding, schedule and nodes (DB-06)."""
    for path in net.databases:
        if PurePath(path).suffix.lower() != ".ldf":
            continue
        result = load_ldf(path)
        if result.model is None:
            first = result.errors[0].message if result.errors else "unknown error"
            raise NetworkSetupError(f"{net.name}: cannot load LDF {path}: {first}")
        return result.model
    return None
