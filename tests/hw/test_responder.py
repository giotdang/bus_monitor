"""Task 1.6: SlaveResponder driving a SimulatedBus."""

import pytest

from lin_core.bus import BusError
from lin_core.clock import FakeClock
from lin_core.ldf import LdfModel
from lin_core.responder import SlaveResponder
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
from lin_hw.simulated import SimulatedBus


def make_bus(model: LdfModel, role: Role, virtual_nodes: list[str] | None = None) -> SimulatedBus:
    bus = SimulatedBus(model, clock=FakeClock(), virtual_nodes=virtual_nodes or [])
    bus.open(BusConfig(channel="sim:0", role=role, version=LinVersion.V2_2))
    return bus


def answer(bus: SimulatedBus, frame_id: int) -> LinEvent:
    """Send a header (master) or inject one (slave) and return the single event."""
    if bus.config.role is Role.MASTER:
        bus.send_header(frame_id)
    else:
        bus.inject_header(frame_id)
    (event,) = bus.read_events(0)
    return event


@pytest.fixture
def master(demo_model: LdfModel) -> tuple[SimulatedBus, SlaveResponder]:
    bus = make_bus(demo_model, Role.MASTER)
    bus.start()
    return bus, SlaveResponder(bus, demo_model)


def test_master_simulates_itself_and_a_slave(master: tuple[SimulatedBus, SlaveResponder]) -> None:
    bus, responder = master
    responder.simulate_nodes({"MasterECU", "SeatCtrl"})
    assert responder.simulated_nodes == {"MasterECU", "SeatCtrl"}
    # MasterECU frames: 0x10, 0x11, 0x12 (diagnostic 0x3C is not simulated).
    assert [s.frame_id for s in responder.states()] == [0x10, 0x11, 0x12, 0x20, 0x21]
    event = answer(bus, 0x20)
    assert (event.kind, event.direction) == (EventKind.FRAME, Direction.TX)
    assert event.data == bytes([0xFF, 0xFF, 0x00, 0x00])  # init values
    assert answer(bus, 0x30).kind is EventKind.NO_RESPONSE  # LightSensor not simulated


def test_set_signal_takes_effect_on_next_header(
    master: tuple[SimulatedBus, SlaveResponder],
) -> None:
    bus, responder = master
    responder.simulate_nodes({"SeatCtrl"})
    responder.set_signal("SeatStatus", "Seat_Position", 123.4)
    responder.set_signal(0x20, "Seat_Motor", "Forward")
    assert answer(bus, 0x20).data == bytes([0xD2, 0x04, 0x01, 0x00])
    decoded = {d.name: d.display for d in responder.decoded(0x20)}
    assert decoded["Seat_Position"] == "123.4 mm"
    assert decoded["Seat_Motor"] == "Forward"
    responder.set_signal("SeatStatus", "Seat_Position", 200.0)  # other signals untouched
    assert answer(bus, 0x20).data == bytes([0xD0, 0x07, 0x01, 0x00])


def test_set_signals_for_unsimulated_frame_starts_from_init(
    master: tuple[SimulatedBus, SlaveResponder],
) -> None:
    bus, responder = master
    responder.set_signals(
        "MasterCmd", {"Cmd_Mode": "Eco", "Cmd_Counter": 5, "Cmd_Brightness": 50.0}
    )
    assert answer(bus, 0x10).data == bytes([0x16, 0x64])


def test_set_raw_and_checksum_choice(master: tuple[SimulatedBus, SlaveResponder]) -> None:
    bus, responder = master
    responder.set_raw(0x10, bytes([1, 2]))
    assert answer(bus, 0x10).kind is EventKind.FRAME
    responder.set_raw(0x10, bytes([1, 2]), ChecksumModel.CLASSIC)  # LDF says enhanced
    assert answer(bus, 0x10).kind is EventKind.CHECKSUM_ERROR
    with pytest.raises(ValueError, match=r"1\.\.8 bytes"):
        responder.set_raw(0x10, b"")


def test_enable_disable(master: tuple[SimulatedBus, SlaveResponder]) -> None:
    bus, responder = master
    responder.set_raw(0x10, bytes([1, 2]))
    responder.enable(0x10, False)
    assert answer(bus, 0x10).kind is EventKind.NO_RESPONSE
    responder.enable(0x10, True)
    assert answer(bus, 0x10).kind is EventKind.FRAME
    with pytest.raises(KeyError, match="no response defined"):
        responder.enable(0x11, True)


def test_faults(master: tuple[SimulatedBus, SlaveResponder]) -> None:
    bus, responder = master
    responder.set_raw(0x10, bytes([1, 2]))
    responder.inject_fault(0x10, Fault.WRONG_CHECKSUM)
    assert answer(bus, 0x10).kind is EventKind.CHECKSUM_ERROR
    responder.inject_fault(0x10, Fault.NO_RESPONSE)
    assert responder.state(0x10) is not None
    assert not responder.state(0x10).active  # type: ignore[union-attr]
    assert answer(bus, 0x10).kind is EventKind.NO_RESPONSE
    responder.set_raw(0x10, bytes([3, 4]))  # editing data keeps the fault
    assert answer(bus, 0x10).kind is EventKind.NO_RESPONSE
    responder.inject_fault(0x10, None)
    event = answer(bus, 0x10)
    assert (event.kind, event.data) == (EventKind.FRAME, bytes([3, 4]))


def test_wrong_checksum_fault_on_classic_frame(master: tuple[SimulatedBus, SlaveResponder]) -> None:
    bus, responder = master
    responder.set_raw(0x3C, bytes(8))  # diagnostic: classic is correct
    responder.inject_fault(0x3C, Fault.WRONG_CHECKSUM)
    event = answer(bus, 0x3C)
    assert event.kind is EventKind.CHECKSUM_ERROR
    assert event.checksum_model is ChecksumModel.ENHANCED


def test_changing_simulated_nodes_keeps_data_and_stops_removed_ones(
    master: tuple[SimulatedBus, SlaveResponder],
) -> None:
    bus, responder = master
    responder.simulate_nodes({"SeatCtrl", "LightSensor"})
    responder.set_signal("SeatTemp", "Seat_Temp", 20.0)
    responder.simulate_nodes({"SeatCtrl"})
    assert answer(bus, 0x30).kind is EventKind.NO_RESPONSE  # LightSensor stopped
    assert answer(bus, 0x21).data == bytes([120])  # (20 + 40) / 0.5, kept
    assert responder.state(0x30) is not None
    assert responder.state(0x30).simulated_node is None  # type: ignore[union-attr]
    responder.simulate_nodes({"SeatCtrl", "LightSensor"})
    assert answer(bus, 0x30).kind is EventKind.FRAME


def test_remove(master: tuple[SimulatedBus, SlaveResponder]) -> None:
    bus, responder = master
    responder.set_raw(0x10, bytes([1, 2]))
    responder.remove(0x10)
    assert responder.state(0x10) is None
    assert answer(bus, 0x10).kind is EventKind.NO_RESPONSE
    responder.remove(0x10)  # idempotent


def test_slave_role_cannot_simulate_master(demo_model: LdfModel) -> None:
    bus = make_bus(demo_model, Role.SLAVE)
    responder = SlaveResponder(bus, demo_model)
    with pytest.raises(ValueError, match="cannot simulate the master"):
        responder.simulate_nodes({"MasterECU"})
    with pytest.raises(ValueError, match="not in the LDF"):
        responder.simulate_nodes({"Ghost"})


def test_slave_role_answers_for_chosen_slave_only(demo_model: LdfModel) -> None:
    # SeatCtrl is a real ECU on the bus; this app plays LightSensor.
    bus = make_bus(demo_model, Role.SLAVE, virtual_nodes=["SeatCtrl"])
    bus.start()
    responder = SlaveResponder(bus, demo_model)
    responder.simulate_nodes({"LightSensor"})
    responder.set_signal("LightValue", "Light_Lux", 1000)
    assert answer(bus, 0x30).data == bytes([0xE8, 0x03, 0x00])
    assert answer(bus, 0x30).direction is Direction.TX
    assert answer(bus, 0x20).direction is Direction.RX  # the real ECU


def test_responses_can_be_prepared_before_start(demo_model: LdfModel) -> None:
    bus = make_bus(demo_model, Role.MASTER)
    responder = SlaveResponder(bus, demo_model)
    responder.simulate_nodes({"SeatCtrl"})
    bus.start()
    assert answer(bus, 0x20).kind is EventKind.FRAME


def test_apply_all_after_reopen(demo_model: LdfModel) -> None:
    bus = make_bus(demo_model, Role.MASTER)
    responder = SlaveResponder(bus, demo_model)
    responder.simulate_nodes({"SeatCtrl"})
    bus.close()  # the simulated bus forgets its responses
    bus.open(BusConfig(channel="sim:0", role=Role.MASTER, version=LinVersion.V2_2))
    bus.start()
    assert answer(bus, 0x20).kind is EventKind.NO_RESPONSE
    responder.apply_all()
    assert answer(bus, 0x20).kind is EventKind.FRAME


def test_needs_an_open_bus_and_an_ldf_for_signals(demo_model: LdfModel) -> None:
    closed = SimulatedBus(demo_model, clock=FakeClock())
    with pytest.raises(BusError, match="not open"):
        SlaveResponder(closed, demo_model).simulate_nodes({"SeatCtrl"})
    bus = make_bus(demo_model, Role.MASTER)
    bare = SlaveResponder(bus)
    with pytest.raises(RuntimeError, match="needs an LDF"):
        bare.set_signal("SeatStatus", "Seat_Motor", 1)
    with pytest.raises(RuntimeError, match="needs an LDF"):
        bare.simulate_nodes({"SeatCtrl"})
    bare.set_raw(0x05, b"\x01")  # raw works without an LDF; checksum model from LIN version
    bare.inject_fault(0x05, Fault.WRONG_CHECKSUM)
    assert bare.decoded(0x05) == []
    bus.start()
    assert answer(bus, 0x05).kind is EventKind.CHECKSUM_ERROR


def test_table_can_be_prepared_while_the_bus_is_closed(demo_model: LdfModel) -> None:
    config = BusConfig(channel="sim:0", role=Role.SLAVE, version=LinVersion.V2_2)
    bus = SimulatedBus(demo_model, clock=FakeClock(), virtual_nodes=[])
    responder = SlaveResponder(bus, demo_model, config)
    with pytest.raises(ValueError, match="cannot simulate the master"):
        responder.simulate_nodes({"MasterECU"})  # role comes from the given config
    responder.simulate_nodes({"LightSensor"})
    responder.inject_fault(0x30, Fault.WRONG_CHECKSUM)
    responder.remove(0x30)
    responder.simulate_nodes({"LightSensor"})
    bus.open(config)
    bus.start()
    responder.apply_all()
    assert answer(bus, 0x30).kind is EventKind.FRAME
    with pytest.raises(BusError, match="not open"):
        SlaveResponder(SimulatedBus(demo_model), demo_model).simulate_nodes({"LightSensor"})
