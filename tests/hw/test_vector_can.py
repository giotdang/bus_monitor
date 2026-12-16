"""Task 3.5: VectorCanBus rules, checked on a fake port (no Vector driver needed)."""

from __future__ import annotations

import time

import can
import pytest

from bm_core.bus import BusError, BusState
from bm_core.can import CanConfig, CanTx, SendRejected
from bm_core.types import CanEventKind, Direction
from bm_hw.vector.vector_can import VectorCanBus

from .fake_can_port import CHANNELS, Opener

CONFIG = CanConfig("1:0:0", fd=True, data_bitrate=2_000_000)


def make_bus(channel_id: str = "57:0:0", **kw: bool) -> tuple[VectorCanBus, Opener]:
    opener = Opener(**kw)
    return VectorCanBus(channel_id, open_port=opener, channels=lambda: CHANNELS), opener


def test_no_init_access_fails_and_releases() -> None:
    bus, opener = make_bus(init_access=False)
    with pytest.raises(BusError, match="in use by another application") as info:
        bus.open(CONFIG)
    assert "VN1610 Channel 1" in str(info.value)
    assert opener.ports[0].calls[-1] == "shutdown"
    assert bus.state is BusState.CLOSED


def test_unknown_channel_is_reported() -> None:
    bus, _ = make_bus("57:0:9")
    with pytest.raises(BusError, match="Vector: channel 57:0:9 not found"):
        bus.open(CONFIG)


def test_open_leaves_channel_inactive_until_start() -> None:
    bus, opener = make_bus()
    bus.open(CONFIG)
    port = opener.ports[0]
    assert port.calls == ["deactivate"]
    bus.start()
    assert port.calls[:2] == ["deactivate", "activate"]
    bus.stop()
    assert port.calls[-1] == "deactivate"
    assert "shutdown" not in port.calls
    bus.close()
    assert port.calls[-1] == "shutdown"


def test_close_shuts_down_even_if_deactivate_fails() -> None:
    bus, opener = make_bus()
    bus.open(CONFIG)
    bus.start()
    opener.ports[0].fail_deactivate = True
    with pytest.raises(BusError):
        bus.close()
    assert opener.ports[0].calls[-1] == "shutdown"
    assert bus.state is BusState.CLOSED


def test_channel_id_maps_to_global_index() -> None:
    bus, opener = make_bus("57:0:1")
    bus.open(CONFIG)
    assert opener.ports[0].index == 3
    assert opener.ports[0].config is CONFIG
    bus.close()


def test_message_conversion() -> None:
    bus, opener = make_bus()
    bus.open(CONFIG)
    bus.start()
    t0 = time.time()
    port = opener.ports[0]
    port.inbox = [
        can.Message(
            timestamp=t0 + 0.5,
            arbitration_id=0x123,
            data=bytes(range(12)),
            is_fd=True,
            bitrate_switch=True,
            error_state_indicator=True,
            is_extended_id=False,
        ),
        can.Message(timestamp=t0 + 0.6, arbitration_id=0x18DAF110, data=b"\x01", is_rx=False),
        can.Message(
            timestamp=t0 + 0.7, arbitration_id=0x55, is_remote_frame=True, is_extended_id=False
        ),
        can.Message(timestamp=t0 + 0.8, is_error_frame=True),
    ]
    fd, tx, remote, error = bus.read_events(0)
    assert (fd.can_id, fd.fd, fd.brs, fd.esi, fd.data) == (
        0x123,
        True,
        True,
        True,
        bytes(range(12)),
    )
    assert fd.direction is Direction.RX
    assert 450_000 < fd.t_us < 600_000
    assert tx.extended
    assert tx.can_id == 0x18DAF110
    assert tx.direction is Direction.TX
    assert remote.remote
    assert remote.data == b""
    assert error.kind is CanEventKind.ERROR_FRAME
    bus.close()


def test_chip_state_events_become_can_events() -> None:
    bus, opener = make_bus()
    bus.open(CONFIG)
    bus.start()
    now = time.time()
    opener.ports[0].states = [
        (now, CanEventKind.ERROR_ACTIVE),  # the normal state: not worth a trace line
        (now + 0.01, CanEventKind.BUS_OFF),
        (now + 0.02, CanEventKind.BUS_OFF),  # unchanged: reported once
        (now + 0.03, CanEventKind.ERROR_PASSIVE),
    ]
    kinds = [e.kind for e in bus.read_events(0)]
    assert kinds == [CanEventKind.BUS_OFF, CanEventKind.ERROR_PASSIVE]
    assert "request_chip_state" in opener.ports[0].calls
    bus.close()


def test_send_builds_the_python_can_message() -> None:
    bus, opener = make_bus()
    bus.open(CONFIG)
    bus.start()
    bus.send(CanTx(0x1FFFFFFF, bytes(64), extended=True, fd=True, brs=True))
    (msg,) = opener.ports[0].sent
    assert msg.arbitration_id == 0x1FFFFFFF
    assert msg.is_extended_id
    assert msg.is_fd
    assert msg.bitrate_switch
    assert len(msg.data) == 64
    bus.close()


def test_full_transmit_queue_rejects_the_frame_only() -> None:
    bus, opener = make_bus()
    bus.open(CONFIG)
    bus.start()
    opener.ports[0].send_error = can.CanOperationError("XL_ERR_QUEUE_IS_FULL", error_code=11)
    with pytest.raises(SendRejected, match="transmit queue is full"):
        bus.send(CanTx(0x100))
    opener.ports[0].send_error = can.CanOperationError("XL_ERR_HW_NOT_PRESENT", error_code=129)
    with pytest.raises(BusError) as info:
        bus.send(CanTx(0x100))
    assert not isinstance(info.value, SendRejected)
    bus.close()
