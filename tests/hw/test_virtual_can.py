"""Task 3.3: the in-process virtual CAN backend."""

import time
import uuid

from bm_core.can import CanConfig, CanTx
from bm_core.types import CanEvent, CanEventKind, Direction
from bm_hw.virtual_can import VirtualCanBus

FD = CanConfig(channel="vcan", fd=True, data_bitrate=2_000_000)


def _read_until(bus: VirtualCanBus, count: int, timeout_s: float = 1.0) -> list[CanEvent]:
    events: list[CanEvent] = []
    deadline = time.monotonic() + timeout_s
    while len(events) < count and time.monotonic() < deadline:
        events.extend(bus.read_events(0.02))
    return events


def _channel() -> str:
    return f"test-{uuid.uuid4().hex}"


def test_sent_frame_comes_back_as_tx() -> None:
    with VirtualCanBus(_channel()) as bus:
        bus.open(FD)
        bus.start()
        payload = bytes(range(64))
        bus.send(CanTx(0x1A0, payload, fd=True, brs=True))
        (event,) = _read_until(bus, 1)
    assert event.kind is CanEventKind.FRAME
    assert event.can_id == 0x1A0
    assert event.fd
    assert event.brs
    assert event.data == payload
    assert event.direction is Direction.TX
    assert 0 <= event.t_us < 1_000_000


def test_other_node_on_same_channel_receives_rx() -> None:
    channel = _channel()
    with VirtualCanBus(channel) as a, VirtualCanBus(channel) as b:
        for bus in (a, b):
            bus.open(CanConfig(channel))
            bus.start()
        a.send(CanTx(0x18DAF110, b"\x01\x02", extended=True))
        (event,) = _read_until(b, 1)
    assert event.direction is Direction.RX
    assert event.extended
    assert event.can_id == 0x18DAF110


def test_virtual_channels_are_isolated() -> None:
    suffix = uuid.uuid4().hex
    with VirtualCanBus(f"vcan-0-{suffix}") as zero, VirtualCanBus(f"vcan-1-{suffix}") as one:
        for bus in (zero, one):
            bus.open(CanConfig("x"))
            bus.start()
        zero.send(CanTx(0x100, b"\xaa"))
        assert len(_read_until(zero, 1)) == 1  # it was sent
        assert one.read_events(0.05) == []


def test_frames_while_stopped_are_dropped() -> None:
    channel = _channel()
    with VirtualCanBus(channel) as listener, VirtualCanBus(channel) as sender:
        for bus in (listener, sender):
            bus.open(CanConfig(channel))
            bus.start()
        listener.stop()
        sender.send(CanTx(0x100, b"\x01"))
        time.sleep(0.02)
        assert listener.read_events(0.02) == []
        listener.start()
        assert listener.read_events(0.05) == []  # nothing left over from the stopped time
