"""SlaveResponder: the responses this application gives on the bus.

The table can be edited before the bus is opened; it is sent to the bus by
:meth:`apply_all` (``NetworkRuntime.start`` does this) and kept in sync afterwards.

It owns the table "frame id -> data / checksum / on-off / fault" and pushes it
to the bus with ``set_response`` and ``enable_response``. Both roles use it:

- as master it answers for the master's own frames and for any simulated slaves;
- as slave it answers only for the slave nodes the user chose to simulate.

Everything is registered before ``NetworkRuntime.start`` where possible: the XL API
only lets a running channel change data, DLC and checksum of an ID that was
registered earlier (see the VN1611 report), and ``enable_response`` switches it
on and off. :meth:`apply_all` re-sends the whole table after a bus re-open.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from bm_core.bus import BusError, BusState, LinBus
from bm_core.codec import DecodedSignal, Value, decode, encode, initial_data
from bm_core.ldf.model import FrameKind, LdfModel
from bm_core.protocol import checksum_model_for
from bm_core.types import (
    MAX_DATA_LENGTH,
    ChecksumModel,
    Fault,
    LinConfig,
    Role,
    check_frame_id,
)


@dataclass(frozen=True, slots=True)
class ResponseState:
    """Snapshot of one response, as shown in the Send/Response table."""

    frame_id: int
    data: bytes
    checksum: ChecksumModel | None = None  # None = what the LDF / LIN version prescribes
    enabled: bool = True
    fault: Fault | None = None
    simulated_node: str | None = None  # node whose LDF frame this is, if any

    @property
    def active(self) -> bool:
        """Whether the bus will actually answer the header."""
        return self.enabled and self.fault is not Fault.NO_RESPONSE


def _other(model: ChecksumModel) -> ChecksumModel:
    return ChecksumModel.CLASSIC if model is ChecksumModel.ENHANCED else ChecksumModel.ENHANCED


class SlaveResponder:
    def __init__(
        self, bus: LinBus, ldf: LdfModel | None = None, config: LinConfig | None = None
    ) -> None:
        """``config`` is used for role and LIN version while the bus is still closed,
        so responses can be prepared before the channel is opened."""
        self._bus = bus
        self._ldf = ldf
        self._config = config
        self._states: dict[int, ResponseState] = {}
        self._nodes: frozenset[str] = frozenset()
        self._lock = threading.RLock()

    # ------------------------------------------------------------ queries

    @property
    def simulated_nodes(self) -> frozenset[str]:
        with self._lock:
            return self._nodes

    def states(self) -> list[ResponseState]:
        with self._lock:
            return [self._states[fid] for fid in sorted(self._states)]

    def state(self, frame_id: int) -> ResponseState | None:
        with self._lock:
            return self._states.get(frame_id)

    def decoded(self, frame_id: int) -> list[DecodedSignal]:
        """Signals of the current response, if the frame is in the LDF."""
        with self._lock:
            state = self._states[frame_id]
        if self._ldf is None or frame_id not in self._ldf.frames:
            return []
        return decode(self._ldf.frame(frame_id), state.data)

    # ------------------------------------------------------------ simulated nodes

    def simulate_nodes(self, nodes: Iterable[str]) -> None:
        """Answer for the frames the given LDF nodes publish (TX-04).

        Data starts from the signals' init values; existing data for a frame is
        kept so a running simulation is not reset. Frames of nodes that are no
        longer simulated stop answering. Diagnostic frames are not simulated.
        """
        ldf = self._require_ldf()
        wanted = frozenset(nodes)
        unknown = wanted - set(ldf.node_names)
        if unknown:
            raise ValueError(f"not in the LDF: {', '.join(sorted(unknown))}")
        if self._current_config().role is Role.SLAVE and ldf.master.name in wanted:
            raise ValueError("a slave cannot simulate the master node")

        with self._lock:
            keep: set[int] = set()
            for node in sorted(wanted):
                for frame in ldf.frames_published_by(node):
                    if frame.kind is FrameKind.DIAGNOSTIC:
                        continue
                    keep.add(frame.id)
                    existing = self._states.get(frame.id)
                    if existing is None:
                        self._store(
                            ResponseState(frame.id, initial_data(frame), simulated_node=node)
                        )
                    elif existing.simulated_node != node:
                        # Node (re)joins the simulation: keep the data, answer again.
                        self._store(replace(existing, simulated_node=node, enabled=True))
            for fid in [f for f, s in self._states.items() if s.simulated_node and f not in keep]:
                self._store(replace(self._states[fid], enabled=False, simulated_node=None))
            self._nodes = wanted

    # ------------------------------------------------------------ editing

    def set_raw(self, frame_id: int, data: bytes, checksum: ChecksumModel | None = None) -> None:
        """Set the response bytes for ``frame_id`` and enable it (TX-02)."""
        check_frame_id(frame_id)
        if not 1 <= len(data) <= MAX_DATA_LENGTH:
            raise ValueError(f"response must be 1..8 bytes, got {len(data)}")
        with self._lock:
            existing = self._states.get(frame_id)
            state = ResponseState(
                frame_id,
                bytes(data),
                checksum,
                enabled=True,
                fault=existing.fault if existing else None,
                simulated_node=existing.simulated_node if existing else None,
            )
            self._store(state)

    def set_signal(self, frame: int | str, signal: str, value: Value, *, raw: bool = False) -> None:
        """Change one signal of the response; takes effect from the next header (TX-05)."""
        self.set_signals(frame, {signal: value}, raw=raw)

    def set_signals(
        self, frame: int | str, values: Mapping[str, Value], *, raw: bool = False
    ) -> None:
        ldf = self._require_ldf()
        frame_def = ldf.frame(frame)
        with self._lock:
            existing = self._states.get(frame_def.id)
            base = (
                existing.data
                if existing is not None and len(existing.data) == frame_def.length
                else None
            )
            data = encode(frame_def, values, base=base, raw=raw)
            if existing is None:
                self._store(ResponseState(frame_def.id, data))
            else:
                self._store(replace(existing, data=data))

    def enable(self, frame_id: int, on: bool) -> None:
        with self._lock:
            self._store(replace(self._existing(frame_id), enabled=on))

    def inject_fault(self, frame_id: int, fault: Fault | None) -> None:
        """Make the response fail on purpose (TX-07); ``None`` clears the fault."""
        with self._lock:
            self._store(replace(self._existing(frame_id), fault=fault))

    def remove(self, frame_id: int) -> None:
        """Stop answering ``frame_id`` and forget its response."""
        with self._lock:
            state = self._states.pop(frame_id, None)
            if state is not None and self._bus.state is not BusState.CLOSED:
                self._bus.enable_response(frame_id, False)

    def apply_all(self) -> None:
        """Send the whole table to the bus again (after the bus was re-opened)."""
        with self._lock:
            for state in self._states.values():
                self._push(state)

    # ------------------------------------------------------------ internals

    def _require_ldf(self) -> LdfModel:
        if self._ldf is None:
            raise RuntimeError("this operation needs an LDF")
        return self._ldf

    def _existing(self, frame_id: int) -> ResponseState:
        state = self._states.get(frame_id)
        if state is None:
            raise KeyError(f"no response defined for 0x{frame_id:02X}")
        return state

    def _current_config(self) -> LinConfig:
        if self._bus.state is not BusState.CLOSED:
            return self._bus.config
        if self._config is None:
            raise BusError("bus is not open")
        return self._config

    def _expected_model(self, frame_id: int) -> ChecksumModel:
        if self._ldf is not None:
            return self._ldf.checksum_model(frame_id)
        return checksum_model_for(frame_id, self._current_config().version)

    def _store(self, state: ResponseState) -> None:
        self._push(state)
        self._states[state.frame_id] = state

    def _push(self, state: ResponseState) -> None:
        if self._bus.state is BusState.CLOSED:
            return  # kept in the table; apply_all() sends it once the bus is open
        model = state.checksum
        if state.fault is Fault.WRONG_CHECKSUM:
            model = _other(model or self._expected_model(state.frame_id))
        self._bus.set_response(state.frame_id, state.data, model)
        self._bus.enable_response(state.frame_id, state.active)
