"""Task 1.8: EventDispatcher."""

import time
from collections.abc import Sequence

import pytest

from bm_app.dispatcher import EventDispatcher
from bm_core.bus import LinBus
from bm_core.ldf import LdfModel
from bm_core.types import EventKind, LinConfig, LinEvent, Role
from bm_hw.simulated import SimulatedBus


class ListLog:
    def __init__(self) -> None:
        self.events: list[LinEvent] = []
        self.closed = False

    def write(self, events: Sequence[LinEvent]) -> None:
        self.events.extend(events)

    def close(self) -> None:
        self.closed = True


class BrokenLog(ListLog):
    def write(self, events: Sequence[LinEvent]) -> None:
        raise OSError("disk full")


def running_bus(model: LdfModel) -> SimulatedBus:
    bus = SimulatedBus(model)
    bus.open(LinConfig(channel="sim:0", role=Role.MASTER))
    bus.start()
    return bus


def wait_for(predicate: object, timeout_s: float = 2.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():  # type: ignore[operator]
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached")


def test_events_reach_log_and_drain(demo_model: LdfModel) -> None:
    bus = running_bus(demo_model)
    log = ListLog()
    dispatcher = EventDispatcher(bus, log, poll_s=0.01)
    dispatcher.start()
    for frame_id in (0x20, 0x21, 0x30):
        bus.send_header(frame_id)
    wait_for(lambda: len(log.events) == 3)
    got: list[LinEvent] = []
    wait_for(lambda: len(got.__iadd__(dispatcher.drain())) == 3)
    assert [e.frame_id for e in got] == [0x20, 0x21, 0x30]
    assert log.events == got
    dispatcher.stop()


def test_stop_loses_nothing(demo_model: LdfModel) -> None:
    bus = running_bus(demo_model)
    log = ListLog()
    dispatcher = EventDispatcher(bus, log, poll_s=0.01)
    dispatcher.start()
    for _ in range(100):
        bus.send_header(0x20)
    start = time.perf_counter()
    dispatcher.stop()  # reader thread ends, then stop() collects anything still in the bus
    assert time.perf_counter() - start < 1.0
    assert len(log.events) == 100
    assert len(dispatcher.drain()) == 100


def test_drain_respects_max_events_and_keeps_order(demo_model: LdfModel) -> None:
    bus = running_bus(demo_model)
    dispatcher = EventDispatcher(bus)
    for _ in range(25):
        bus.send_header(0x20)
    dispatcher.stop()  # no thread: stop() collects synchronously
    first = dispatcher.drain(10)
    second = dispatcher.drain(10)
    third = dispatcher.drain(10)
    assert [len(first), len(second), len(third)] == [10, 10, 5]
    stamps = [e.t_us for e in first + second + third]
    assert stamps == sorted(stamps)
    assert dispatcher.drain() == []
    assert dispatcher.pending == 0


def test_set_log_swaps_and_closes_previous(demo_model: LdfModel) -> None:
    bus = running_bus(demo_model)
    first, second = ListLog(), ListLog()
    dispatcher = EventDispatcher(bus, first)
    dispatcher.post(LinEvent(t_us=1, kind=EventKind.MARKER))
    dispatcher.set_log(second)
    assert first.closed
    assert len(first.events) == 1
    dispatcher.post(LinEvent(t_us=2, kind=EventKind.MARKER))
    assert len(second.events) == 1
    dispatcher.set_log(None)
    assert second.closed
    dispatcher.post(LinEvent(t_us=3, kind=EventKind.MARKER))  # no log: still delivered
    assert len(dispatcher.drain()) == 3


def test_log_failure_does_not_stop_capture(demo_model: LdfModel) -> None:
    dispatcher = EventDispatcher(running_bus(demo_model), BrokenLog())
    dispatcher.post(LinEvent(t_us=1, kind=EventKind.MARKER))
    dispatcher.post(LinEvent(t_us=2, kind=EventKind.MARKER))
    assert isinstance(dispatcher.log_error, OSError)
    assert len(dispatcher.drain()) == 2


class ExplodingBus(SimulatedBus):
    def _do_read_events(self, timeout_s: float) -> list[LinEvent]:
        raise RuntimeError("driver gone")


def test_bus_failure_is_reported_and_stops_reading() -> None:
    bus: LinBus = ExplodingBus()
    bus.open(LinConfig(channel="sim:0", role=Role.MASTER))
    bus.start()
    errors: list[Exception] = []
    dispatcher = EventDispatcher(bus, on_error=errors.append, poll_s=0.01)
    dispatcher.start()
    wait_for(lambda: errors)
    assert str(errors[0]) == "driver gone"
    assert dispatcher.error is errors[0]
    events = dispatcher.drain()
    assert [e.kind for e in events] == [EventKind.BUS_ERROR]
    dispatcher.stop()
    assert not dispatcher.running


def test_start_is_idempotent(demo_model: LdfModel) -> None:
    dispatcher = EventDispatcher(running_bus(demo_model), poll_s=0.01)
    dispatcher.start()
    thread = dispatcher._thread
    dispatcher.start()
    assert dispatcher._thread is thread
    dispatcher.stop()


@pytest.mark.parametrize("n", [1])
def test_running_flag(demo_model: LdfModel, n: int) -> None:
    dispatcher = EventDispatcher(running_bus(demo_model), poll_s=0.01)
    assert not dispatcher.running
    dispatcher.start()
    assert dispatcher.running
    dispatcher.stop()
    assert not dispatcher.running


def test_events_carry_network_id(demo_model: LdfModel) -> None:
    bus = running_bus(demo_model)
    dispatcher = EventDispatcher(bus, network=7, poll_s=0.01)
    dispatcher.start()
    bus.send_header(0x20)
    dispatcher.post(LinEvent(0, EventKind.MARKER))
    dispatcher.stop()
    events = dispatcher.drain()
    assert len(events) == 2
    assert {e.network for e in events} == {7}


def test_bus_failure_event_carries_network_id() -> None:
    bus: LinBus = ExplodingBus()
    bus.open(LinConfig(channel="sim:0", role=Role.MASTER))
    bus.start()
    dispatcher = EventDispatcher(bus, network=3, poll_s=0.01)
    dispatcher.start()
    wait_for(lambda: dispatcher.error is not None)
    dispatcher.stop()
    (event,) = dispatcher.drain()
    assert (event.kind, event.network) == (EventKind.BUS_ERROR, 3)
