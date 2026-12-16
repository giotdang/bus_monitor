"""VirtualCanBus: an in-process CAN bus on python-can's ``virtual`` interface.

Every bus opened on the same channel name in this process hears the others, and
hears its own frames back as ``Direction.TX``. Different channel names never
hear each other. Used for development, CI and demos without hardware.
"""

from __future__ import annotations

import threading
import time

import can

from bm_core.bus import BusError, BusState
from bm_core.can import CanBus, CanConfig, CanTx
from bm_core.types import CanEvent, CanEventKind, Direction

#: python-can keeps virtual channels in one process-wide table; the prefix keeps
#: ours apart from any other user of that table.
CHANNEL_PREFIX = "bm-"


class VirtualCanBus(CanBus):
    def __init__(self, channel_id: str = "vcan-0") -> None:
        super().__init__()
        self.channel_id = channel_id
        self._bus: can.BusABC | None = None
        self._start_wall = time.time()
        self._io_lock = threading.Lock()

    # ------------------------------------------------------------ time

    def now_us(self) -> int:
        return round((time.time() - self._start_wall) * 1_000_000)

    # ------------------------------------------------------------ hooks

    def _do_open(self, config: CanConfig) -> None:
        self._bus = can.Bus(
            interface="virtual",
            channel=CHANNEL_PREFIX + self.channel_id,
            receive_own_messages=True,
        )

    def _do_start(self) -> None:
        self._discard_pending()
        self._start_wall = time.time()

    def _do_stop(self) -> None:
        pass  # frames that arrive while stopped are dropped by _do_read_events

    def _do_close(self) -> None:
        with self._io_lock:
            bus, self._bus = self._bus, None
        if bus is not None:
            bus.shutdown()

    def _do_send(self, tx: CanTx) -> None:
        message = can.Message(
            arbitration_id=tx.can_id,
            data=tx.data,
            is_extended_id=tx.extended,
            is_fd=tx.fd,
            bitrate_switch=tx.brs,
            is_remote_frame=tx.remote,
        )
        with self._io_lock:
            if self._bus is None:
                raise BusError(f"{self.channel_id}: bus is closed")
            self._bus.send(message)

    def _do_read_events(self, timeout_s: float) -> list[CanEvent]:
        if self.state is not BusState.RUNNING:
            self._discard_pending()
            return []
        events: list[CanEvent] = []
        wait = max(timeout_s, 0.0)
        while True:
            bus = self._bus
            if bus is None:
                break
            try:
                # no lock while waiting: a sender (cyclic thread) must never queue behind it
                message = bus.recv(wait)
            except can.CanOperationError:
                if self._bus is None:
                    break  # closed while waiting
                raise
            if message is None:
                break
            events.append(self._to_event(message))
            wait = 0.0  # only the first frame is waited for
        return events

    # ------------------------------------------------------------ helpers

    def _discard_pending(self) -> None:
        with self._io_lock:
            if self._bus is None:
                return
            while self._bus.recv(0) is not None:
                pass

    def _to_event(self, message: can.Message) -> CanEvent:
        t_us = max(0, round((message.timestamp - self._start_wall) * 1_000_000))
        direction = Direction.RX if message.is_rx else Direction.TX
        if message.is_error_frame:
            return CanEvent(t_us, CanEventKind.ERROR_FRAME, direction=direction)
        return CanEvent(
            t_us,
            CanEventKind.FRAME,
            can_id=message.arbitration_id,
            extended=message.is_extended_id,
            remote=message.is_remote_frame,
            fd=message.is_fd,
            brs=message.bitrate_switch,
            esi=message.error_state_indicator,
            data=b"" if message.is_remote_frame else bytes(message.data),
            direction=direction,
        )
