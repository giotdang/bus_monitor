"""A fake python-can port for VectorCanBus tests (records calls, queues messages)."""

from __future__ import annotations

import can

from bm_core.can import CanConfig
from bm_core.types import CanEventKind
from bm_hw.vector.xlapi import XlChannelInfo


def xl_channel(index: int, hw_channel: int, name: str) -> XlChannelInfo:
    return XlChannelInfo(
        index=index,
        mask=1 << index,
        hw_type=57,
        hw_index=0,
        hw_channel=hw_channel,
        name=name,
        serial=12345,
        lin_capable=False,
        on_bus=False,
    )


CHANNELS = [xl_channel(0, 0, "VN1610 Channel 1"), xl_channel(3, 1, "VN1610 Channel 2")]


class FakePort:
    def __init__(self, index: int, config: CanConfig, *, init_access: bool = True) -> None:
        self.index = index
        self.config = config
        self.has_init_access = init_access
        self.calls: list[str] = []
        self.inbox: list[can.Message] = []
        self.sent: list[can.Message] = []
        self.states: list[tuple[float, CanEventKind]] = []
        self.fail_deactivate = False
        self.send_error: Exception | None = None

    def recv(self, timeout_s: float) -> can.Message | None:
        return self.inbox.pop(0) if self.inbox else None

    def send(self, msg: can.Message) -> None:
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(msg)

    def resync_clock(self) -> None:
        self.calls.append("resync_clock")

    def activate(self) -> None:
        self.calls.append("activate")

    def deactivate(self) -> None:
        self.calls.append("deactivate")
        if self.fail_deactivate:
            raise can.CanOperationError("deactivate failed")

    def shutdown(self) -> None:
        self.calls.append("shutdown")

    def request_chip_state(self) -> None:
        self.calls.append("request_chip_state")

    def take_state_events(self) -> list[tuple[float, CanEventKind]]:
        states, self.states = self.states, []
        return states


class Opener:
    def __init__(self, *, init_access: bool = True) -> None:
        self.init_access = init_access
        self.ports: list[FakePort] = []

    def __call__(self, index: int, config: CanConfig) -> FakePort:
        port = FakePort(index, config, init_access=self.init_access)
        self.ports.append(port)
        return port
