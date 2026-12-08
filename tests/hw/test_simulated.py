"""Task 1.4: SimulatedBus behaviour."""

import pytest

from lin_core.bus import BusError
from lin_core.clock import FakeClock
from lin_core.ldf import LdfModel
from lin_core.protocol import checksum
from lin_core.types import (
    BusConfig,
    ChecksumModel,
    Direction,
    EventKind,
    Fault,
    LinEvent,
    LinVersion,
    Role,
)
from lin_hw.simulated import GO_TO_SLEEP, SimulatedBus, VirtualSlave


def running(bus: SimulatedBus, role: Role = Role.MASTER) -> SimulatedBus:
    bus.open(BusConfig(channel="sim:0", role=role, version=LinVersion.V2_2))
    bus.start()
    return bus


def one(bus: SimulatedBus) -> LinEvent:
    (event,) = bus.read_events(0)
    return event


def test_virtual_slaves_default_to_ldf_slaves(demo_model: LdfModel) -> None:
    bus = SimulatedBus(demo_model, clock=FakeClock())
    assert set(bus.slaves) == {"SeatCtrl", "LightSensor"}
    assert bus.slaves["SeatCtrl"].frame_ids == (0x20, 0x21)


def test_header_answered_by_virtual_slave(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    clock.advance(0.010)
    bus.send_header(0x20)
    event = one(bus)
    assert event.kind is EventKind.FRAME
    assert event.frame_id == 0x20
    assert event.direction is Direction.RX
    assert event.data == bytes([0xFF, 0xFF, 0x00, 0x00])  # init values
    assert event.checksum_model is ChecksumModel.ENHANCED
    assert event.checksum == checksum(event.data, ChecksumModel.ENHANCED, 0x20)
    # 10 ms + 4-byte frame at 19200 baud: 34 + 50 bits = 4375 us.
    assert event.t_us == 10_000 + 4375


def test_header_without_responder(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock, virtual_nodes=[]))
    bus.send_header(0x20)
    event = one(bus)
    assert event.kind is EventKind.NO_RESPONSE
    assert event.frame_id == 0x20
    assert event.t_us == 1770  # 34 bits at 19200 baud


def test_own_response_is_tx(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    bus.set_response(0x10, bytes([0x16, 0x64]))
    bus.send_header(0x10)
    event = one(bus)
    assert (event.kind, event.direction, event.data) == (
        EventKind.FRAME,
        Direction.TX,
        bytes([0x16, 0x64]),
    )
    bus.enable_response(0x10, False)
    bus.send_header(0x10)
    assert one(bus).kind is EventKind.NO_RESPONSE


def test_two_responders_collide(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    bus.set_response(0x20, bytes(4))  # SeatCtrl also answers 0x20
    bus.send_header(0x20)
    assert one(bus).kind is EventKind.BIT_ERROR


def test_wrong_checksum_model_is_checksum_error(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    bus.set_response(0x10, bytes([0x16, 0x64]), ChecksumModel.CLASSIC)  # LDF says enhanced
    bus.send_header(0x10)
    event = one(bus)
    assert event.kind is EventKind.CHECKSUM_ERROR
    assert event.checksum == checksum(bytes([0x16, 0x64]), ChecksumModel.CLASSIC)


def test_diagnostic_frames_use_classic(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    bus.set_response(0x3C, bytes(8))
    bus.send_header(0x3C)
    event = one(bus)
    assert event.kind is EventKind.FRAME
    assert event.checksum_model is ChecksumModel.CLASSIC


def test_virtual_slave_faults_and_data(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    seat = bus.slaves["SeatCtrl"]
    seat.set_data(0x21, bytes([100]))
    bus.send_header(0x21)
    assert one(bus).data == bytes([100])
    seat.set_fault(0x21, Fault.NO_RESPONSE)
    bus.send_header(0x21)
    assert one(bus).kind is EventKind.NO_RESPONSE
    seat.set_fault(0x21, Fault.WRONG_CHECKSUM)
    bus.send_header(0x21)
    assert one(bus).kind is EventKind.CHECKSUM_ERROR
    seat.set_fault(0x21, None)
    bus.send_header(0x21)
    assert one(bus).kind is EventKind.FRAME


def test_slave_role_with_external_master(demo_model: LdfModel, clock: FakeClock) -> None:
    # This app listens as a slave and answers for LightSensor; SeatCtrl is a real ECU.
    bus = running(SimulatedBus(demo_model, clock=clock, virtual_nodes=["SeatCtrl"]), Role.SLAVE)
    bus.set_response(0x30, bytes([0x10, 0x27, 0x00]))
    for frame_id in (0x20, 0x30, 0x10):
        bus.inject_header(frame_id)
    events = bus.read_events(0)
    assert [(e.frame_id, e.kind, e.direction) for e in events] == [
        (0x20, EventKind.FRAME, Direction.RX),
        (0x30, EventKind.FRAME, Direction.TX),
        (0x10, EventKind.NO_RESPONSE, Direction.RX),  # no master response simulated
    ]


def test_without_ldf_uses_lin_version(clock: FakeClock) -> None:
    bus = SimulatedBus(clock=clock)
    bus.add_slave(VirtualSlave("Ecu", {0x05: b"\x01"}))
    running(bus)
    bus.send_header(0x05)
    assert one(bus).checksum_model is ChecksumModel.ENHANCED  # LIN 2.2 from the config


def test_sleep_and_wakeup(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    bus.send_sleep()
    frame, sleep = bus.read_events(0)
    assert (frame.frame_id, frame.data, frame.direction) == (0x3C, GO_TO_SLEEP, Direction.TX)
    assert sleep.kind is EventKind.SLEEP
    bus.send_wakeup()
    assert one(bus).kind is EventKind.WAKEUP


def test_timestamps_restart_at_start(demo_model: LdfModel, clock: FakeClock) -> None:
    bus = running(SimulatedBus(demo_model, clock=clock))
    clock.advance(5.0)
    bus.stop()
    bus.start()
    assert bus.now_us() == 0


def test_read_events_waits_up_to_timeout(demo_model: LdfModel) -> None:
    bus = running(SimulatedBus(demo_model))
    assert bus.read_events(0.01) == []
    bus.send_header(0x20)
    assert len(bus.read_events(0.01)) == 1


def test_errors(demo_model: LdfModel, clock: FakeClock) -> None:
    with pytest.raises(ValueError, match="not in the LDF"):
        SimulatedBus(demo_model, virtual_nodes=["Nobody"])
    with pytest.raises(ValueError, match="need an LDF"):
        SimulatedBus(virtual_nodes=["SeatCtrl"])
    bus = running(SimulatedBus(demo_model, clock=clock))
    with pytest.raises(BusError, match="no response set"):
        bus.enable_response(0x11, True)
