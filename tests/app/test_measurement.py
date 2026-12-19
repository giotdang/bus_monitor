"""Phase 1, task 1.6: Measurement runs several networks, NetworkRuntime runs one.

The NetworkRuntime tests are the former Session tests (one LIN bus with
scheduler, responder, dispatcher and statistics); the Measurement tests cover
what several networks add: isolation of failures, one merged trace, the
Stop/Disconnect rules for every network.
"""

import re
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from bm_app.measurement import (
    Measurement,
    MeasurementState,
    NetworkRuntime,
    NetworkState,
)
from bm_app.registry import NetworkSetupError, create_bus
from bm_core.bus import Bus, BusError, BusState, LinBus
from bm_core.can import CanTx
from bm_core.config import MeasurementConfig
from bm_core.db import FrameKey, IssueLevel, LdfDatabase
from bm_core.ldf import LdfModel
from bm_core.network import BusKind, CanParams, ChannelRef, LinParams, NetworkDef
from bm_core.types import BusEvent, CanEvent, Direction, EventKind, LinConfig, LinEvent, Role
from bm_hw.simulated import SimulatedBus

from .conftest import SAMPLE


class ListLog:
    def __init__(self) -> None:
        self.events: list[BusEvent] = []
        self.closed = False

    def write(self, events: Sequence[BusEvent]) -> None:
        self.events.extend(events)

    def close(self) -> None:
        self.closed = True


def lin_net(nid: int = 1, role: Role = Role.MASTER, **kw: object) -> NetworkDef:
    fields: dict[str, object] = {
        "id": nid,
        "name": f"LIN{nid}",
        "kind": BusKind.LIN,
        "channel": ChannelRef("simulated", f"virtual-{nid}"),
        "params": LinParams(role, 19200),
        "databases": (str(SAMPLE),),
    }
    fields.update(kw)
    return NetworkDef(**fields)  # type: ignore[arg-type]


def make_runtime(
    model: LdfModel, role: Role = Role.MASTER, virtual_nodes: list[str] | None = None
) -> NetworkRuntime:
    bus = (
        create_bus("simulated", model)
        if virtual_nodes is None
        else SimulatedBus(model, virtual_nodes=virtual_nodes)
    )
    return NetworkRuntime(lin_net(1, role), bus, model)


def state_of(runtime: NetworkRuntime) -> NetworkState:
    """Read the state through a call so mypy does not narrow it between steps."""
    return runtime.state


def collect(
    source: NetworkRuntime | Measurement, count: int, timeout_s: float = 3.0
) -> list[BusEvent]:
    got: list[BusEvent] = []
    deadline = time.monotonic() + timeout_s
    while len(got) < count and time.monotonic() < deadline:
        got.extend(source.drain())
        time.sleep(0.005)
    return got


def wait_until(predicate: Callable[[], bool], timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached")


# ====================================================================== NetworkRuntime


def test_schedule_runs_and_events_are_tagged(demo_model: LdfModel) -> None:
    runtime = make_runtime(demo_model)
    log = ListLog()
    runtime.dispatcher.set_log(log)
    runtime.responder.simulate_nodes({"MasterECU"})  # type: ignore[union-attr]
    runtime.start(0)
    assert state_of(runtime) is NetworkState.RUNNING
    runtime.scheduler.run(demo_model.schedules["NormalTable"])  # type: ignore[union-attr]
    events = collect(runtime, 12)
    runtime.stop()
    events += runtime.drain()
    assert state_of(runtime) is NetworkState.CONNECTED
    assert len(events) >= 12
    assert len(log.events) >= len(events)  # the log gets every event
    lin = [e for e in events if isinstance(e, LinEvent)]
    assert [e.frame_id for e in lin][:6] == [0x10, 0x11, 0x12, 0x20, 0x21, 0x30]
    assert {e.network for e in events} == {1}
    assert runtime.stats.by_id[0x20].count >= 2
    first = {e.frame_id: e.direction for e in lin[:6]}
    assert first[0x10] is Direction.TX
    assert first[0x20] is Direction.RX
    assert runtime.bus.state is BusState.OPEN  # stop keeps the channel
    runtime.close()
    assert runtime.bus.state is BusState.CLOSED
    assert state_of(runtime) is NetworkState.DISCONNECTED


def test_offset_moves_event_times(demo_model: LdfModel) -> None:
    runtime = make_runtime(demo_model)
    runtime.start(5_000_000)
    assert isinstance(runtime.bus, LinBus)
    runtime.bus.send_header(0x20)
    (event,) = collect(runtime, 1)
    assert event.t_us >= 5_000_000
    runtime.close()


def test_responses_survive_stop_and_start(demo_model: LdfModel) -> None:
    # SeatCtrl is a real ECU; the app answers for LightSensor.
    runtime = make_runtime(demo_model, Role.SLAVE, virtual_nodes=["SeatCtrl"])
    runtime.responder.simulate_nodes({"LightSensor"})  # type: ignore[union-attr]
    runtime.start(0)
    runtime.stop()
    runtime.bus.close()  # force a full re-open, which forgets the bus-side table
    runtime.start(0)
    runtime.bus.inject_header(0x30)  # type: ignore[attr-defined]
    (event,) = collect(runtime, 1)
    assert isinstance(event, LinEvent)
    assert (event.kind, event.direction) == (EventKind.FRAME, Direction.TX)
    runtime.close()


def test_start_failure_cleans_up_and_reports(demo_model: LdfModel) -> None:
    runtime = make_runtime(demo_model)
    assert isinstance(runtime.bus, LinBus)
    runtime.bus.open(LinConfig(channel="x", role=Role.MASTER))
    runtime.bus.start()  # already running: the runtime cannot start it again
    with pytest.raises(BusError, match="RUNNING"):
        runtime.start(0)
    assert state_of(runtime) is NetworkState.ERROR
    assert isinstance(runtime.last_error, BusError)
    assert not runtime.dispatcher.running
    runtime.close()
    assert runtime.bus.state is BusState.CLOSED


def test_scheduler_failure_shows_up_as_bus_error(demo_model: LdfModel) -> None:
    runtime = make_runtime(demo_model, Role.SLAVE)  # a slave cannot send headers
    runtime.start(0)
    runtime.scheduler.run(demo_model.schedules["NormalTable"])  # type: ignore[union-attr]
    wait_until(lambda: state_of(runtime) is NetworkState.ERROR)
    events = collect(runtime, 1)
    assert events[0].kind is EventKind.BUS_ERROR
    assert events[0].network == 1
    assert isinstance(runtime.last_error, BusError)
    runtime.stop()
    assert state_of(runtime) is NetworkState.ERROR  # visible until a new start
    runtime.start(0)
    assert state_of(runtime) is NetworkState.RUNNING
    assert runtime.last_error is None
    runtime.close()


def test_stop_is_safe_in_any_state(demo_model: LdfModel) -> None:
    runtime = make_runtime(demo_model)
    runtime.stop()
    runtime.close()
    runtime.start(0)
    runtime.start(0)  # already running: no-op
    runtime.stop()
    runtime.stop()
    assert state_of(runtime) is NetworkState.CONNECTED
    runtime.close()


def test_drain_caps_batch_size(demo_model: LdfModel) -> None:
    runtime = make_runtime(demo_model)
    runtime.start(0)
    assert isinstance(runtime.bus, LinBus)
    for _ in range(30):
        runtime.bus.send_header(0x20)
    runtime.stop()
    sizes = []
    while batch := runtime.drain(8):
        sizes.append(len(batch))
    assert sizes == [8, 8, 8, 6]
    runtime.close()


def test_stop_keeps_the_channel_and_close_releases_it(demo_model: LdfModel) -> None:
    from bm_hw.vector import VectorXlBus
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    for _ in range(3):  # connect / disconnect several times in one process
        runtime = NetworkRuntime(lin_net(), VectorXlBus(api, ldf=demo_model), demo_model)
        runtime.responder.set_raw(0x20, b"\x01\x02")  # type: ignore[union-attr]
        for _ in range(2):
            runtime.start(0)
            assert api.activated
            runtime.stop()
            assert not api.activated
            assert api.port is not None  # Stop only stops monitoring
        runtime.close()
        assert api.port is None
        assert api.driver_refs == 0


def test_failing_deactivate_still_releases_the_channel_on_close(demo_model: LdfModel) -> None:
    from bm_hw.vector import VectorXlBus
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    runtime = NetworkRuntime(lin_net(), VectorXlBus(api, ldf=demo_model), demo_model)
    runtime.start(0)
    api.fail_on["deactivate_channel"] = 118
    with pytest.raises(Exception, match="deactivate"):
        runtime.stop()
    with pytest.raises(Exception, match="deactivate"):
        runtime.close()
    assert api.port is None
    assert api.driver_refs == 0
    api.fail_on.clear()
    again = NetworkRuntime(lin_net(), VectorXlBus(api, ldf=demo_model), demo_model)
    again.start(0)  # reconnect works in the same process
    again.close()
    assert api.port is None


# ====================================================================== Measurement


class Factory:
    """bus_factory for Measurement: simulated buses, failing for chosen network ids."""

    def __init__(self, model: LdfModel, fail: set[int] | None = None) -> None:
        self.model = model
        self.fail = fail or set()
        self.buses: dict[int, Bus[object, BusEvent]] = {}

    def __call__(self, net: NetworkDef, ldf: LdfModel | None) -> Bus:  # type: ignore[type-arg]
        if net.id in self.fail:
            raise BusError(f"{net.name} is in use by another application")
        bus = SimulatedBus(ldf or self.model)
        self.buses[net.id] = bus  # type: ignore[assignment]
        return bus


def measurement(
    model: LdfModel, *nets: NetworkDef, fail: set[int] | None = None
) -> tuple[Measurement, Factory]:
    factory = Factory(model, fail)
    return Measurement(MeasurementConfig(networks=nets), bus_factory=factory), factory


def test_connect_continues_after_failing_network(demo_model: LdfModel) -> None:
    m, factory = measurement(demo_model, lin_net(1), lin_net(2), lin_net(3), fail={2})
    report = m.connect()
    assert set(report.failed) == {2}
    assert "in use" in report.failed[2]
    assert m.state is MeasurementState.STOPPED
    assert m.runtime(1).state is NetworkState.CONNECTED
    assert m.runtime(3).state is NetworkState.CONNECTED
    assert 2 not in m.networks
    m.disconnect()
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    assert m.state is MeasurementState.IDLE


def test_validation_issues_block_connect(demo_model: LdfModel) -> None:
    same = ChannelRef("simulated", "virtual-1")
    m, factory = measurement(demo_model, lin_net(1, channel=same), lin_net(2, channel=same))
    with pytest.raises(NetworkSetupError, match="already used"):
        m.connect()
    assert factory.buses == {}


def test_bad_ldf_fails_only_that_network(demo_model: LdfModel) -> None:
    m, _ = measurement(demo_model, lin_net(1), lin_net(2, databases=("/missing/x.ldf",)))
    report = m.connect()
    assert set(report.failed) == {2}
    assert "LDF" in report.failed[2]
    m.disconnect()


def test_disabled_network_is_skipped(demo_model: LdfModel) -> None:
    m, factory = measurement(demo_model, lin_net(1), lin_net(2, enabled=False))
    m.connect()
    assert set(m.networks) == {1}
    assert set(factory.buses) == {1}
    m.disconnect()


def test_connect_claims_stop_releases_disconnect_forgets(demo_model: LdfModel) -> None:
    m, factory = measurement(demo_model, lin_net(1), lin_net(2))
    m.connect()
    assert all(bus.state is BusState.OPEN for bus in factory.buses.values())
    m.start()
    assert m.state is MeasurementState.RUNNING
    assert all(r.state is NetworkState.RUNNING for r in m.networks.values())
    m.stop()
    assert m.state is MeasurementState.STOPPED
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    m.start()  # Start again claims the channels again
    m.disconnect()
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    assert m.networks == {}


def test_disconnect_closes_even_if_stop_fails(demo_model: LdfModel) -> None:
    m, factory = measurement(demo_model, lin_net(1), lin_net(2))
    m.connect()
    m.start()

    def broken() -> None:
        raise BusError("cannot deactivate the channel")

    factory.buses[1]._do_stop = broken  # type: ignore[method-assign]
    with pytest.raises(BusError, match="deactivate"):
        m.disconnect()
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    assert m.state is MeasurementState.IDLE


def test_drain_merges_by_time_then_network(demo_model: LdfModel) -> None:
    m, _ = measurement(demo_model, lin_net(1), lin_net(2))
    m.connect()
    m.start()
    r1, r2 = m.runtime(1), m.runtime(2)
    r1.offset_us = r2.offset_us = 0
    r1.dispatcher.post(LinEvent(100, EventKind.MARKER))
    r1.dispatcher.post(LinEvent(300, EventKind.MARKER))
    r2.dispatcher.post(LinEvent(100, EventKind.MARKER))
    r2.dispatcher.post(LinEvent(200, EventKind.MARKER))
    events = [e for e in m.drain() if e.kind is EventKind.MARKER]
    assert [(e.t_us, e.network) for e in events] == [(100, 1), (100, 2), (200, 2), (300, 1)]
    assert [(e.t_us, e.network) for e in m.trace] == [(100, 1), (100, 2), (200, 2), (300, 1)]
    m.disconnect()


def test_start_offsets_follow_the_measurement_clock(demo_model: LdfModel) -> None:
    ticks = iter(range(0, 10_000_000_000, 1_000_000))  # each call: +1 ms

    def clock_ns() -> int:
        return next(ticks)

    factory = Factory(demo_model)
    m = Measurement(
        MeasurementConfig(networks=(lin_net(1), lin_net(2))),
        bus_factory=factory,
        clock_ns=clock_ns,
    )
    m.connect()
    m.start()
    assert m.runtime(1).offset_us < m.runtime(2).offset_us
    assert m.runtime(1).offset_us >= 0
    m.disconnect()


def test_runtime_failure_isolated(demo_model: LdfModel) -> None:
    m, factory = measurement(demo_model, lin_net(1), lin_net(2))
    m.connect()
    m.start()

    def explode(timeout_s: float) -> list[LinEvent]:
        raise BusError("driver gone")

    factory.buses[1]._do_read_events = explode  # type: ignore[method-assign]
    wait_until(lambda: m.runtime(1).state is NetworkState.ERROR)
    events = m.drain()
    errors = [e for e in events if e.kind is EventKind.BUS_ERROR]
    assert [e.network for e in errors] == [1]
    assert m.runtime(2).state is NetworkState.RUNNING
    assert m.state is MeasurementState.RUNNING
    m.disconnect()


def test_restart_clears_trace_and_stats(demo_model: LdfModel) -> None:
    m, factory = measurement(demo_model, lin_net(1))
    m.connect()
    m.start()
    bus = factory.buses[1]
    assert isinstance(bus, LinBus)
    bus.send_header(0x20)
    collect(m, 1)
    m.stop()
    m.drain()
    assert len(m.trace) == 1
    m.start(clear=False)
    assert len(m.trace) == 1
    m.stop()
    m.start()  # clear=True
    assert len(m.trace) == 0
    assert m.runtime(1).stats.snapshot().total_events == 0
    m.disconnect()


def test_measurement_end_to_end_two_lin_networks(demo_model: LdfModel) -> None:
    m, _ = measurement(demo_model, lin_net(1), lin_net(2))
    m.connect()
    for nid in (1, 2):
        m.runtime(nid).responder.simulate_nodes({"MasterECU"})  # type: ignore[union-attr]
    m.start()
    for nid in (1, 2):
        m.runtime(nid).scheduler.run(demo_model.schedules["NormalTable"])  # type: ignore[union-attr]
    collect(m, 24)
    m.stop()
    m.drain()
    assert {e.network for e in m.trace} == {1, 2}
    m.disconnect()


def test_connect_reports_bad_lin_state_without_raising(demo_model: LdfModel) -> None:
    from bm_core.config import LinNetworkState

    factory = Factory(demo_model, None)
    m = Measurement(
        MeasurementConfig(
            networks=(lin_net(1), lin_net(2)),
            lin_state={1: LinNetworkState(simulated_nodes=("Ghost",))},
        ),
        bus_factory=factory,
    )
    report = m.connect()  # a stale setup must not leave claimed channels behind a raise
    assert report.failed == {}
    assert "Ghost" in report.warnings[1]
    assert m.state is MeasurementState.STOPPED
    assert m.runtime(1).state is NetworkState.CONNECTED
    assert m.runtime(2).state is NetworkState.CONNECTED
    m.disconnect()


def test_reader_failing_at_start_ends_in_error(demo_model: LdfModel) -> None:
    for _ in range(20):  # the race only shows sometimes
        m, factory = measurement(demo_model, lin_net(1))
        m.connect()

        def explode(timeout_s: float) -> list[LinEvent]:
            raise BusError("driver gone")

        factory.buses[1]._do_read_events = explode  # type: ignore[method-assign]
        m.start()
        runtime = m.runtime(1)
        wait_until(lambda r=runtime: r.dispatcher.error is not None)  # type: ignore[misc]
        assert m.runtime(1).state is NetworkState.ERROR
        m.disconnect()


# ====================================================================== databases (phase 2)


def renamed_ldf(path: Path) -> str:
    """A copy of the sample LDF whose frame 0x30 is called LightValue2."""
    text = SAMPLE.read_text(encoding="utf-8")
    path.write_text(re.sub(r"\bLightValue\b", "LightValue2", text), encoding="utf-8")
    return str(path)


def test_runtime_database_merges_network_files(demo_model: LdfModel) -> None:
    m, _ = measurement(demo_model, lin_net(1, databases=(str(SAMPLE), str(SAMPLE))))
    report = m.connect()
    runtime = m.runtime(1)
    first = runtime.database.parts[0]
    assert isinstance(first, LdfDatabase)
    assert first.model() is runtime.ldf
    assert "is defined in" in report.warnings[1]
    assert m.databases()[1] is runtime.database
    m.disconnect()


def test_broken_second_database_is_a_warning(demo_model: LdfModel, tmp_path: Path) -> None:
    junk = tmp_path / "junk.ldf"
    junk.write_text("not an ldf", encoding="utf-8")
    m, _ = measurement(demo_model, lin_net(1, databases=(str(SAMPLE), str(junk))))
    report = m.connect()
    assert report.failed == {}
    assert "junk.ldf" in report.warnings[1]
    assert m.runtime(1).state is NetworkState.CONNECTED
    m.disconnect()


def test_reload_picks_up_new_order_while_running(demo_model: LdfModel, tmp_path: Path) -> None:
    a = str(SAMPLE)
    b = renamed_ldf(tmp_path / "renamed.ldf")
    m, _ = measurement(demo_model, lin_net(1, databases=(a, b)))
    m.connect()
    m.start()
    assert m.databases()[1].frame(FrameKey(0x30)).name == "LightValue"  # type: ignore[union-attr]
    issues = m.set_network_databases(1, (b, a))
    assert issues
    assert all(i.level is IssueLevel.WARNING for i in issues)  # duplicate ids only
    assert m.runtime(1).state is NetworkState.RUNNING
    assert m.databases()[1].frame(FrameKey(0x30)).name == "LightValue2"  # type: ignore[union-attr]
    assert m.config.network(1).databases == (b, a)  # type: ignore[union-attr]
    m.disconnect()


def test_reload_failure_keeps_old_database(demo_model: LdfModel, tmp_path: Path) -> None:
    copy = renamed_ldf(tmp_path / "copy.ldf")
    m, _ = measurement(demo_model, lin_net(1, databases=(copy,)))
    m.connect()
    m.start()
    old = m.databases()[1]
    Path(copy).unlink()
    issues = m.reload_databases(1)
    assert [i.level for i in issues] == [IssueLevel.ERROR]
    assert m.databases()[1].parts == old.parts  # type: ignore[attr-defined]
    assert m.runtime(1).state is NetworkState.RUNNING
    m.disconnect()


def test_reload_keeps_the_old_copy_of_a_file_that_now_fails(
    demo_model: LdfModel, tmp_path: Path
) -> None:
    copy = renamed_ldf(tmp_path / "copy.ldf")
    m, _ = measurement(demo_model, lin_net(1, databases=(str(SAMPLE), copy)))
    m.connect()
    Path(copy).write_text("broken now", encoding="utf-8")
    issues = m.reload_databases(1)
    assert [i.level for i in issues if i.level is IssueLevel.ERROR] == [IssueLevel.ERROR]
    sources = [p.source for p in m.runtime(1).database.parts]
    assert sources == [str(SAMPLE), copy]  # the old copy of the broken file stays in use
    m.disconnect()


# ====================================================================== CANoe-style (phase 4)


class RecordingFactory(Factory):
    """Simulated buses that record ``open``; ``fail_open`` ids refuse to open."""

    def __init__(
        self,
        model: LdfModel,
        *,
        fail_open: set[int] | None = None,
        virtual_nodes: list[str] | None = None,
    ) -> None:
        super().__init__(model)
        self.fail_open = fail_open or set()
        self.virtual_nodes = virtual_nodes
        self.opens: list[int] = []

    def __call__(self, net: NetworkDef, ldf: LdfModel | None) -> Bus:  # type: ignore[type-arg]
        bus = SimulatedBus(ldf or self.model, virtual_nodes=self.virtual_nodes)
        real_open = bus._do_open

        def recording_open(config: LinConfig) -> None:
            self.opens.append(net.id)
            if net.id in self.fail_open:
                raise BusError(f"{net.name} is in use by another application")
            real_open(config)

        bus._do_open = recording_open  # type: ignore[method-assign]
        self.buses[net.id] = bus  # type: ignore[assignment]
        return bus


def canoe(model: LdfModel, *nets: NetworkDef, **kw: object) -> tuple[Measurement, RecordingFactory]:
    factory = RecordingFactory(model, **kw)  # type: ignore[arg-type]
    return Measurement(MeasurementConfig(networks=nets), bus_factory=factory), factory


def test_prepare_opens_no_channel(demo_model: LdfModel) -> None:
    m, factory = canoe(demo_model, lin_net(1), lin_net(2))
    report = m.prepare()
    assert report.failed == {}
    assert set(m.networks) == {1, 2}
    assert factory.opens == []
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    assert m.state is MeasurementState.STOPPED
    assert m.runtime(1).state is NetworkState.DISCONNECTED


def test_stop_releases_every_channel_and_keeps_runtimes(demo_model: LdfModel) -> None:
    m, factory = canoe(demo_model, lin_net(1), lin_net(2))
    m.prepare()
    m.runtime(1).responder.set_raw(0x30, b"\x01\x02\x03")  # type: ignore[union-attr]
    m.start()
    assert m.state is MeasurementState.RUNNING
    assert all(bus.state is BusState.RUNNING for bus in factory.buses.values())
    m.stop()
    assert m.state is MeasurementState.STOPPED
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    assert set(m.networks) == {1, 2}
    state = m.runtime(1).responder.state(0x30)  # type: ignore[union-attr]
    assert state is not None
    assert state.data == b"\x01\x02\x03"
    assert m.runtime(1).state is NetworkState.DISCONNECTED


def test_start_reports_network_that_cannot_open_and_runs_others(demo_model: LdfModel) -> None:
    m, factory = canoe(demo_model, lin_net(1), lin_net(2), fail_open={2})
    m.prepare()
    report = m.start()
    assert set(report.failed) == {2}
    assert "in use" in report.failed[2]
    assert m.state is MeasurementState.RUNNING
    assert m.runtime(1).state is NetworkState.RUNNING
    assert m.runtime(2).state is NetworkState.ERROR
    m.stop()
    factory.fail_open.clear()
    report = m.start()  # the next Start tries the failed network again
    assert report.failed == {}
    assert m.runtime(2).state is NetworkState.RUNNING
    m.stop()


def test_stop_closes_bus_even_if_deactivate_fails(demo_model: LdfModel) -> None:
    m, factory = canoe(demo_model, lin_net(1), lin_net(2))
    m.start()  # Start prepares on its own

    def broken() -> None:
        raise BusError("cannot deactivate the channel")

    factory.buses[1]._do_stop = broken  # type: ignore[method-assign]
    with pytest.raises(BusError, match="deactivate"):
        m.stop()
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())
    assert m.state is MeasurementState.STOPPED


def test_responder_rows_edited_while_stopped_apply_at_next_start(demo_model: LdfModel) -> None:
    m, factory = canoe(demo_model, lin_net(1, Role.SLAVE), virtual_nodes=["SeatCtrl"])
    m.start()
    m.stop()
    m.runtime(1).responder.set_raw(0x30, b"\x0a\x0b\x0c")  # type: ignore[union-attr]
    m.start()
    factory.buses[1].inject_header(0x30)  # type: ignore[attr-defined]
    events = [e for e in collect(m, 1) if isinstance(e, LinEvent)]
    assert events
    assert events[0].data == b"\x0a\x0b\x0c"
    assert events[0].direction is Direction.TX
    m.stop()


def test_restart_after_stop_reopens_channels(demo_model: LdfModel) -> None:
    m, factory = canoe(demo_model, lin_net(1), lin_net(2))
    for _ in range(3):
        m.start()
        bus = factory.buses[1]
        assert isinstance(bus, LinBus)
        bus.send_header(0x20)
        assert collect(m, 1)
        m.stop()
    assert factory.opens == [1, 2] * 3
    assert all(bus.state is BusState.CLOSED for bus in factory.buses.values())


# ====================================================================== CAN (phase 3)


def can_net(nid: int, channel: str, **params: object) -> NetworkDef:
    return NetworkDef(
        nid, f"CAN{nid}", BusKind.CAN, ChannelRef("simulated", channel), CanParams(**params)
    )


def _unique_vcan() -> str:
    return f"vcan-test-{uuid.uuid4().hex}"


def test_can_and_lin_networks_run_together() -> None:
    m = Measurement(MeasurementConfig(networks=(lin_net(1), can_net(2, _unique_vcan()))))
    report = m.connect()
    assert report.failed == {}
    m.start()
    lin = m.runtime(1).bus
    assert isinstance(lin, LinBus)
    lin.send_header(0x20)
    m.runtime(2).send(CanTx(0x1A0, bytes(8)))
    got: list[BusEvent] = []
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not (
        any(isinstance(e, CanEvent) for e in got) and any(isinstance(e, LinEvent) for e in got)
    ):
        got.extend(m.drain())
        time.sleep(0.005)
    m.disconnect()
    can = [e for e in got if isinstance(e, CanEvent)]
    assert can
    assert can[0].network == 2
    assert can[0].direction is Direction.TX
    assert can[0].can_id == 0x1A0
    assert any(isinstance(e, LinEvent) and e.network == 1 for e in got)
    times = [e.t_us for e in got]
    assert times == sorted(times)


def test_stop_halts_cyclic_frames_and_releases_port() -> None:
    m = Measurement(MeasurementConfig(networks=(can_net(1, _unique_vcan()),)))
    m.connect()
    m.start()
    runtime = m.runtime(1)
    assert runtime.cyclic is not None
    handle = runtime.cyclic.add(CanTx(0x123, b"\x01"), 5)
    assert len(collect(m, 3)) >= 3
    m.stop()
    m.drain()
    time.sleep(0.05)
    assert m.drain() == []
    assert runtime.bus.state is BusState.CLOSED
    m.start()
    time.sleep(0.05)
    assert [e for e in m.drain() if isinstance(e, CanEvent)] == []
    runtime.cyclic.set_enabled(handle, True)
    assert collect(m, 1)
    m.disconnect()


def test_listen_only_network_cannot_send() -> None:
    m = Measurement(MeasurementConfig(networks=(can_net(1, _unique_vcan(), listen_only=True),)))
    m.connect()
    m.start()
    with pytest.raises(BusError, match="listen-only"):
        m.runtime(1).send(CanTx(0x100))
    m.disconnect()


def test_cyclic_row_rejected_by_bus_rules_is_switched_off_only() -> None:
    m = Measurement(MeasurementConfig(networks=(can_net(1, _unique_vcan()),)))
    m.connect()
    m.start()
    runtime = m.runtime(1)
    assert runtime.cyclic is not None
    handle = runtime.cyclic.add(CanTx(0x100, bytes(12), fd=True), 5)  # FD on a classic channel
    wait_until(lambda: not runtime.cyclic.enabled(handle))  # type: ignore[union-attr]
    assert runtime.state is NetworkState.RUNNING
    m.disconnect()


def test_cyclic_send_failing_in_the_driver_marks_the_network_failed() -> None:
    m = Measurement(MeasurementConfig(networks=(can_net(1, _unique_vcan()),)))
    m.connect()
    m.start()
    runtime = m.runtime(1)

    def broken(tx: CanTx) -> None:
        raise OSError("device unplugged")

    runtime.bus._do_send = broken  # type: ignore[attr-defined]
    assert runtime.cyclic is not None
    runtime.cyclic.add(CanTx(0x100, b"\x01"), 5)
    wait_until(lambda: runtime.state is NetworkState.ERROR)
    assert "unplugged" in str(runtime.last_error)
    m.disconnect()


def test_offset_taken_at_bus_start(demo_model: LdfModel) -> None:
    now = [0]

    def clock_ns() -> int:
        now[0] += 5_000_000  # each call: +5 ms
        return now[0]

    started_at: dict[int, int] = {}
    factory = Factory(demo_model)

    def recording(net: NetworkDef, ldf: LdfModel | None) -> Bus:  # type: ignore[type-arg]
        bus = factory(net, ldf)
        real_start = bus._do_start  # type: ignore[attr-defined]

        def start() -> None:
            started_at[net.id] = now[0]
            real_start()

        bus._do_start = start  # type: ignore[attr-defined]
        return bus

    m = Measurement(
        MeasurementConfig(networks=(lin_net(1), lin_net(2))),
        bus_factory=recording,
        clock_ns=clock_ns,
    )
    m.connect()
    for nid in (1, 2):  # restoring the responder takes time before the bus starts
        responder = m.runtime(nid).responder
        assert responder is not None
        real_apply = responder.apply_all

        def slow_apply(real: Callable[[], None] = real_apply) -> None:
            now[0] += 7_000_000
            real()

        responder.apply_all = slow_apply  # type: ignore[method-assign]
    t0 = now[0] + 5_000_000  # the first clock read inside start()
    m.start()
    for nid in (1, 2):
        assert m.runtime(nid).offset_us == (started_at[nid] - t0) // 1000
    assert m.runtime(1).offset_us < m.runtime(2).offset_us
    m.disconnect()


def test_prepare_keeps_the_old_config_when_validation_fails(demo_model: LdfModel) -> None:
    same = ChannelRef("simulated", "virtual-1")
    good = MeasurementConfig(networks=(lin_net(1),))
    m, _factory = canoe(demo_model, lin_net(1))
    m.config = good
    m.prepare()
    clash = MeasurementConfig(
        networks=(lin_net(1, channel=same), lin_net(2, channel=same)),
    )
    with pytest.raises(NetworkSetupError):
        m.prepare(clash)
    assert m.config == good
    m.disconnect()
