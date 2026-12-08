"""Task 1.9: a project file restores the responder's setup."""

from lin_core.clock import FakeClock
from lin_core.ldf import LdfModel
from lin_core.project import ProjectConfig, apply_to_responder, responses_from_responder
from lin_core.responder import SlaveResponder
from lin_core.types import ChecksumModel, EventKind, Fault, LinEvent, Role
from lin_hw.simulated import SimulatedBus

BASE = ProjectConfig(role=Role.MASTER, simulated_nodes=("SeatCtrl",))


def make(demo_model: LdfModel, project: ProjectConfig) -> tuple[SimulatedBus, SlaveResponder]:
    bus = SimulatedBus(demo_model, clock=FakeClock(), virtual_nodes=[])
    bus.open(project.bus_config())
    bus.start()
    responder = SlaveResponder(bus, demo_model, project.bus_config())
    apply_to_responder(project, responder)
    return bus, responder


def answer(bus: SimulatedBus, frame_id: int) -> LinEvent:
    bus.send_header(frame_id)
    (event,) = bus.read_events(0)
    return event


def test_capture_and_restore(demo_model: LdfModel) -> None:
    _, responder = make(demo_model, BASE)
    responder.set_signal("SeatStatus", "Seat_Position", 123.4)
    responder.set_raw(0x10, bytes([1, 2]), ChecksumModel.CLASSIC)  # wrong model on purpose
    responder.inject_fault(0x21, Fault.NO_RESPONSE)
    responder.enable(0x20, False)
    responder.enable(0x20, True)

    saved = ProjectConfig(
        role=BASE.role,
        simulated_nodes=BASE.simulated_nodes,
        responses=responses_from_responder(responder),
    )
    assert {r.frame_id for r in saved.responses} == {0x10, 0x20, 0x21}

    bus, restored = make(demo_model, saved)
    assert restored.states() == responder.states()
    assert answer(bus, 0x20).data == bytes([0xD2, 0x04, 0x00, 0x00])
    assert answer(bus, 0x21).kind is EventKind.NO_RESPONSE  # fault restored
    assert answer(bus, 0x10).kind is EventKind.CHECKSUM_ERROR  # checksum choice restored


def test_disabled_response_stays_disabled(demo_model: LdfModel) -> None:
    _, responder = make(demo_model, BASE)
    responder.enable(0x20, False)
    saved = ProjectConfig(
        simulated_nodes=BASE.simulated_nodes, responses=responses_from_responder(responder)
    )
    bus, restored = make(demo_model, saved)
    state = restored.state(0x20)
    assert state is not None
    assert not state.enabled
    assert answer(bus, 0x20).kind is EventKind.NO_RESPONSE
