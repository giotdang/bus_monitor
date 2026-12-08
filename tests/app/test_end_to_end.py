"""Phase 1 gate: load an LDF, run its schedule on the simulator, read decoded signals."""

import time

import pytest

from lin_app.registry import create_bus
from lin_app.session import Session
from lin_core.codec import decode
from lin_core.ldf import LdfModel
from lin_core.types import BusConfig, Direction, EventKind, Role


def test_master_runs_the_ldf_schedule_and_trace_decodes(demo_model: LdfModel) -> None:
    config = BusConfig(channel="sim:0", role=Role.MASTER, baudrate=demo_model.baudrate)
    session = Session(create_bus("simulated", demo_model), config, demo_model)
    # The app plays the master (and answers its own frames); both slaves are virtual ECUs.
    session.responder.simulate_nodes({"MasterECU"})
    session.responder.set_signals(
        "MasterCmd", {"Cmd_Mode": "Eco", "Cmd_Counter": 5, "Cmd_Brightness": 50.0}
    )
    with session:
        session.scheduler.run(demo_model.schedules["NormalTable"])  # 6 slots, 60 ms cycle
        deadline = time.monotonic() + 5
        while len(session.trace) < 24 and time.monotonic() < deadline:
            session.drain()
            time.sleep(0.01)
        session.scheduler.stop()
    session.drain()
    assert len(session.trace) >= 24

    events = list(session.trace)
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
        period = session.stats.by_id[frame_id].mean_period_us
        assert period == pytest.approx(60_000, rel=0.1), hex(frame_id)
    assert session.stats.snapshot().errors == 0
