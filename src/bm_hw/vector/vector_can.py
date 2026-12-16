"""VectorCanBus: a CanBus on a Vector interface (VN1610, VN1611, VN1630 ...) via python-can.

python-can's ``VectorBus`` does the XL API work for CAN. This module adds the rules
the app keeps for every channel:

- One application per channel: python-can opens the port without failing when
  another application (CANoe) holds the init access; we check the access it was
  granted and refuse the channel (HW-14), releasing the port at once.
- Connect claims the channel but keeps it inactive; Start activates, Stop
  deactivates (the port stays ours), Disconnect deactivates and closes the port
  even when deactivating fails.
- Controller state changes (error active / passive, bus off) are asked for every
  500 ms while running and appear in the trace once per change.

The port is behind the small :class:`CanPort` protocol so the rules are tested
without a driver (``tests/hw/fake_can_port.py``); ``_VectorPort`` is the real one.
Spots only a device can confirm are listed in the hardware test plan (docs).
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import can
from can.interfaces.vector import VectorBus, xlclass, xldefine

from bm_core.bus import BusError, BusState
from bm_core.can import CanBus, CanConfig, CanTx, SendRejected
from bm_core.types import CanEvent, CanEventKind, Direction
from bm_hw.vector.bus import _OPEN_BUSES
from bm_hw.vector.xlapi import XlChannelInfo, load_xlapi

CHIP_STATE_PERIOD_S = 0.5
MAX_MESSAGES_PER_READ = 1024
_XL_ERR_QUEUE_IS_FULL = 11
_CLASSIC_CLOCK_HZ = 16_000_000
_FD_CLOCK_HZ = 80_000_000
_DEFAULT_SAMPLE_POINT = 0.8


class PortInUse(can.CanInitializationError):
    """The port opened without init access (another application holds the channel)."""


class CanPort(Protocol):
    """What VectorCanBus needs from an opened python-can Vector port."""

    @property
    def has_init_access(self) -> bool: ...

    def recv(self, timeout_s: float) -> can.Message | None: ...
    def send(self, msg: can.Message) -> None: ...
    def resync_clock(self) -> None:
        """Re-correlate message timestamps with ``time.time()`` (device clock drifts)."""
        ...

    def activate(self) -> None: ...
    def deactivate(self) -> None: ...
    def shutdown(self) -> None: ...
    def request_chip_state(self) -> None: ...

    def take_state_events(self) -> list[tuple[float, CanEventKind]]:
        """Controller state changes (and CAN FD error frames) seen since the last call,
        with python-can timestamps (seconds, same base as ``Message.timestamp``)."""
        ...


OpenPort = Callable[[int, CanConfig], CanPort]
ListChannels = Callable[[], list[XlChannelInfo]]


def list_xl_channels() -> list[XlChannelInfo]:
    """Every channel in the Vector driver configuration (needs the driver)."""
    api = load_xlapi()
    api.open_driver()
    try:
        return api.channels()
    finally:
        api.close_driver()


def _open_vector_port(index: int, config: CanConfig) -> CanPort:
    return _VectorPort(index, config)


class VectorCanBus(CanBus):
    def __init__(
        self,
        channel_id: str,
        *,
        open_port: OpenPort | None = None,
        channels: ListChannels | None = None,
    ) -> None:
        super().__init__()
        self.channel_id = channel_id
        self._open_port = open_port or _open_vector_port
        self._channels = channels or list_xl_channels
        self._port: CanPort | None = None
        self._name = channel_id
        self._start_wall = time.time()
        self._next_chip_request = 0.0
        self._chip_state = CanEventKind.ERROR_ACTIVE

    # ------------------------------------------------------------ time

    def now_us(self) -> int:
        return round((time.time() - self._start_wall) * 1_000_000)

    # ------------------------------------------------------------ hooks

    def _pick_channel(self) -> XlChannelInfo:
        try:
            found = self._channels()
        except Exception as exc:  # driver missing or failing
            raise BusError(f"Vector: cannot list channels: {exc}") from exc
        for channel in found:
            if channel.channel_id == self.channel_id:
                return channel
        raise BusError(f"Vector: channel {self.channel_id} not found")

    def _do_open(self, config: CanConfig) -> None:
        channel = self._pick_channel()
        self._name = channel.name
        in_use = BusError(
            f"Vector: {channel.name} is in use by another application (close CANoe "
            "or other tools that use this CAN channel, then connect again)"
        )
        try:
            port = self._open_port(channel.index, config)
        except PortInUse as exc:
            raise in_use from exc
        except can.CanError as exc:
            raise BusError(f"Vector: cannot open {channel.name}: {exc}") from exc
        try:
            if not port.has_init_access:
                raise in_use
            port.deactivate()  # python-can activates on open; Connect keeps it inactive
        except BaseException as exc:
            with contextlib.suppress(Exception):
                port.shutdown()
            if isinstance(exc, can.CanError):
                raise BusError(f"Vector: cannot open {channel.name}: {exc}") from exc
            raise
        self._port = port
        _OPEN_BUSES.add(self)

    def _do_start(self) -> None:
        port = self._require_port()
        try:
            port.take_state_events()  # forget what happened before this start
            # time zero before activating: the measurement's offset is read before
            # bus.start, and a frame arriving during activation must not go negative
            port.resync_clock()
            self._start_wall = time.time()
            port.activate()
        except can.CanError as exc:
            raise BusError(f"Vector: cannot activate {self._name}: {exc}") from exc
        self._next_chip_request = 0.0
        self._chip_state = CanEventKind.ERROR_ACTIVE

    def _do_stop(self) -> None:
        try:
            self._require_port().deactivate()
        except can.CanError as exc:
            raise BusError(f"Vector: cannot deactivate {self._name}: {exc}") from exc

    def _do_close(self) -> None:
        _OPEN_BUSES.discard(self)
        port, self._port = self._port, None
        if port is not None:
            with contextlib.suppress(Exception):
                port.deactivate()
            with contextlib.suppress(Exception):
                port.shutdown()

    def _do_send(self, tx: CanTx) -> None:
        message = can.Message(
            arbitration_id=tx.can_id,
            data=tx.data,
            is_extended_id=tx.extended,
            is_fd=tx.fd,
            bitrate_switch=tx.brs,
            is_remote_frame=tx.remote,
        )
        try:
            self._require_port().send(message)
        except can.CanError as exc:
            if getattr(exc, "error_code", None) == _XL_ERR_QUEUE_IS_FULL:
                raise SendRejected(
                    f"{self._name}: transmit queue is full (does any node acknowledge?)"
                ) from exc
            raise BusError(f"Vector: send failed on {self._name}: {exc}") from exc

    def _do_read_events(self, timeout_s: float) -> list[CanEvent]:
        port = self._port
        if port is None or self.state is not BusState.RUNNING:
            if timeout_s > 0:
                time.sleep(min(timeout_s, 0.05))
            return []
        events: list[CanEvent] = []
        try:
            now = time.monotonic()
            if now >= self._next_chip_request:
                self._next_chip_request = now + CHIP_STATE_PERIOD_S
                port.request_chip_state()
            wait = max(timeout_s, 0.0)
            for _ in range(MAX_MESSAGES_PER_READ):
                message = port.recv(wait)
                if message is None:
                    break
                events.append(self._to_event(message))
                wait = 0.0
            for stamp, kind in port.take_state_events():
                if kind is CanEventKind.ERROR_FRAME:
                    events.append(CanEvent(self._t_us(stamp), kind))
                elif kind is not self._chip_state:
                    self._chip_state = kind
                    events.append(CanEvent(self._t_us(stamp), kind))
        except can.CanError as exc:
            raise BusError(f"Vector: receive failed on {self._name}: {exc}") from exc
        events.sort(key=lambda e: e.t_us)
        return events

    # ------------------------------------------------------------ helpers

    def _require_port(self) -> CanPort:
        if self._port is None:
            raise BusError(f"Vector: {self._name} is not open")
        return self._port

    def _t_us(self, stamp: float) -> int:
        return max(0, round((stamp - self._start_wall) * 1_000_000))

    def _to_event(self, message: can.Message) -> CanEvent:
        t_us = self._t_us(message.timestamp)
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


# ---------------------------------------------------------------------- real port


def chip_state_kind(bus_status: int) -> CanEventKind | None:
    """XL ``busStatus`` bits -> event kind (warning alone is still error active)."""
    if bus_status & xldefine.XL_BusStatus.XL_CHIPSTAT_BUSOFF:
        return CanEventKind.BUS_OFF
    if bus_status & xldefine.XL_BusStatus.XL_CHIPSTAT_ERROR_PASSIVE:
        return CanEventKind.ERROR_PASSIVE
    if bus_status & (
        xldefine.XL_BusStatus.XL_CHIPSTAT_ERROR_ACTIVE
        | xldefine.XL_BusStatus.XL_CHIPSTAT_ERROR_WARNING
    ):
        return CanEventKind.ERROR_ACTIVE
    return None


def bit_timing(config: CanConfig) -> dict[str, Any]:
    """python-can timing arguments for a config (sample point default 80 %)."""
    if config.fd:
        sp = (config.sample_point or _DEFAULT_SAMPLE_POINT) * 100
        return {
            "timing": can.BitTimingFd.from_sample_point(
                f_clock=_FD_CLOCK_HZ,
                nom_bitrate=config.bitrate,
                nom_sample_point=sp,
                data_bitrate=config.data_bitrate or config.bitrate,
                data_sample_point=sp,
            )
        }
    if config.sample_point is not None:
        return {
            "timing": can.BitTiming.from_sample_point(
                f_clock=_CLASSIC_CLOCK_HZ,
                bitrate=config.bitrate,
                sample_point=config.sample_point * 100,
            )
        }
    return {"bitrate": config.bitrate}


class _VectorPort(VectorBus):  # pragma: no cover - needs the Vector driver (hil tests)
    def __init__(self, index: int, config: CanConfig) -> None:
        self._state_events: list[tuple[float, CanEventKind]] = []
        self._events_lock = threading.Lock()
        try:
            super().__init__(
                channel=index,
                channel_index=index,  # global index: no Vector Hardware Config entry needed
                app_name=None,
                receive_own_messages=True,
                listen_only=config.listen_only,
                **bit_timing(config),
            )
        except can.CanError as exc:
            # python-can raises after xlOpenPort (e.g. CANoe runs another bitrate) without
            # closing the port: close it here, and say "in use" when that is the cause.
            no_access = hasattr(self, "permission_mask") and not (
                self.permission_mask & getattr(self, "mask", 0)
            )
            if hasattr(self, "port_handle"):
                self._close_port()
            if no_access:
                raise PortInUse(str(exc)) from exc
            raise

    @property
    def has_init_access(self) -> bool:
        return bool(self.permission_mask & self.mask)

    def shutdown(self) -> None:
        """python-can's shutdown stops at the first failing XL call; close everything."""
        with contextlib.suppress(Exception):
            can.BusABC.shutdown(self)
        self._close_port()

    def _close_port(self) -> None:
        driver, port, mask = self.xldriver, self.port_handle, getattr(self, "mask", 0)
        with contextlib.suppress(Exception):
            driver.xlDeactivateChannel(port, mask)
        with contextlib.suppress(Exception):
            driver.xlClosePort(port)
        with contextlib.suppress(Exception):
            driver.xlCloseDriver()

    def resync_clock(self) -> None:
        offset = xlclass.XLuint64()
        try:
            try:
                self.xldriver.xlGetSyncTime(self.port_handle, offset)
            except can.CanError:
                self.xldriver.xlGetChannelTime(self.port_handle, self.mask, offset)
        except can.CanError:
            return  # keep the offset python-can computed at open
        self._time_offset = time.time() - offset.value * 1e-9

    def recv(self, timeout_s: float | None = None) -> can.Message | None:
        return super().recv(timeout_s)

    def activate(self) -> None:
        self.xldriver.xlActivateChannel(
            self.port_handle, self.mask, xldefine.XL_BusTypes.XL_BUS_TYPE_CAN, 0
        )

    def deactivate(self) -> None:
        self.xldriver.xlDeactivateChannel(self.port_handle, self.mask)

    def request_chip_state(self) -> None:
        self.xldriver.xlCanRequestChipState(self.port_handle, self.mask)

    def take_state_events(self) -> list[tuple[float, CanEventKind]]:
        with self._events_lock:
            events, self._state_events = self._state_events, []
        return events

    def _add_state(self, stamp_ns: int, kind: CanEventKind | None) -> None:
        if kind is not None:
            with self._events_lock:
                self._state_events.append((stamp_ns * 1e-9 + self._time_offset, kind))

    def handle_can_event(self, event: Any) -> None:
        if event.tag == xldefine.XL_EventTags.XL_CHIP_STATE:
            self._add_state(event.timeStamp, chip_state_kind(event.tagData.chipState.busStatus))

    def handle_canfd_event(self, event: Any) -> None:
        tag = event.tag
        if tag == xldefine.XL_CANFD_RX_EventTags.XL_CAN_EV_TAG_CHIP_STATE:
            status = event.tagData.canChipState.busStatus
            self._add_state(event.timeStamp, chip_state_kind(status))
        elif tag == xldefine.XL_CANFD_RX_EventTags.XL_CAN_EV_TAG_RX_ERROR:
            self._add_state(event.timeStamp, CanEventKind.ERROR_FRAME)
