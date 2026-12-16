"""Thin ctypes layer over Vector's ``vxlapi64.dll`` (XL Driver Library), LIN subset only.

Struct layouts and the generic functions (driver, port, channel, receive) follow
``vxlapi.h`` as reproduced by python-can's ``xlclass.py`` / ``xldriver.py``. The
LIN function prototypes (``xlLin*``) are taken from Vector's "XL Driver Library -
Description" as remembered; they could not be compared with the header here, so
everything that depends on them is marked "verify on hardware" in the docs and the
real-hardware tests (``-m hil``).

Nothing in this module loads the DLL at import time: :func:`load_xlapi` does, and
fails with :class:`XlNotAvailableError` where the library is missing (Linux, or
Windows without the Vector driver). All upper layers talk to the :class:`XlApi`
protocol, so they are tested against ``FakeXlApi`` without hardware.
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass, field
from typing import Protocol

# ---------------------------------------------------------------- constants

XL_INTERFACE_VERSION_V3 = 3
XL_BUS_TYPE_LIN = 0x00000002
XL_BUS_COMPATIBLE_LIN = 0x00000002
XL_BUS_COMPATIBLE_CAN = 0x00000001
XL_CHANNEL_FLAG_CANFD_ISO_SUPPORT = 0x80000000
XL_ACTIVATE_NONE = 0
XL_ACTIVATE_RESET_CLOCK = 8
XL_INVALID_PORTHANDLE = -1
XLEVENT_SIZE = 48
XL_CONFIG_MAX_CHANNELS = 64

XL_LIN_MASTER = 1
XL_LIN_SLAVE = 2
XL_LIN_VERSION_1_3 = 0x01
XL_LIN_VERSION_2_0 = 0x02
XL_LIN_VERSION_2_1 = 0x03
XL_LIN_CALC_CHECKSUM = 0x100  # classic checksum computed by the hardware
XL_LIN_CALC_CHECKSUM_ENHANCED = 0x200
XL_LIN_CHECKSUM_CLASSIC = 0x00
XL_LIN_CHECKSUM_ENHANCED = 0x01
XL_LIN_CHECKSUM_UNDEFINED = 0xFF
XL_LIN_UNDEFINED_DLC = 0xFF
XL_LIN_SLAVE_ON = 0xFF
XL_LIN_SLAVE_OFF = 0x00
XL_LIN_MSGFLAG_TX = 0x40  # XL_CAN_MSG_FLAG_TX_COMPLETED
XL_LIN_MSGFLAG_CRCERROR = 0x81

# event tags
LIN_MSG = 0x0014
LIN_ERRMSG = 0x0015
LIN_SYNCERR = 0x0016
LIN_NOANS = 0x0017
LIN_WAKEUP = 0x0018
LIN_SLEEP = 0x0019
LIN_CRCINFO = 0x001A

XL_SUCCESS = 0
XL_ERR_QUEUE_IS_EMPTY = 10
XL_ERR_QUEUE_OVERRUN = 216

#: xlLinSetDLC / xlLinSetChecksum configure the ids below this value (diagnostic ids 0x3C..0x3F
#: are fixed by the driver; xlLinSetSlave refuses 0x3C).
CONFIGURABLE_IDS = 60


class XlError(RuntimeError):
    """A vxlapi call returned an error status."""

    def __init__(self, status: int, function: str, text: str = "") -> None:
        self.status = status
        self.function = function
        super().__init__(f"{function} failed: {text or 'status'} ({status})")


class XlNotAvailableError(XlError):
    """The XL library is not installed on this machine."""

    def __init__(self, message: str) -> None:
        RuntimeError.__init__(self, message)
        self.status = -1
        self.function = "load"


# ---------------------------------------------------------------- ctypes structures

XLaccess = ctypes.c_int64
XLstatus = ctypes.c_short
XLportHandle = ctypes.c_int32  # `long` is 32 bit on Windows
XLhandle = ctypes.c_void_p


class XLlinStatPar(ctypes.Structure):
    _fields_ = [
        ("LINMode", ctypes.c_uint),
        ("baudrate", ctypes.c_int),
        ("LINVersion", ctypes.c_uint),
        ("reserved", ctypes.c_uint),
    ]


class s_xl_lin_msg(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_ubyte),
        ("dlc", ctypes.c_ubyte),
        ("flags", ctypes.c_ushort),
        ("data", ctypes.c_ubyte * 8),
        ("crc", ctypes.c_ubyte),
    ]


class s_xl_lin_no_ans(ctypes.Structure):
    _fields_ = [("id", ctypes.c_ubyte)]


class s_xl_lin_sleep(ctypes.Structure):
    _fields_ = [("flag", ctypes.c_ubyte)]


class s_xl_lin_wake_up(ctypes.Structure):
    _fields_ = [
        ("flag", ctypes.c_ubyte),
        ("unused", ctypes.c_ubyte * 3),
        ("startOffs", ctypes.c_uint),
    ]


class s_xl_lin_crc_info(ctypes.Structure):
    _fields_ = [("id", ctypes.c_ubyte), ("flags", ctypes.c_ubyte)]


class s_xl_lin_msg_api(ctypes.Union):
    _fields_ = [
        ("linMsg", s_xl_lin_msg),
        ("linNoAns", s_xl_lin_no_ans),
        ("linWakeUp", s_xl_lin_wake_up),
        ("linSleep", s_xl_lin_sleep),
        ("linCRCinfo", s_xl_lin_crc_info),
        ("raw", ctypes.c_ubyte * 32),  # the tagData union is 32 bytes wide in XLevent
    ]


class XLevent(ctypes.Structure):
    _fields_ = [
        ("tag", ctypes.c_ubyte),
        ("chanIndex", ctypes.c_ubyte),
        ("transId", ctypes.c_ushort),
        ("portHandle", ctypes.c_ushort),
        ("flags", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte),
        ("timeStamp", ctypes.c_uint64),
        ("tagData", s_xl_lin_msg_api),
    ]


class XLbusParams(ctypes.Structure):
    _fields_ = [("busType", ctypes.c_uint), ("data", ctypes.c_ubyte * 28)]


class XLchannelConfig(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("name", ctypes.c_char * 32),
        ("hwType", ctypes.c_ubyte),
        ("hwIndex", ctypes.c_ubyte),
        ("hwChannel", ctypes.c_ubyte),
        ("transceiverType", ctypes.c_ushort),
        ("transceiverState", ctypes.c_ushort),
        ("configError", ctypes.c_ushort),
        ("channelIndex", ctypes.c_ubyte),
        ("channelMask", ctypes.c_uint64),
        ("channelCapabilities", ctypes.c_uint),
        ("channelBusCapabilities", ctypes.c_uint),
        ("isOnBus", ctypes.c_ubyte),
        ("connectedBusType", ctypes.c_uint),
        ("busParams", XLbusParams),
        ("_doNotUse", ctypes.c_uint),
        ("driverVersion", ctypes.c_uint),
        ("interfaceVersion", ctypes.c_uint),
        ("raw_data", ctypes.c_uint * 10),
        ("serialNumber", ctypes.c_uint),
        ("articleNumber", ctypes.c_uint),
        ("transceiverName", ctypes.c_char * 32),
        ("specialCabFlags", ctypes.c_uint),
        ("dominantTimeout", ctypes.c_uint),
        ("dominantRecessiveDelay", ctypes.c_ubyte),
        ("recessiveDominantDelay", ctypes.c_ubyte),
        ("connectionInfo", ctypes.c_ubyte),
        ("currentlyAvailableTimestamps", ctypes.c_ubyte),
        ("minimalSupplyVoltage", ctypes.c_ushort),
        ("maximalSupplyVoltage", ctypes.c_ushort),
        ("maximalBaudrate", ctypes.c_uint),
        ("fpgaCoreCapabilities", ctypes.c_ubyte),
        ("specialDeviceStatus", ctypes.c_ubyte),
        ("channelBusActiveCapabilities", ctypes.c_ushort),
        ("breakOffset", ctypes.c_ushort),
        ("delimiterOffset", ctypes.c_ushort),
        ("reserved", ctypes.c_uint * 3),
    ]


class XLdriverConfig(ctypes.Structure):
    _fields_ = [
        ("dllVersion", ctypes.c_uint),
        ("channelCount", ctypes.c_uint),
        ("reserved", ctypes.c_uint * 10),
        ("channel", XLchannelConfig * XL_CONFIG_MAX_CHANNELS),
    ]


# ---------------------------------------------------------------- plain Python views


@dataclass(frozen=True, slots=True)
class XlChannelInfo:
    """One channel of the driver configuration, reduced to what the app needs."""

    index: int
    mask: int
    hw_type: int
    hw_index: int
    hw_channel: int
    name: str
    serial: int
    lin_capable: bool
    on_bus: bool  # another application has the channel active
    can_capable: bool = False
    fd_capable: bool = False  # CAN FD (ISO)

    @property
    def channel_id(self) -> str:
        """Stable across re-enumeration: hardware type, hardware index, channel on the device."""
        return f"{self.hw_type}:{self.hw_index}:{self.hw_channel}"


@dataclass(frozen=True, slots=True)
class XlEvent:
    """A received LIN event with the union already unpacked."""

    tag: int
    t_ns: int  # hardware timestamp, nanoseconds
    event_flags: int  # XLevent.flags
    frame_id: int = 0
    dlc: int = 0
    msg_flags: int = 0
    data: bytes = b""
    crc: int = 0
    flag: int = 0  # wake-up / sleep flag
    extra: dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------- API protocol


class XlApi(Protocol):
    """What :class:`VectorXlBus` needs from the XL library (real or fake)."""

    def open_driver(self) -> None: ...
    def close_driver(self) -> None: ...
    def channels(self) -> list[XlChannelInfo]: ...
    def open_port(self, app_name: str, access_mask: int, rx_queue_size: int) -> tuple[int, int]:
        """Returns ``(port_handle, permission_mask)``."""
        ...

    def close_port(self, port: int) -> None: ...
    def lin_set_channel_params(
        self, port: int, mask: int, mode: int, baudrate: int, version: int
    ) -> None: ...
    def lin_set_dlc(self, port: int, mask: int, dlc: list[int]) -> None: ...
    def lin_set_checksum(self, port: int, mask: int, checksum: list[int]) -> None: ...
    def lin_set_slave(
        self, port: int, mask: int, frame_id: int, data: bytes, dlc: int, checksum: int
    ) -> None: ...
    def lin_switch_slave(self, port: int, mask: int, frame_id: int, on: bool) -> None: ...
    def lin_send_request(self, port: int, mask: int, frame_id: int) -> None: ...
    def lin_wake_up(self, port: int, mask: int) -> None: ...
    def activate_channel(self, port: int, mask: int, reset_clock: bool) -> None: ...
    def get_sync_time(self, port: int) -> int:
        """The device clock now (ns), the base of event timestamps."""
        ...

    def deactivate_channel(self, port: int, mask: int) -> None: ...
    def set_notification(self, port: int) -> int:
        """Register a wake-up event for received data; returns an opaque handle."""
        ...

    def wait_for_events(self, handle: int, timeout_ms: int) -> bool: ...
    def receive(self, port: int, max_events: int) -> list[XlEvent]: ...
    def flush_receive_queue(self, port: int) -> None: ...


# ---------------------------------------------------------------- the real thing


class RealXlApi:
    """Calls into vxlapi64.dll. Only constructed on Windows with the Vector driver installed."""

    def __init__(self, dll: ctypes.CDLL) -> None:
        self._dll = dll
        self._kernel32: ctypes.CDLL | None = None
        self._declare()

    # ----- prototypes
    def _declare(self) -> None:
        d = self._dll
        port = XLportHandle
        spec: dict[str, list[object]] = {
            "xlGetErrorString": [XLstatus],
            "xlOpenDriver": [],
            "xlCloseDriver": [],
            "xlGetDriverConfig": [ctypes.POINTER(XLdriverConfig)],
            "xlOpenPort": [
                ctypes.POINTER(port),
                ctypes.c_char_p,
                XLaccess,
                ctypes.POINTER(XLaccess),
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_uint,
            ],
            "xlClosePort": [port],
            "xlActivateChannel": [port, XLaccess, ctypes.c_uint, ctypes.c_uint],
            "xlDeactivateChannel": [port, XLaccess],
            "xlSetNotification": [port, ctypes.POINTER(XLhandle), ctypes.c_int],
            "xlReceive": [port, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(XLevent)],
            "xlFlushReceiveQueue": [port],
            "xlGetSyncTime": [port, ctypes.POINTER(ctypes.c_uint64)],
            # LIN: prototypes from Vector's documentation, verify on hardware
            "xlLinSetChannelParams": [port, XLaccess, XLlinStatPar],
            "xlLinSetDLC": [port, XLaccess, ctypes.POINTER(ctypes.c_ubyte)],
            "xlLinSetChecksum": [port, XLaccess, ctypes.POINTER(ctypes.c_ubyte)],
            "xlLinSetSlave": [
                port,
                XLaccess,
                ctypes.c_ubyte,
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_ubyte,
                ctypes.c_ushort,
            ],
            "xlLinSwitchSlave": [port, XLaccess, ctypes.c_ubyte, ctypes.c_ubyte],
            "xlLinSendRequest": [port, XLaccess, ctypes.c_ubyte, ctypes.c_uint],
            "xlLinWakeUp": [port, XLaccess],
        }
        for name, argtypes in spec.items():
            function = getattr(d, name)
            function.argtypes = argtypes
            function.restype = ctypes.c_char_p if name == "xlGetErrorString" else XLstatus

    def _check(self, status: int, function: str) -> int:
        if status > 0 and status != XL_ERR_QUEUE_IS_EMPTY:
            text = ""
            try:
                raw = self._dll.xlGetErrorString(status)
                text = raw.decode("ascii", "replace") if raw else ""
            except Exception:
                pass
            raise XlError(status, function, text)
        return status

    # ----- driver
    def open_driver(self) -> None:
        self._check(self._dll.xlOpenDriver(), "xlOpenDriver")

    def close_driver(self) -> None:
        self._check(self._dll.xlCloseDriver(), "xlCloseDriver")

    def channels(self) -> list[XlChannelInfo]:
        config = XLdriverConfig()
        self._check(self._dll.xlGetDriverConfig(ctypes.byref(config)), "xlGetDriverConfig")
        result: list[XlChannelInfo] = []
        for i in range(min(config.channelCount, XL_CONFIG_MAX_CHANNELS)):
            ch = config.channel[i]
            result.append(
                XlChannelInfo(
                    index=ch.channelIndex,
                    mask=ch.channelMask,
                    hw_type=ch.hwType,
                    hw_index=ch.hwIndex,
                    hw_channel=ch.hwChannel,
                    name=ch.name.decode("ascii", "replace"),
                    serial=ch.serialNumber,
                    lin_capable=bool(ch.channelBusCapabilities & XL_BUS_COMPATIBLE_LIN),
                    on_bus=bool(ch.isOnBus),
                    can_capable=bool(ch.channelBusCapabilities & XL_BUS_COMPATIBLE_CAN),
                    fd_capable=bool(ch.channelCapabilities & XL_CHANNEL_FLAG_CANFD_ISO_SUPPORT),
                )
            )
        return result

    # ----- port
    def open_port(self, app_name: str, access_mask: int, rx_queue_size: int) -> tuple[int, int]:
        handle = XLportHandle(XL_INVALID_PORTHANDLE)
        permission = XLaccess(access_mask)
        self._check(
            self._dll.xlOpenPort(
                ctypes.byref(handle),
                app_name.encode("ascii", "replace"),
                access_mask,
                ctypes.byref(permission),
                rx_queue_size,
                XL_INTERFACE_VERSION_V3,
                XL_BUS_TYPE_LIN,
            ),
            "xlOpenPort",
        )
        return handle.value, permission.value

    def close_port(self, port: int) -> None:
        self._check(self._dll.xlClosePort(port), "xlClosePort")

    # ----- LIN configuration
    def lin_set_channel_params(
        self, port: int, mask: int, mode: int, baudrate: int, version: int
    ) -> None:
        params = XLlinStatPar(mode, baudrate, version, 0)
        self._check(self._dll.xlLinSetChannelParams(port, mask, params), "xlLinSetChannelParams")

    @staticmethod
    def _table(values: list[int]) -> ctypes.Array[ctypes.c_ubyte]:
        # 64 entries so a driver that reads more than the documented 60 stays in bounds
        padded = (list(values) + [0xFF] * 64)[:64]
        return (ctypes.c_ubyte * 64)(*padded)

    def lin_set_dlc(self, port: int, mask: int, dlc: list[int]) -> None:
        self._check(self._dll.xlLinSetDLC(port, mask, self._table(dlc)), "xlLinSetDLC")

    def lin_set_checksum(self, port: int, mask: int, checksum: list[int]) -> None:
        self._check(
            self._dll.xlLinSetChecksum(port, mask, self._table(checksum)), "xlLinSetChecksum"
        )

    def lin_set_slave(
        self, port: int, mask: int, frame_id: int, data: bytes, dlc: int, checksum: int
    ) -> None:
        buffer = (ctypes.c_ubyte * 8)(*(bytes(data) + bytes(8))[:8])
        self._check(
            self._dll.xlLinSetSlave(port, mask, frame_id, buffer, dlc, checksum), "xlLinSetSlave"
        )

    def lin_switch_slave(self, port: int, mask: int, frame_id: int, on: bool) -> None:
        mode = XL_LIN_SLAVE_ON if on else XL_LIN_SLAVE_OFF
        self._check(self._dll.xlLinSwitchSlave(port, mask, frame_id, mode), "xlLinSwitchSlave")

    # ----- LIN traffic
    def lin_send_request(self, port: int, mask: int, frame_id: int) -> None:
        self._check(self._dll.xlLinSendRequest(port, mask, frame_id, 0), "xlLinSendRequest")

    def lin_wake_up(self, port: int, mask: int) -> None:
        self._check(self._dll.xlLinWakeUp(port, mask), "xlLinWakeUp")

    # ----- channel
    def activate_channel(self, port: int, mask: int, reset_clock: bool) -> None:
        flags = XL_ACTIVATE_RESET_CLOCK if reset_clock else XL_ACTIVATE_NONE
        self._check(
            self._dll.xlActivateChannel(port, mask, XL_BUS_TYPE_LIN, flags), "xlActivateChannel"
        )

    def deactivate_channel(self, port: int, mask: int) -> None:
        self._check(self._dll.xlDeactivateChannel(port, mask), "xlDeactivateChannel")

    def get_sync_time(self, port: int) -> int:
        value = ctypes.c_uint64()
        self._check(self._dll.xlGetSyncTime(port, ctypes.byref(value)), "xlGetSyncTime")
        return int(value.value)

    # ----- receiving
    def set_notification(self, port: int) -> int:
        k32 = self._windows_kernel32()
        k32.CreateEventW.restype = ctypes.c_void_p
        event = k32.CreateEventW(None, False, False, None)
        if not event:
            raise XlError(-1, "CreateEventW", "cannot create an event object")
        handle = XLhandle(event)
        self._check(self._dll.xlSetNotification(port, ctypes.byref(handle), 1), "xlSetNotification")
        return int(event)

    def wait_for_events(self, handle: int, timeout_ms: int) -> bool:
        k32 = self._windows_kernel32()
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        return bool(k32.WaitForSingleObject(handle, timeout_ms) == 0)  # WAIT_OBJECT_0

    def receive(self, port: int, max_events: int) -> list[XlEvent]:
        events: list[XlEvent] = []
        raw = XLevent()
        while len(events) < max_events:
            count = ctypes.c_uint(1)
            status = self._dll.xlReceive(port, ctypes.byref(count), ctypes.byref(raw))
            if status == XL_ERR_QUEUE_IS_EMPTY:
                break
            self._check(status, "xlReceive")
            events.append(_unpack(raw))
        return events

    def flush_receive_queue(self, port: int) -> None:
        self._check(self._dll.xlFlushReceiveQueue(port), "xlFlushReceiveQueue")

    def _windows_kernel32(self) -> ctypes.CDLL:
        if self._kernel32 is None:
            if sys.platform != "win32":
                raise XlNotAvailableError("event objects exist only on Windows")
            self._kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined,unused-ignore]
        return self._kernel32


def _unpack(raw: XLevent) -> XlEvent:
    tag = int(raw.tag)
    t_ns = int(raw.timeStamp)
    data = raw.tagData
    if tag == LIN_MSG:
        m = data.linMsg
        dlc = min(int(m.dlc), 8)
        return XlEvent(
            tag,
            t_ns,
            int(raw.flags),
            int(m.id) & 0x3F,
            dlc,
            int(m.flags),
            bytes(m.data[:dlc]),
            int(m.crc),
        )
    if tag in (LIN_NOANS, LIN_SYNCERR, LIN_ERRMSG):
        return XlEvent(tag, t_ns, int(raw.flags), int(data.linNoAns.id) & 0x3F)
    if tag == LIN_WAKEUP:
        return XlEvent(tag, t_ns, int(raw.flags), flag=int(data.linWakeUp.flag))
    if tag == LIN_SLEEP:
        return XlEvent(tag, t_ns, int(raw.flags), flag=int(data.linSleep.flag))
    if tag == LIN_CRCINFO:
        info = data.linCRCinfo
        return XlEvent(tag, t_ns, int(raw.flags), int(info.id) & 0x3F, msg_flags=int(info.flags))
    return XlEvent(tag, t_ns, int(raw.flags))


def load_xlapi() -> RealXlApi:
    """Load ``vxlapi64.dll``. Raises :class:`XlNotAvailableError` when it is not there."""
    if sys.platform != "win32":
        raise XlNotAvailableError("the Vector XL library is only available on Windows")
    from ctypes.util import find_library

    name = "vxlapi64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "vxlapi"
    path = find_library(name)
    if path is None:
        raise XlNotAvailableError(
            f"{name}.dll not found: install the Vector Driver Setup (it provides the XL library)"
        )
    try:
        dll = ctypes.WinDLL(path)  # type: ignore[attr-defined,unused-ignore]
    except OSError as exc:
        raise XlNotAvailableError(f"cannot load {path}: {exc}") from exc
    return RealXlApi(dll)
