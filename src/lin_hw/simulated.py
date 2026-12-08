"""SimulatedBus: a LIN bus in software, for development, CI and demos.

The bus holds "virtual slaves": nodes that are not this application, standing
in for the real ECUs. Headers come from this channel (``send_header`` when it
is the master) or from an external master (``inject_header``). For each header
the bus decides who answers, exactly as on a real bus:

- nobody -> ``NO_RESPONSE``
- this channel (``set_response``) -> ``FRAME`` with direction TX
- one virtual slave -> ``FRAME`` with direction RX
- more than one -> ``BIT_ERROR`` (collision)

A response sent with a checksum model other than the one the LDF / LIN version
prescribes is received as ``CHECKSUM_ERROR``. Event timestamps are the end of
the frame, computed from the baudrate.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Iterable
from dataclasses import dataclass

from lin_core.bus import BusError, BusState, LinBus
from lin_core.clock import Clock, MonotonicClock
from lin_core.codec import initial_data
from lin_core.ldf.model import LdfModel
from lin_core.protocol import HEADER_BITS, checksum, checksum_model_for, frame_timing
from lin_core.types import (
    BusConfig,
    ChecksumModel,
    Direction,
    EventKind,
    Fault,
    LinEvent,
    check_frame_id,
)

GO_TO_SLEEP = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF])
MASTER_REQUEST_ID = 0x3C


def _other(model: ChecksumModel) -> ChecksumModel:
    return ChecksumModel.CLASSIC if model is ChecksumModel.ENHANCED else ChecksumModel.ENHANCED


@dataclass
class _Response:
    data: bytes
    checksum: ChecksumModel | None = None
    enabled: bool = True
    fault: Fault | None = None


class VirtualSlave:
    """A simulated ECU: answers the frames it publishes, optionally with a fault."""

    def __init__(self, name: str, responses: dict[int, bytes] | None = None) -> None:
        self.name = name
        self._responses: dict[int, _Response] = {
            check_frame_id(fid): _Response(bytes(data)) for fid, data in (responses or {}).items()
        }
        self._lock = threading.Lock()

    @classmethod
    def from_ldf(cls, model: LdfModel, node: str) -> VirtualSlave:
        """Slave publishing ``node``'s frames with their LDF init values."""
        frames = model.frames_published_by(node)
        return cls(node, {frame.id: initial_data(frame) for frame in frames})

    @property
    def frame_ids(self) -> tuple[int, ...]:
        with self._lock:
            return tuple(sorted(self._responses))

    def set_data(self, frame_id: int, data: bytes) -> None:
        with self._lock:
            response = self._responses.setdefault(check_frame_id(frame_id), _Response(b""))
            response.data = bytes(data)

    def data(self, frame_id: int) -> bytes:
        with self._lock:
            return self._responses[frame_id].data

    def set_fault(self, frame_id: int, fault: Fault | None) -> None:
        with self._lock:
            self._responses[frame_id].fault = fault

    def _response_for(self, frame_id: int) -> _Response | None:
        with self._lock:
            response = self._responses.get(frame_id)
            if response is None:
                return None
            return _Response(response.data, response.checksum, response.enabled, response.fault)


class SimulatedBus(LinBus):
    def __init__(
        self,
        ldf: LdfModel | None = None,
        clock: Clock | None = None,
        virtual_nodes: Iterable[str] | None = None,
    ) -> None:
        """``virtual_nodes``: LDF nodes present on the simulated bus. Default: all slaves."""
        super().__init__()
        self._ldf = ldf
        self._clock = clock or MonotonicClock()
        self._t0 = self._clock.now()
        self._events: queue.Queue[LinEvent] = queue.Queue()
        self._own: dict[int, _Response] = {}
        self._own_lock = threading.Lock()
        self._traffic_lock = threading.Lock()  # one header at a time
        if virtual_nodes is None:
            virtual_nodes = [s.name for s in ldf.slaves] if ldf is not None else []
        self.slaves: dict[str, VirtualSlave] = {}
        for node in virtual_nodes:
            if ldf is None:
                raise ValueError("virtual nodes from names need an LDF; add VirtualSlave objects")
            if node not in ldf.node_names:
                raise ValueError(f"node {node!r} is not in the LDF")
            self.slaves[node] = VirtualSlave.from_ldf(ldf, node)

    def add_slave(self, slave: VirtualSlave) -> None:
        self.slaves[slave.name] = slave

    # ------------------------------------------------------------ simulation API

    def inject_header(self, frame_id: int) -> None:
        """A header sent by an external (simulated) master. Works in any role."""
        check_frame_id(frame_id)
        self._require(BusState.RUNNING)
        self._process_header(frame_id)

    # ------------------------------------------------------------ LinBus hooks

    def now_us(self) -> int:
        return round((self._clock.now() - self._t0) * 1_000_000)

    def _do_open(self, config: BusConfig) -> None:
        pass

    def _do_start(self) -> None:
        self._t0 = self._clock.now()

    def _do_stop(self) -> None:
        pass

    def _do_close(self) -> None:
        with self._own_lock:
            self._own.clear()

    def _do_send_header(self, frame_id: int) -> None:
        self._process_header(frame_id)

    def _do_set_response(self, frame_id: int, data: bytes, checksum: ChecksumModel | None) -> None:
        with self._own_lock:
            self._own[frame_id] = _Response(data, checksum)

    def _do_enable_response(self, frame_id: int, on: bool) -> None:
        with self._own_lock:
            if frame_id not in self._own:
                raise BusError(f"no response set for 0x{frame_id:02X}")
            self._own[frame_id].enabled = on

    def _do_send_sleep(self) -> None:
        with self._traffic_lock:
            t = self.now_us()
            end = t + int(frame_timing(8, self.config.baudrate).nominal_us)
            self._emit_frame(
                MASTER_REQUEST_ID, GO_TO_SLEEP, ChecksumModel.CLASSIC, Direction.TX, end
            )
            self._events.put(LinEvent(t_us=end, kind=EventKind.SLEEP))

    def _do_send_wakeup(self) -> None:
        self._events.put(LinEvent(t_us=self.now_us(), kind=EventKind.WAKEUP))

    def _do_read_events(self, timeout_s: float) -> list[LinEvent]:
        events: list[LinEvent] = []
        try:
            events.append(
                self._events.get(timeout=timeout_s) if timeout_s > 0 else self._events.get_nowait()
            )
        except queue.Empty:
            return events
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events

    # ------------------------------------------------------------ core

    def _expected_model(self, frame_id: int) -> ChecksumModel:
        if self._ldf is not None:
            return self._ldf.checksum_model(frame_id)
        return checksum_model_for(frame_id, self.config.version)

    def _process_header(self, frame_id: int) -> None:
        with self._traffic_lock:
            t_header = self.now_us()
            answers: list[tuple[_Response, Direction]] = []
            with self._own_lock:
                own = self._own.get(frame_id)
                if own is not None and own.enabled:
                    answers.append((_Response(own.data, own.checksum), Direction.TX))
            for slave in self.slaves.values():
                response = slave._response_for(frame_id)
                if response is not None and response.enabled:
                    answers.append((response, Direction.RX))

            answers = [(r, d) for r, d in answers if r.fault is not Fault.NO_RESPONSE]
            baud = self.config.baudrate
            if not answers:
                end = t_header + int(HEADER_BITS * 1_000_000 / baud)
                self._events.put(LinEvent(end, EventKind.NO_RESPONSE, frame_id=frame_id))
                return
            if len(answers) > 1:
                end = t_header + int(frame_timing(1, baud).nominal_us)
                self._events.put(LinEvent(end, EventKind.BIT_ERROR, frame_id=frame_id))
                return

            response, direction = answers[0]
            expected = self._expected_model(frame_id)
            model = response.checksum or expected
            if response.fault is Fault.WRONG_CHECKSUM:
                model = _other(expected)
            end = t_header + int(frame_timing(len(response.data), baud).nominal_us)
            self._emit_frame(frame_id, response.data, model, direction, end, expected)

    def _emit_frame(
        self,
        frame_id: int,
        data: bytes,
        model: ChecksumModel,
        direction: Direction,
        t_us: int,
        expected: ChecksumModel | None = None,
    ) -> None:
        kind = EventKind.FRAME if expected in (None, model) else EventKind.CHECKSUM_ERROR
        self._events.put(
            LinEvent(
                t_us=t_us,
                kind=kind,
                frame_id=frame_id,
                data=data,
                checksum=checksum(data, model, frame_id),
                checksum_model=model,
                direction=direction,
            )
        )
