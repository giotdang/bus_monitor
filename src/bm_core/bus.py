"""Bus abstractions every backend implements.

:class:`Bus` holds the life cycle every bus type shares (open, start, stop,
close, reading events); :class:`LinBus` adds LIN traffic. Public methods check
the bus state and arguments, then call the backend's ``_do_*`` hooks, so all
backends behave the same way on misuse. Methods may be called from different
threads (scheduler, GUI, dispatcher); backends must make their hooks thread-safe.

Time: ``now_us()`` and the ``t_us`` of every event count microseconds from the
bus's own ``start()``. A measurement with several buses adds each bus's start
offset to put them on one time base.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from bm_core.network import BusKind, ChannelRef
from bm_core.types import (
    MAX_DATA_LENGTH,
    ChecksumModel,
    LinConfig,
    LinEvent,
    Role,
    check_frame_id,
)


class BusError(RuntimeError):
    """Misuse of a bus or a failure reported by the backend."""


class BusState(Enum):
    CLOSED = 1
    OPEN = 2  # configured, channel not active
    RUNNING = 3


@dataclass(frozen=True, slots=True)
class BusCapabilities:
    can_send_header: bool = True  # False for replay
    can_respond: bool = True
    is_live: bool = True  # False when events come from a file


@dataclass(frozen=True, slots=True)
class ChannelInfo:
    """One LIN channel a backend found (result of a hardware scan)."""

    backend: str  # registry name, e.g. "vector", "simulated"
    channel_id: str  # backend-specific, stable enough to store in a project file
    device: str  # human readable, shown in the Connect dialog (English)
    roles: tuple[Role, ...] = (Role.MASTER, Role.SLAVE)
    in_use: bool = False  # claimed by another application; cannot be connected
    #: the driver reports the channel active on the bus. Only a hint: the channel may be
    #: free again by the time we connect, so connecting is allowed and the driver decides.
    active: bool = False
    capabilities: BusCapabilities = BusCapabilities()
    bus_kinds: frozenset[BusKind] = frozenset({BusKind.LIN})
    fd_capable: bool = False  # CAN channels only
    #: groups channels of one device in the GUI, e.g. "VN1611 #12345"
    device_key: str = ""

    @property
    def ref(self) -> ChannelRef:
        return ChannelRef(self.backend, self.channel_id)


class Bus[C, E](ABC):
    """Life cycle shared by every bus type. ``C`` is the open config, ``E`` the event type."""

    kind: ClassVar[BusKind]
    capabilities: BusCapabilities = BusCapabilities()

    def __init__(self) -> None:
        self._state = BusState.CLOSED
        self._config: C | None = None
        self._state_lock = threading.RLock()

    # ------------------------------------------------------------ state

    @property
    def state(self) -> BusState:
        return self._state

    @property
    def config(self) -> C:
        if self._config is None:
            raise BusError("bus is not open")
        return self._config

    def _require(self, *states: BusState) -> None:
        if self._state not in states:
            allowed = " or ".join(s.name for s in states)
            raise BusError(f"bus is {self._state.name}, needs {allowed}")

    def open(self, config: C) -> None:
        with self._state_lock:
            self._require(BusState.CLOSED)
            self._do_open(config)
            self._config = config
            self._state = BusState.OPEN

    def start(self) -> None:
        with self._state_lock:
            self._require(BusState.OPEN)
            self._do_start()
            self._state = BusState.RUNNING

    def stop(self) -> None:
        """Deactivate the channel so other tools can use it. No-op unless running."""
        with self._state_lock:
            if self._state is BusState.RUNNING:
                self._do_stop()
                self._state = BusState.OPEN

    def close(self) -> None:
        """Release the channel. The backend's close hook runs even when stopping fails,
        so a failing deactivate never leaves the hardware claimed."""
        with self._state_lock:
            try:
                self.stop()
            finally:
                try:
                    if self._state is not BusState.CLOSED:
                        self._do_close()
                finally:
                    self._state = BusState.CLOSED
                    self._config = None

    def __enter__(self) -> Bus[C, E]:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def read_events(self, timeout_s: float) -> list[E]:
        """Events received so far, waiting at most ``timeout_s`` for the first one."""
        if self._state is BusState.CLOSED:
            return []
        return self._do_read_events(timeout_s)

    @abstractmethod
    def now_us(self) -> int:
        """Current time on the same base as the events' ``t_us`` (µs since start)."""

    # ------------------------------------------------------------ backend hooks

    @abstractmethod
    def _do_open(self, config: C) -> None: ...

    @abstractmethod
    def _do_start(self) -> None: ...

    @abstractmethod
    def _do_stop(self) -> None: ...

    @abstractmethod
    def _do_close(self) -> None: ...

    @abstractmethod
    def _do_read_events(self, timeout_s: float) -> list[E]: ...


class LinBus(Bus[LinConfig, LinEvent]):
    kind = BusKind.LIN

    # ------------------------------------------------------------ traffic

    def send_header(self, frame_id: int) -> None:
        """Master only: transmit the header of ``frame_id``. Does not block."""
        check_frame_id(frame_id)
        self._require(BusState.RUNNING)
        if self.config.role is not Role.MASTER:
            raise BusError("only a master can send headers")
        if not self.capabilities.can_send_header:
            raise BusError("this backend cannot send headers")
        self._do_send_header(frame_id)

    def set_response(
        self, frame_id: int, data: bytes, checksum: ChecksumModel | None = None
    ) -> None:
        """Set the response this channel gives for ``frame_id`` and enable it.

        ``checksum`` None means the model the LIN version prescribes; passing the
        other model is how a checksum error is provoked on purpose (TX-07).
        """
        check_frame_id(frame_id)
        if not 1 <= len(data) <= MAX_DATA_LENGTH:
            raise ValueError(f"response must be 1..8 bytes, got {len(data)}")
        self._require(BusState.OPEN, BusState.RUNNING)
        if not self.capabilities.can_respond:
            raise BusError("this backend cannot send responses")
        self._do_set_response(frame_id, bytes(data), checksum)

    def enable_response(self, frame_id: int, on: bool) -> None:
        check_frame_id(frame_id)
        self._require(BusState.OPEN, BusState.RUNNING)
        self._do_enable_response(frame_id, on)

    def send_sleep(self) -> None:
        """Master only: go-to-sleep command (diagnostic frame 0x3C, 00 FF FF ...)."""
        self._require(BusState.RUNNING)
        if self.config.role is not Role.MASTER:
            raise BusError("only a master can send go-to-sleep")
        self._do_send_sleep()

    def send_wakeup(self) -> None:
        self._require(BusState.RUNNING)
        self._do_send_wakeup()

    # ------------------------------------------------------------ LIN hooks

    @abstractmethod
    def _do_send_header(self, frame_id: int) -> None: ...

    @abstractmethod
    def _do_set_response(
        self, frame_id: int, data: bytes, checksum: ChecksumModel | None
    ) -> None: ...

    @abstractmethod
    def _do_enable_response(self, frame_id: int, on: bool) -> None: ...

    @abstractmethod
    def _do_send_sleep(self) -> None: ...

    @abstractmethod
    def _do_send_wakeup(self) -> None: ...
