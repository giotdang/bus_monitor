"""VectorXlBus: a LinBus on a Vector interface (VN1611, VN1610, VN1630 ...) through the XL API.

Differences from the XL API that this class hides:

- The XL API has no schedule table; the PC (``Scheduler``) calls ``send_header``.
- Per-id data length and checksum model are configured once per port
  (``xlLinSetDLC`` / ``xlLinSetChecksum``) from the LDF, or from the LIN version when
  there is no LDF.
- A response is registered with ``xlLinSetSlave``; ``enable_response`` switches it with
  ``xlLinSwitchSlave``. The ids the app answers should be registered before ``start``.
- One application per LIN channel: opening a channel CANoe already uses fails. Whether
  the channel is free is decided by the init access ``xlOpenPort`` grants, not by the
  ``isOnBus`` flag of the driver config (that flag is only shown as a hint).
- Every opened bus is closed at interpreter exit (``atexit``), so the port and driver
  are released even when the GUI does not shut down cleanly. A process that is killed
  hard is cleaned up by the Vector driver itself.

Behaviour that could not be checked without a device is listed in ``docs`` of the
hardware test plan; the code keeps those spots small and isolated.
"""

from __future__ import annotations

import atexit
import contextlib
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any

from bm_core.bus import Bus, BusCapabilities, BusError, ChannelInfo, LinBus
from bm_core.ldf.model import LdfModel
from bm_core.network import BusKind
from bm_core.protocol import checksum_model_for
from bm_core.types import (
    ChecksumModel,
    Direction,
    EventKind,
    LinConfig,
    LinEvent,
    LinVersion,
    Role,
)
from bm_hw.vector import xlapi as xl
from bm_hw.vector.xlapi import XlApi, XlChannelInfo, XlError, XlEvent

APP_NAME = "LIN Monitor"
RX_QUEUE_SIZE = 4096
MAX_EVENTS_PER_READ = 1024

_ROLES = {Role.MASTER: xl.XL_LIN_MASTER, Role.SLAVE: xl.XL_LIN_SLAVE}
#: LIN 2.2 is not a separate version for the XL API; it behaves like 2.1.
_VERSIONS = {
    LinVersion.V1_3: xl.XL_LIN_VERSION_1_3,
    LinVersion.V2_0: xl.XL_LIN_VERSION_2_0,
    LinVersion.V2_1: xl.XL_LIN_VERSION_2_1,
    LinVersion.V2_2: xl.XL_LIN_VERSION_2_1,
}
_CHECKSUM_FLAG = {
    ChecksumModel.CLASSIC: xl.XL_LIN_CALC_CHECKSUM,
    ChecksumModel.ENHANCED: xl.XL_LIN_CALC_CHECKSUM_ENHANCED,
}


#: buses holding a port right now; closed at exit so the channel is never left claimed
_OPEN_BUSES: weakref.WeakSet[Bus[Any, Any]] = weakref.WeakSet()


def close_all_buses() -> None:
    """Release every Vector port this process still holds (registered with atexit)."""
    for bus in list(_OPEN_BUSES):
        with contextlib.suppress(Exception):
            bus.close()


atexit.register(close_all_buses)


def channel_infos(api: XlApi) -> list[ChannelInfo]:
    """LIN and CAN channels the driver knows, as the scan lists them."""
    result: list[ChannelInfo] = []
    api.open_driver()
    try:
        for ch in api.channels():
            if ch.lin_capable or ch.can_capable:
                result.append(_to_channel_info(ch))
    finally:
        api.close_driver()
    return result


def _to_channel_info(ch: XlChannelInfo) -> ChannelInfo:
    device = f"{ch.name} (S/N {ch.serial})" if ch.serial else ch.name
    kinds = set()
    if ch.lin_capable:
        kinds.add(BusKind.LIN)
    if ch.can_capable:
        kinds.add(BusKind.CAN)
    return ChannelInfo(
        backend="vector",
        channel_id=ch.channel_id,
        device=device,
        roles=(Role.MASTER, Role.SLAVE) if ch.lin_capable else (),
        active=ch.on_bus,
        capabilities=BusCapabilities(
            can_send_header=ch.lin_capable, can_respond=ch.lin_capable, is_live=True
        ),
        bus_kinds=frozenset(kinds),
        fd_capable=ch.can_capable and ch.fd_capable,
        device_key=f"S/N {ch.serial}" if ch.serial else f"hw {ch.hw_type}:{ch.hw_index}",
    )


class VectorXlBus(LinBus):
    capabilities = BusCapabilities(can_send_header=True, can_respond=True, is_live=True)

    def __init__(
        self,
        api: XlApi | Callable[[], XlApi],
        channel_id: str | None = None,
        ldf: LdfModel | None = None,
    ) -> None:
        """``api`` is an XlApi or a function that returns one (loaded on first use, so
        constructing a bus never needs the DLL)."""
        super().__init__()
        self._api_source = api
        self._api: XlApi | None = api if not callable(api) else None
        self._channel_id = channel_id
        self._ldf = ldf
        self._port = xl.XL_INVALID_PORTHANDLE
        self._mask = 0
        self._notify = 0
        self._driver_open = False
        self._activated = False
        self._start_ns = 0
        self._t_dev0 = 0  # device clock (ns) when this bus started
        self._lock = threading.RLock()

    # ------------------------------------------------------------ helpers

    @property
    def api(self) -> XlApi:
        if self._api is None:
            assert callable(self._api_source)
            self._api = self._api_source()
        return self._api

    def _wrap(self, error: XlError, what: str) -> BusError:
        return BusError(f"Vector: {what}: {error}")

    def _pick_channel(self) -> XlChannelInfo:
        lin = [c for c in self.api.channels() if c.lin_capable]
        if not lin:
            raise BusError("Vector: no LIN-capable channel found (is the VN1611 connected?)")
        if self._channel_id is None:
            return lin[0]
        for channel in lin:
            if channel.channel_id == self._channel_id:
                return channel
        raise BusError(f"Vector: channel {self._channel_id} not found")

    def _checksum_model(self, frame_id: int) -> ChecksumModel:
        if self._ldf is not None:
            return self._ldf.checksum_model(frame_id)
        return checksum_model_for(frame_id, self.config.version)

    def _tables(self) -> tuple[list[int], list[int]]:
        dlc: list[int] = []
        checks: list[int] = []
        for frame_id in range(xl.CONFIGURABLE_IDS):
            if self._ldf is not None and frame_id in self._ldf.frames:
                dlc.append(self._ldf.frames[frame_id].length)
            else:
                dlc.append(xl.XL_LIN_UNDEFINED_DLC)
            enhanced = self._checksum_model(frame_id) is ChecksumModel.ENHANCED
            checks.append(xl.XL_LIN_CHECKSUM_ENHANCED if enhanced else xl.XL_LIN_CHECKSUM_CLASSIC)
        return dlc, checks

    # ------------------------------------------------------------ LinBus hooks

    def _do_open(self, config: LinConfig) -> None:
        api = self.api
        try:
            api.open_driver()
            self._driver_open = True
            _OPEN_BUSES.add(self)
            channel = self._pick_channel()
            self._mask = channel.mask
            self._port, granted = api.open_port(APP_NAME, self._mask, RX_QUEUE_SIZE)
            if not granted & self._mask:
                raise BusError(
                    f"Vector: {channel.name} is in use by another application (close CANoe "
                    "or other tools that use this LIN channel, then connect again)"
                )
            api.lin_set_channel_params(
                self._port,
                self._mask,
                _ROLES[config.role],
                config.baudrate,
                _VERSIONS[config.version],
            )
            self._config = config  # tables below need the version
            dlc, checks = self._tables()
            api.lin_set_dlc(self._port, self._mask, dlc)
            api.lin_set_checksum(self._port, self._mask, checks)
            self._notify = api.set_notification(self._port)
        except XlError as exc:
            self._release()
            raise self._wrap(exc, "cannot open the channel") from exc
        except BusError:
            self._release()
            raise
        finally:
            self._config = None  # LinBus.open stores it once this hook returns

    def _release(self) -> None:
        """Deactivate, close the port and the driver; every step runs even if one fails."""
        _OPEN_BUSES.discard(self)
        api = self._api
        if api is None:
            return
        try:
            if self._activated and self._port != xl.XL_INVALID_PORTHANDLE:
                api.deactivate_channel(self._port, self._mask)
        except XlError:
            pass
        finally:
            self._activated = False
        try:
            if self._port != xl.XL_INVALID_PORTHANDLE:
                api.close_port(self._port)
        except XlError:
            pass
        finally:
            self._port = xl.XL_INVALID_PORTHANDLE
        try:
            if self._driver_open:
                api.close_driver()
        except XlError:
            pass
        finally:
            self._driver_open = False

    def _do_start(self) -> None:
        try:
            self.api.flush_receive_queue(self._port)
            # No clock reset: it would move the clock under the device's other ports
            # (CAN on the same VN1611). Read it just before activating so no event of
            # this run can be earlier than time zero. Drivers without xlGetSyncTime
            # fall back to resetting the clock, as before phase 3.
            try:
                self._t_dev0 = self.api.get_sync_time(self._port)
                reset = False
            except XlError:
                self._t_dev0, reset = 0, True
            self._start_ns = time.perf_counter_ns()  # same moment as _t_dev0
            self.api.activate_channel(self._port, self._mask, reset_clock=reset)
            self._activated = True
        except XlError as exc:
            raise self._wrap(exc, "cannot activate the channel") from exc

    def _do_stop(self) -> None:
        try:
            self.api.deactivate_channel(self._port, self._mask)
            self._activated = False
        except XlError as exc:
            raise self._wrap(exc, "cannot deactivate the channel") from exc

    def _do_close(self) -> None:
        self._release()

    def _do_send_header(self, frame_id: int) -> None:
        try:
            self.api.lin_send_request(self._port, self._mask, frame_id)
        except XlError as exc:
            raise self._wrap(exc, f"cannot send header 0x{frame_id:02X}") from exc

    def _do_set_response(self, frame_id: int, data: bytes, checksum: ChecksumModel | None) -> None:
        model = checksum if checksum is not None else self._checksum_model(frame_id)
        try:
            self.api.lin_set_slave(
                self._port, self._mask, frame_id, data, len(data), _CHECKSUM_FLAG[model]
            )
            self.api.lin_switch_slave(self._port, self._mask, frame_id, True)
        except XlError as exc:
            raise self._wrap(exc, f"cannot set the response of 0x{frame_id:02X}") from exc

    def _do_enable_response(self, frame_id: int, on: bool) -> None:
        try:
            self.api.lin_switch_slave(self._port, self._mask, frame_id, on)
        except XlError as exc:
            raise self._wrap(exc, f"cannot switch the response of 0x{frame_id:02X}") from exc

    def _do_send_sleep(self) -> None:
        raise BusError("Vector: go-to-sleep is not implemented yet (needs hardware verification)")

    def _do_send_wakeup(self) -> None:
        try:
            self.api.lin_wake_up(self._port, self._mask)
        except XlError as exc:
            raise self._wrap(exc, "cannot send a wake-up") from exc

    def _do_read_events(self, timeout_s: float) -> list[LinEvent]:
        api = self.api
        try:
            raw = api.receive(self._port, MAX_EVENTS_PER_READ)
            if not raw and timeout_s > 0:
                api.wait_for_events(self._notify, max(1, int(timeout_s * 1000)))
                raw = api.receive(self._port, MAX_EVENTS_PER_READ)
        except XlError as exc:
            raise self._wrap(exc, "cannot read events") from exc
        events: list[LinEvent] = []
        for item in raw:
            event = self._convert(item)
            if event is not None:
                events.append(event)
        return events

    def now_us(self) -> int:
        # PC clock since start, close to the device clock since _t_dev0
        return (time.perf_counter_ns() - self._start_ns) // 1000

    # ------------------------------------------------------------ event mapping

    def _convert(self, e: XlEvent) -> LinEvent | None:
        t_us = max(0, (e.t_ns - self._t_dev0) // 1000)
        if e.tag == xl.LIN_MSG:
            crc_error = (e.msg_flags & xl.XL_LIN_MSGFLAG_CRCERROR) == xl.XL_LIN_MSGFLAG_CRCERROR
            sent = bool(e.msg_flags & xl.XL_LIN_MSGFLAG_TX) and not crc_error
            return LinEvent(
                t_us=t_us,
                kind=EventKind.CHECKSUM_ERROR if crc_error else EventKind.FRAME,
                frame_id=e.frame_id,
                data=e.data,
                checksum=e.crc,
                checksum_model=self._checksum_model(e.frame_id),
                direction=Direction.TX if sent else Direction.RX,
                raw_flags=e.msg_flags,
            )
        if e.tag == xl.LIN_NOANS:
            return LinEvent(t_us, EventKind.NO_RESPONSE, e.frame_id, raw_flags=e.event_flags)
        if e.tag == xl.LIN_SYNCERR:
            return LinEvent(t_us, EventKind.SYNC_ERROR, e.frame_id, raw_flags=e.event_flags)
        if e.tag == xl.LIN_ERRMSG:
            return LinEvent(t_us, EventKind.BUS_ERROR, e.frame_id, raw_flags=e.event_flags)
        if e.tag == xl.LIN_WAKEUP:
            return LinEvent(t_us, EventKind.WAKEUP, raw_flags=e.flag)
        if e.tag == xl.LIN_SLEEP:
            return LinEvent(t_us, EventKind.SLEEP, raw_flags=e.flag)
        return None  # LIN_CRCINFO and unknown tags carry nothing the trace shows
