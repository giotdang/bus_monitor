"""Task 1.8: Session wires bus, scheduler, responder, dispatcher, trace and stats."""

import time
from collections.abc import Callable, Sequence

import pytest

from lin_app.registry import create_bus
from lin_app.session import Session, SessionState
from lin_core.bus import BusError, BusState
from lin_core.ldf import LdfModel
from lin_core.types import BusConfig, Direction, EventKind, LinEvent, Role
from lin_hw.simulated import SimulatedBus


class ListLog:
    def __init__(self) -> None:
        self.events: list[LinEvent] = []
        self.closed = False

    def write(self, events: Sequence[LinEvent]) -> None:
        self.events.extend(events)

    def close(self) -> None:
        self.closed = True


def make_session(
    model: LdfModel, role: Role = Role.MASTER, virtual_nodes: list[str] | None = None
) -> Session:
    config = BusConfig(channel="sim:0", role=role, baudrate=model.baudrate)
    bus = (
        create_bus("simulated", model)
        if virtual_nodes is None
        else SimulatedBus(model, virtual_nodes=virtual_nodes)
    )
    return Session(bus, config, model)


def state_of(session: Session) -> SessionState:
    """Read the state through a call so mypy does not narrow it between steps."""
    return session.state


def collect(session: Session, count: int, timeout_s: float = 3.0) -> list[LinEvent]:
    got: list[LinEvent] = []
    deadline = time.monotonic() + timeout_s
    while len(got) < count and time.monotonic() < deadline:
        got.extend(session.drain())
        time.sleep(0.005)
    return got


def wait_until(predicate: Callable[[], bool], timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached")


def test_schedule_runs_for_a_while_and_trace_fills(demo_model: LdfModel) -> None:
    session = make_session(demo_model)
    log = ListLog()
    session.set_log(log)
    session.responder.simulate_nodes({"MasterECU"})  # the app answers its own frames
    session.start()
    assert state_of(session) is SessionState.RUNNING
    session.scheduler.run(demo_model.schedules["NormalTable"])  # 6 slots x 10 ms
    wait_until(lambda: len(session.trace) + len(session.drain()) >= 12 or len(session.trace) >= 12)
    session.stop()
    session.drain()
    assert state_of(session) is SessionState.IDLE
    assert len(session.trace) >= 12
    assert log.closed
    assert len(log.events) >= len(session.trace) - 0  # log gets every event
    ids = [e.frame_id for e in session.trace][:6]
    assert ids == [0x10, 0x11, 0x12, 0x20, 0x21, 0x30]
    assert session.stats.by_id[0x20].count >= 2
    # Master frames are ours (TX); slave frames come from the virtual ECUs (RX).
    first = {e.frame_id: e.direction for e in list(session.trace)[:6]}
    assert first[0x10] is Direction.TX
    assert first[0x20] is Direction.RX
    assert session.bus.state is BusState.OPEN  # stop keeps the channel, close releases it


def test_context_manager_closes_everything(demo_model: LdfModel) -> None:
    with make_session(demo_model) as session:
        assert state_of(session) is SessionState.RUNNING
        assert session.dispatcher.running
    assert state_of(session) is SessionState.IDLE
    assert session.bus.state is BusState.CLOSED
    assert not session.dispatcher.running
    assert not session.scheduler.running


def test_restart_clears_trace_and_restarts_timestamps(demo_model: LdfModel) -> None:
    session = make_session(demo_model)
    session.start()
    session.bus.send_header(0x20)
    assert collect(session, 1)
    session.stop()
    assert len(session.trace) == 1
    session.start()  # clear=True
    assert len(session.trace) == 0
    assert session.stats.snapshot().total_events == 0
    assert session.bus.now_us() < 1_000_000
    session.close()


def test_restart_can_keep_trace(demo_model: LdfModel) -> None:
    session = make_session(demo_model)
    session.start()
    session.bus.send_header(0x20)
    collect(session, 1)
    session.stop()
    session.start(clear=False)
    assert len(session.trace) == 1
    session.close()


def test_responses_survive_stop_and_start(demo_model: LdfModel) -> None:
    # SeatCtrl is a real ECU; the app answers for LightSensor.
    session = make_session(demo_model, Role.SLAVE, virtual_nodes=["SeatCtrl"])
    session.responder.simulate_nodes({"LightSensor"})
    session.start()
    session.stop()
    session.bus.close()  # force a full re-open, which forgets the bus-side table
    session.start()
    session.bus.inject_header(0x30)  # type: ignore[attr-defined]
    (event,) = collect(session, 1)
    assert (event.kind, event.direction) == (EventKind.FRAME, Direction.TX)
    session.close()


def test_start_failure_cleans_up_and_reports(demo_model: LdfModel) -> None:
    session = make_session(demo_model)
    session.bus.open(BusConfig(channel="x", role=Role.MASTER))
    session.bus.start()  # already running: Session.start() cannot start it again
    with pytest.raises(BusError, match="RUNNING"):
        session.start()
    assert state_of(session) is SessionState.ERROR
    assert isinstance(session.last_error, BusError)
    assert not session.dispatcher.running
    session.close()
    assert session.bus.state is BusState.CLOSED


def test_scheduler_failure_shows_up_as_bus_error(demo_model: LdfModel) -> None:
    session = make_session(demo_model, Role.SLAVE)  # a slave cannot send headers
    session.start()
    session.scheduler.run(demo_model.schedules["NormalTable"])
    wait_until(lambda: state_of(session) is SessionState.ERROR)
    events = collect(session, 1)
    assert events[0].kind is EventKind.BUS_ERROR
    assert isinstance(session.last_error, BusError)
    session.stop()
    assert state_of(session) is SessionState.ERROR  # the error stays visible until a new start
    session.start()
    assert state_of(session) is SessionState.RUNNING
    assert session.last_error is None
    session.close()


def test_stop_is_safe_in_any_state(demo_model: LdfModel) -> None:
    session = make_session(demo_model)
    session.stop()
    session.close()
    session.start()
    session.start()  # already running: no-op
    session.stop()
    session.stop()
    assert state_of(session) is SessionState.IDLE


def test_drain_caps_batch_size(demo_model: LdfModel) -> None:
    session = make_session(demo_model)
    session.start()
    for _ in range(30):
        session.bus.send_header(0x20)
    session.stop()
    sizes = []
    while batch := session.drain(8):
        sizes.append(len(batch))
    assert sizes == [8, 8, 8, 6]
    assert len(session.trace) == 30


def test_stop_keeps_the_channel_and_close_releases_it(demo_model: LdfModel) -> None:
    from lin_hw.vector import VectorXlBus
    from lin_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    for _ in range(3):  # connect / disconnect several times in one process
        session = Session(
            VectorXlBus(api, ldf=demo_model), BusConfig("VN1611", Role.MASTER), demo_model
        )
        session.responder.set_raw(0x20, b"\x01\x02")
        for _ in range(2):
            session.start()
            assert api.activated
            session.stop()
            assert not api.activated
            assert api.port is not None  # Stop only stops monitoring
        session.close()
        assert api.port is None
        assert api.driver_refs == 0


def test_failing_deactivate_still_releases_the_channel_on_close(demo_model: LdfModel) -> None:
    from lin_hw.vector import VectorXlBus
    from lin_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    session = Session(
        VectorXlBus(api, ldf=demo_model), BusConfig("VN1611", Role.MASTER), demo_model
    )
    session.start()
    api.fail_on["deactivate_channel"] = 118
    with pytest.raises(Exception, match="deactivate"):
        session.stop()
    with pytest.raises(Exception, match="deactivate"):
        session.close()
    assert api.port is None
    assert api.driver_refs == 0
    api.fail_on.clear()
    again = Session(VectorXlBus(api, ldf=demo_model), BusConfig("VN1611", Role.MASTER), demo_model)
    again.start()  # reconnect works in the same process
    again.close()
    assert api.port is None
