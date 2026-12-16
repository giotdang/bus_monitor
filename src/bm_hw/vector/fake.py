"""FakeXlApi: a software stand-in for vxlapi64.dll, for tests and development without hardware.

It follows the documented behaviour of the XL API closely enough to exercise
:class:`VectorXlBus`: a master port answers ``lin_send_request`` with a LIN_MSG event
when a response is registered (its own via ``lin_set_slave`` or an external one from
:meth:`add_external_slave`) and a LIN_NOANS event otherwise. It also records every call
so tests can check what the bus layer asked the driver to do.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

from bm_core.protocol import checksum
from bm_core.types import ChecksumModel
from bm_hw.vector import xlapi as xl
from bm_hw.vector.xlapi import XlChannelInfo, XlError, XlEvent

VN1611_HW_TYPE = 63


@dataclass(slots=True)
class _Slave:
    data: bytes
    dlc: int
    checksum: int  # XL_LIN_CALC_CHECKSUM* flag or an explicit value
    on: bool = True


class FakeXlApi:
    def __init__(self, channels: list[XlChannelInfo] | None = None) -> None:
        self._channels = channels if channels is not None else [default_vn1611_channel()]
        self.calls: list[tuple[object, ...]] = []
        self.driver_open = False
        self.driver_refs = 0  # xlOpenDriver / xlCloseDriver are reference counted
        self.port: int | None = None
        #: init access xlOpenPort grants; None = all asked for, 0 = another app has it
        self.grant: int | None = None
        self.activated = False
        self.mode = 0
        self.baudrate = 0
        self.version = 0
        self.dlc_table: list[int] = []
        self.checksum_table: list[int] = []
        self.fail_on: dict[str, int] = {}  # function name -> status to return
        self._own: dict[int, _Slave] = {}
        self._external: dict[int, _Slave] = {}
        self._events: deque[XlEvent] = deque()
        self._cond = threading.Condition()
        self.device_time_ns = 0

    # ----- test helpers
    def add_external_slave(self, frame_id: int, data: bytes, *, enhanced: bool = True) -> None:
        flag = xl.XL_LIN_CALC_CHECKSUM_ENHANCED if enhanced else xl.XL_LIN_CALC_CHECKSUM
        self._external[frame_id] = _Slave(bytes(data), len(data), flag)

    def push_event(self, event: XlEvent) -> None:
        with self._cond:
            self._events.append(event)
            self._cond.notify_all()

    def calls_named(self, name: str) -> list[tuple[object, ...]]:
        return [c for c in self.calls if c[0] == name]

    def _record(self, name: str, *args: object) -> None:
        self.calls.append((name, *args))
        status = self.fail_on.get(name)
        if status:
            raise XlError(status, name, "injected failure")

    # ----- XlApi
    def open_driver(self) -> None:
        self._record("open_driver")
        self.driver_open = True
        self.driver_refs += 1

    def close_driver(self) -> None:
        self._record("close_driver")
        self.driver_refs = max(0, self.driver_refs - 1)
        self.driver_open = self.driver_refs > 0

    def channels(self) -> list[XlChannelInfo]:
        self._record("channels")
        return list(self._channels)

    def open_port(self, app_name: str, access_mask: int, rx_queue_size: int) -> tuple[int, int]:
        self._record("open_port", app_name, access_mask, rx_queue_size)
        if self.port is not None:
            raise XlError(112, "xlOpenPort", "invalid access")
        self.port = 1
        return 1, access_mask if self.grant is None else self.grant

    def close_port(self, port: int) -> None:
        self._record("close_port", port)
        self.port = None
        self.activated = False  # closing a port takes its channels off the bus

    def lin_set_channel_params(
        self, port: int, mask: int, mode: int, baudrate: int, version: int
    ) -> None:
        self._record("lin_set_channel_params", mode, baudrate, version)
        if self.activated:
            raise XlError(116, "xlLinSetChannelParams", "channel is online")
        self.mode, self.baudrate, self.version = mode, baudrate, version

    def lin_set_dlc(self, port: int, mask: int, dlc: list[int]) -> None:
        self._record("lin_set_dlc", tuple(dlc))
        self.dlc_table = list(dlc)

    def lin_set_checksum(self, port: int, mask: int, checksum: list[int]) -> None:
        self._record("lin_set_checksum", tuple(checksum))
        self.checksum_table = list(checksum)

    def lin_set_slave(
        self, port: int, mask: int, frame_id: int, data: bytes, dlc: int, checksum: int
    ) -> None:
        self._record("lin_set_slave", frame_id, bytes(data), dlc, checksum)
        if frame_id >= xl.CONFIGURABLE_IDS:
            raise XlError(101, "xlLinSetSlave", "wrong parameter")
        self._own[frame_id] = _Slave(bytes(data)[:dlc], dlc, checksum)

    def lin_switch_slave(self, port: int, mask: int, frame_id: int, on: bool) -> None:
        self._record("lin_switch_slave", frame_id, on)
        if frame_id not in self._own:
            raise XlError(101, "xlLinSwitchSlave", "id not registered")
        self._own[frame_id].on = on

    def lin_send_request(self, port: int, mask: int, frame_id: int) -> None:
        self._record("lin_send_request", frame_id)
        if not self.activated:
            raise XlError(113, "xlLinSendRequest", "port is offline")
        if self.mode != xl.XL_LIN_MASTER:
            raise XlError(101, "xlLinSendRequest", "not a master")
        self.inject_header(frame_id)

    def inject_header(self, frame_id: int) -> None:
        """A header on the bus (from this master or, for slave tests, an external master)."""
        own = self._own.get(frame_id)
        external = self._external.get(frame_id)
        slave, tx = (
            (own, True)
            if own is not None and own.on
            else (external, False)
            if external
            else (None, False)
        )
        self.device_time_ns += 1_000_000
        if slave is None:
            self.push_event(XlEvent(xl.LIN_NOANS, self.device_time_ns, 0, frame_id))
            return
        enhanced = slave.checksum != xl.XL_LIN_CALC_CHECKSUM
        crc = _crc(frame_id, slave.data, enhanced=enhanced)
        flags = xl.XL_LIN_MSGFLAG_TX if tx else 0
        self.push_event(
            XlEvent(xl.LIN_MSG, self.device_time_ns, 0, frame_id, slave.dlc, flags, slave.data, crc)
        )

    def lin_wake_up(self, port: int, mask: int) -> None:
        self._record("lin_wake_up")
        self.push_event(XlEvent(xl.LIN_WAKEUP, self.device_time_ns, 0, flag=1))

    def activate_channel(self, port: int, mask: int, reset_clock: bool) -> None:
        self._record("activate_channel", reset_clock)
        self.activated = True
        if reset_clock:
            self.device_time_ns = 0

    def get_sync_time(self, port: int) -> int:
        self._record("get_sync_time")
        return self.device_time_ns

    def deactivate_channel(self, port: int, mask: int) -> None:
        self._record("deactivate_channel")
        self.activated = False

    def set_notification(self, port: int) -> int:
        self._record("set_notification")
        return 1

    def wait_for_events(self, handle: int, timeout_ms: int) -> bool:
        with self._cond:
            if not self._events:
                self._cond.wait(timeout_ms / 1000)
            return bool(self._events)

    def receive(self, port: int, max_events: int) -> list[XlEvent]:
        with self._cond:
            out: list[XlEvent] = []
            while self._events and len(out) < max_events:
                out.append(self._events.popleft())
            return out

    def flush_receive_queue(self, port: int) -> None:
        self._record("flush_receive_queue")
        with self._cond:
            self._events.clear()


def default_vn1611_channel() -> XlChannelInfo:
    return XlChannelInfo(
        index=1, mask=0x2, hw_type=VN1611_HW_TYPE, hw_index=0, hw_channel=1,
        name="VN1611 LIN/K-Line 1", serial=123456, lin_capable=True, on_bus=False,
    )  # fmt: skip


def _crc(frame_id: int, data: bytes, *, enhanced: bool) -> int:
    model = ChecksumModel.ENHANCED if enhanced else ChecksumModel.CLASSIC
    return checksum(data, model, frame_id)
