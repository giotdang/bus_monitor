"""Phase 1 gate: load an LDF, run its schedule on the simulator, read decoded signals."""

import time

import pytest

from bm_app.measurement import Measurement
from bm_core.codec import decode
from bm_core.config import MeasurementConfig
from bm_core.ldf import LdfModel
from bm_core.network import BusKind, ChannelRef, LinParams, NetworkDef
from bm_core.types import Direction, EventKind, LinEvent, Role

from .conftest import SAMPLE


def test_master_runs_the_ldf_schedule_and_trace_decodes(demo_model: LdfModel) -> None:
    net = NetworkDef(
        id=1,
        name="LIN1",
        kind=BusKind.LIN,
        channel=ChannelRef("simulated", "virtual-0"),
        params=LinParams(Role.MASTER, demo_model.baudrate),
        databases=(str(SAMPLE),),
    )
    measurement = Measurement(MeasurementConfig(networks=(net,)))
    assert not measurement.connect().failed
    runtime = measurement.runtime(1)
    assert runtime.responder is not None
    assert runtime.scheduler is not None
    # The app plays the master (and answers its own frames); both slaves are virtual ECUs.
    runtime.responder.simulate_nodes({"MasterECU"})
    runtime.responder.set_signals(
        "MasterCmd", {"Cmd_Mode": "Eco", "Cmd_Counter": 5, "Cmd_Brightness": 50.0}
    )
    measurement.start()
    runtime.scheduler.run(demo_model.schedules["NormalTable"])  # 6 slots, 60 ms cycle
    deadline = time.monotonic() + 5
    while len(measurement.trace) < 24 and time.monotonic() < deadline:
        measurement.drain()
        time.sleep(0.01)
    runtime.scheduler.stop()
    measurement.disconnect()
    measurement.drain()
    assert len(measurement.trace) >= 24

    events = [e for e in measurement.trace if isinstance(e, LinEvent)]
    assert all(e.kind is EventKind.FRAME for e in events)

    cmd = next(e for e in events if e.frame_id == 0x10)
    assert cmd.direction is Direction.TX
    decoded = {d.name: d.display for d in decode(demo_model.frame(0x10), cmd.data)}
    assert decoded == {"Cmd_Mode": "Eco", "Cmd_Counter": "5", "Cmd_Brightness": "50 %"}

    seat = next(e for e in events if e.frame_id == 0x20)
    assert seat.direction is Direction.RX
    decoded = {d.name: d.display for d in decode(demo_model.frame(0x20), seat.data)}
    assert decoded["Seat_Position"] == "Invalid"  # init value 0xFFFF
    assert decoded["Seat_Motor"] == "Stopped"

    # Every ID appears once per 60 ms cycle; the measured period matches within 10 %.
    for frame_id in (0x10, 0x11, 0x12, 0x20, 0x21, 0x30):
        period = runtime.stats.by_id[frame_id].mean_period_us
        assert period == pytest.approx(60_000, rel=0.1), hex(frame_id)
    assert runtime.stats.snapshot().errors == 0
