"""Measurement: several networks run together with one merged trace (Qt-free).

``NetworkRuntime`` runs one network: its bus, dispatcher and statistics, and
for LIN the scheduler and responder (what ``Session`` did for the single LIN
bus of earlier versions). ``Measurement`` owns the runtimes of every enabled
network and the trace they share.

Rules (see the multi-network design):

- Works like a CANoe measurement (phase 4): ``prepare`` builds the runtime of
  every Active network (``NetworkDef.enabled``) and loads its databases without
  claiming any channel, so the docks can be edited while stopped. Start claims
  and activates the channels; a network that cannot open is reported and left
  in ERROR, the others run (MEA-01, MEA-02). Stop stops every network and
  releases its channel, every step running even when an earlier one fails
  (MEA-03, MEA-04). The runtimes stay, so edits made while stopped apply at the
  next Start.
- ``connect``/``disconnect`` remain for the headless runner and tests: claim
  the channels without starting, and stop plus forget every runtime.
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
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePath
from typing import Any

from bm_app.dispatcher import EventDispatcher
from bm_app.registry import NetworkSetupError, create_bus_for_network
from bm_core.bus import Bus, BusError, BusState, LinBus
from bm_core.can import CanBus, CanConfig, CanTx, CyclicSender, SendRejected
from bm_core.clock import Clock, MonotonicClock
from bm_core.config import MeasurementConfig
from bm_core.db import (
    DatabaseIssue,
    DatabaseLoadError,
    LdfDatabase,
    MergedDatabase,
    SignalDatabase,
    load_network_database,
)
from bm_core.ldf.model import LdfModel
from bm_core.network import BusKind, CanParams, LinParams, NetworkDef, validate_networks
from bm_core.responder import SlaveResponder
from bm_core.scheduler import Scheduler
from bm_core.stats import Stats
from bm_core.trace_store import DEFAULT_CAPACITY, TraceStore
from bm_core.types import BusEvent, LinConfig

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
        database: MergedDatabase | None = None,
        scheduler_clock: Clock | None = None,
    ) -> None:
        """``ldf``: the first LDF of a LIN network (schedule, nodes); ``database``: every
        database file of the network, for decoding (default: just ``ldf``)."""
        self.definition = definition
        self.bus = bus
        self.ldf = ldf
        if database is None:
            source = definition.databases[0] if definition.databases else definition.name
            parts = [LdfDatabase(ldf, source)] if ldf is not None else []
            database = MergedDatabase(definition.kind, parts)
        self._database = database
        self.last_error: Exception | None = None
        self.offset_us = 0
        self._state = NetworkState.DISCONNECTED
        self._lock = threading.RLock()
        self.config: LinConfig | CanConfig | None = None
        self.scheduler: Scheduler | None = None
        self.responder: SlaveResponder | None = None
        self.cyclic: CyclicSender | None = None
        baudrate = 19200
        channel = definition.channel.channel_id if definition.channel else definition.name
        if isinstance(definition.params, LinParams) and isinstance(bus, LinBus):
            params = definition.params
            baudrate = params.baudrate
            lin_config = LinConfig(channel, params.role, params.baudrate, params.version)
            self.config = lin_config
            self.responder = SlaveResponder(bus, ldf, lin_config)
            self.scheduler = Scheduler(
                bus, scheduler_clock or MonotonicClock(), on_error=self._on_failure
            )
        elif isinstance(definition.params, CanParams) and isinstance(bus, CanBus):
            self.config = CanConfig.from_params(channel, definition.params)
            self.cyclic = CyclicSender(
                bus.send, scheduler_clock or MonotonicClock(), on_error=self._on_cyclic_error
            )
        if isinstance(definition.params, CanParams):
            params_can = definition.params
            self.stats = Stats.for_can(
                params_can.bitrate, params_can.data_bitrate if params_can.fd else None
            )
        else:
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
    def lin_config(self) -> LinConfig | None:
        return self.config if isinstance(self.config, LinConfig) else None

    @property
    def database(self) -> MergedDatabase:
        return self._database

    def set_database(self, database: MergedDatabase) -> None:
        """Swap the decoding database; safe while running (one reference assignment)."""
        self._database = database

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

    def _on_cyclic_error(self, handle: int, exc: Exception) -> None:
        """The sender already switched the row off; a broken bus also fails the network."""
        if isinstance(exc, SendRejected):
            return
        if isinstance(exc, BusError) and self.bus.state is not BusState.RUNNING:
            return  # Stop raced with a send: not a failure
        self._on_failure(exc)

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

    def start(
        self,
        offset_us: int = 0,
        *,
        clear: bool = True,
        t0_ns: int | None = None,
        clock_ns: Callable[[], int] | None = None,
    ) -> None:
        """Activate the channel and capture; event times get ``offset_us`` added.

        With ``t0_ns`` and ``clock_ns`` (the measurement's start and clock) the offset is
        instead read from the clock right before the bus starts, after the slow steps
        (open, restoring responses), so it matches the bus's own time zero.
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
                if t0_ns is not None and clock_ns is not None:
                    self.offset_us = (clock_ns() - t0_ns) // 1000
                self.bus.start()
                # RUNNING before the threads start: a reader failing at once sets ERROR
                # and must not be overwritten here.
                self._state = NetworkState.RUNNING
                self.dispatcher.start()
                if self.cyclic is not None:
                    self.cyclic.start()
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
        """Stop and release the channel completely, even when stopping fails.

        A network in ERROR stays in ERROR (shown until the next Start)."""
        with self._lock:
            try:
                self.stop()
            finally:
                try:
                    self.bus.close()
                finally:
                    if self._state is not NetworkState.ERROR:
                        self._state = NetworkState.DISCONNECTED

    def send(self, tx: CanTx) -> None:
        """Send one CAN frame now (CAN networks only); errors go to the caller."""
        if not isinstance(self.bus, CanBus):
            raise BusError(f"{self.name}: only CAN networks send CAN frames")
        self.bus.send(tx)

    def _cleanup(self) -> None:
        try:
            if self.scheduler is not None:
                self.scheduler.stop()
        finally:
            try:
                if self.cyclic is not None:
                    self.cyclic.stop_all()  # MEA-03: Stop switches every cyclic row off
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
        self.stats.update(events)
        return events


# ---------------------------------------------------------------------- Measurement


class MeasurementState(Enum):
    IDLE = 1  # not prepared: no runtimes
    STOPPED = 2  # runtimes built; channels released (or only claimed, via connect())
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
        self._prepare_failed: dict[int, str] = {}

    @property
    def state(self) -> MeasurementState:
        return self._state

    def runtime(self, network_id: int) -> NetworkRuntime:
        return self.networks[network_id]

    def lin_runtimes(self) -> list[NetworkRuntime]:
        return [r for r in self.networks.values() if r.kind is BusKind.LIN]

    # ------------------------------------------------------------ databases

    def databases(self) -> Mapping[int, SignalDatabase]:
        """The decoding database of every connected network, by network id.

        A live view: a reload or a new connect shows up without asking again.
        """
        return _DatabaseView(self.networks)

    def reload_databases(self, network_id: int) -> list[DatabaseIssue]:
        """Read the network's database files again, in the configured order (DB-04).

        Works in every state and never stops the bus. A file that fails now but loaded
        before keeps its previous version, so a typo does not empty a running trace.
        """
        net = self.config.network(network_id)
        runtime = self.networks.get(network_id)
        if net is None or runtime is None:
            return []
        with self._lock:  # one reload at a time, so the last file list wins
            fresh = load_network_database(net)
            old_parts = {p.source: p for p in runtime.database.parts}
            new_parts = {p.source: p for p in fresh.parts}
            kept = {i.source for i in fresh.load_issues if i.source in old_parts}
            if kept:  # a file that broke since the last load: keep using its last good copy
                parts = [
                    new_parts[path] if path in new_parts else old_parts[path]
                    for path in net.databases
                    if path in new_parts or path in kept
                ]
                notes = [
                    dataclasses.replace(i, message=f"{i.message} (previous version kept)")
                    if i.source in kept
                    else i
                    for i in fresh.load_issues
                ]
                fresh = MergedDatabase(net.kind, parts, notes)
            runtime.set_database(fresh)
            return list(fresh.issues)

    def set_network_databases(
        self, network_id: int, databases: tuple[str, ...]
    ) -> list[DatabaseIssue]:
        """Change the database files of a network (allowed while connected) and reload."""
        with self._lock:
            nets = tuple(
                dataclasses.replace(n, databases=databases) if n.id == network_id else n
                for n in self.config.networks
            )
            self.config = dataclasses.replace(self.config, networks=nets)
            runtime = self.networks.get(network_id)
            if runtime is not None:
                runtime.definition = dataclasses.replace(runtime.definition, databases=databases)
        return self.reload_databases(network_id)

    # ------------------------------------------------------------ prepare

    def prepare(self, config: MeasurementConfig | None = None) -> ConnectReport:
        """Build the runtime of every Active network without claiming any channel.

        Databases are loaded and the saved LIN setup restored here. A network whose
        setup fails (no backend, first LDF broken) is reported in ``failed``; the
        others are built. Called again (e.g. with a changed ``config``), it rebuilds
        every runtime. Configuration problems (two networks on one channel, ...)
        refuse the whole call with :class:`NetworkSetupError`.
        """
        with self._lock:
            if self._state is MeasurementState.RUNNING:
                raise NetworkSetupError("Stop the measurement to change the networks")
            wanted = self.config if config is None else config
            issues = validate_networks(wanted.networks)
            if issues:  # a refused configuration leaves the old one in place
                raise NetworkSetupError("\n".join(i.message for i in issues))
            self.config = wanted
            self._drop_runtimes()
            failed: dict[int, str] = {}
            warnings: dict[int, str] = {}
            for net in self.config.networks:
                if not net.enabled:
                    continue
                try:
                    runtime = self._build_network(net)
                except Exception as exc:
                    failed[net.id] = str(exc) or type(exc).__name__
                    continue
                self.networks[net.id] = runtime
                notes = [f"{net.name}: {issue}" for issue in runtime.database.issues]
                try:
                    self._apply_lin_state(runtime)
                except Exception as exc:
                    notes.append(f"{net.name}: setup not restored: {exc}")
                if notes:
                    warnings[net.id] = "\n".join(notes)
            self._prepare_failed = dict(failed)
            self._state = MeasurementState.STOPPED
            return ConnectReport(failed, warnings)

    def _retry_failed_networks(self) -> dict[int, str]:
        """Build again the networks whose setup failed (e.g. an LDF fixed on disk since)."""
        warnings: dict[int, str] = {}
        for nid in list(self._prepare_failed):
            try:
                net = self.config.network(nid)
                runtime = self._build_network(net)
            except Exception as exc:
                self._prepare_failed[nid] = str(exc) or type(exc).__name__
                continue
            del self._prepare_failed[nid]
            self.networks[nid] = runtime
            notes = [f"{net.name}: {issue}" for issue in runtime.database.issues]
            try:
                self._apply_lin_state(runtime)
            except Exception as exc:
                notes.append(f"{net.name}: setup not restored: {exc}")
            if notes:
                warnings[nid] = "\n".join(notes)
        return warnings

    def _drop_runtimes(self) -> None:
        for runtime in self.networks.values():
            with contextlib.suppress(Exception):  # already released by stop()
                runtime.close()
        self.networks = {}

    def connect(self) -> ConnectReport:
        """Prepare (if needed) and claim every channel without starting (headless runner).

        A network that cannot be opened is reported and dropped; the others stay claimed.
        """
        with self._lock:
            if self._state is MeasurementState.RUNNING:
                return ConnectReport()
            if self._state is MeasurementState.IDLE:
                prepared = self.prepare()
            else:
                prepared = ConnectReport(dict(self._prepare_failed))
            failed = dict(prepared.failed)
            for nid, runtime in list(self.networks.items()):
                try:
                    runtime.open()
                except Exception as exc:
                    failed[nid] = str(exc) or type(exc).__name__
                    with contextlib.suppress(Exception):
                        runtime.bus.close()
                    del self.networks[nid]
            return ConnectReport(failed, dict(prepared.warnings))

    def _build_network(self, net: NetworkDef) -> NetworkRuntime:
        first = _load_first_ldf(net) if net.kind is BusKind.LIN else None
        ldf = first.model() if first is not None else None
        database = load_network_database(
            net, preloaded={first.source: first} if first is not None else None
        )
        bus = self._bus_factory(net, ldf)
        return NetworkRuntime(
            net, bus, ldf, database=database, scheduler_clock=self._scheduler_clock
        )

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
        """Claim and activate the channel of every prepared network (prepares first if needed).

        ``failed`` holds the networks that could not be set up or opened; those are left
        in ERROR (retried at the next Start) and the others run. Raises only when no
        network could start.
        """
        with self._lock:
            if self._state is MeasurementState.RUNNING:
                return ConnectReport()
            warnings: dict[int, str] = {}
            if self._state is MeasurementState.IDLE:
                warnings = dict(self.prepare().warnings)
            else:
                warnings = self._retry_failed_networks()
            failed = dict(self._prepare_failed)
            if not self.networks:
                detail = "\n".join(failed.values())
                raise NetworkSetupError(detail or "No network is active")
            if clear:
                self.trace.clear()
            t0 = self._clock_ns()
            first_error: Exception | None = None
            started = 0
            for runtime in self.networks.values():
                try:
                    runtime.start(clear=clear, t0_ns=t0, clock_ns=self._clock_ns)
                except Exception as exc:
                    failed[runtime.id] = str(exc) or type(exc).__name__
                    first_error = first_error or exc
                    with contextlib.suppress(Exception):  # do not keep a half-open channel
                        runtime.close()
                else:
                    started += 1
            if started == 0 and first_error is not None:
                raise first_error
            self._state = MeasurementState.RUNNING
            return ConnectReport(failed, warnings)

    def stop(self) -> None:
        """Stop every network and release its channel; the runtimes stay for editing.

        Every step runs for every network even when one fails; the first error is
        raised at the end.
        """
        with self._lock:
            first_error: Exception | None = None
            for runtime in self.networks.values():
                try:
                    runtime.close()
                except Exception as exc:
                    first_error = first_error or exc
            if self._state is not MeasurementState.IDLE:
                self._state = MeasurementState.STOPPED
            if first_error is not None:
                raise first_error

    def disconnect(self) -> None:
        """Stop, release every channel and forget the runtimes; the first error is raised."""
        with self._lock:
            try:
                self.stop()
            finally:
                self.networks = {}
                self._prepare_failed = {}
                self._state = MeasurementState.IDLE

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


def _load_first_ldf(net: NetworkDef) -> LdfDatabase | None:
    """The first LDF of a LIN network drives schedule and nodes (DB-06); it must load."""
    for path in net.databases:
        if PurePath(path).suffix.lower() != ".ldf":
            continue
        try:
            return LdfDatabase.load(path)
        except DatabaseLoadError as exc:
            raise NetworkSetupError(
                f"{net.name}: cannot load LDF {path}: {exc.issue.message}"
            ) from exc
    return None


class _DatabaseView(Mapping[int, SignalDatabase]):
    def __init__(self, networks: dict[int, NetworkRuntime]) -> None:
        self._networks = networks

    def __getitem__(self, network_id: int) -> SignalDatabase:
        return self._networks[network_id].database

    def __iter__(self) -> Iterator[int]:
        return iter(dict(self._networks))

    def __len__(self) -> int:
        return len(self._networks)
