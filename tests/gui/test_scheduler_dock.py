"""Task 2.5: Scheduler dock (offscreen)."""

import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from bm_app.connection import ConnectionRequest, open_measurement
from bm_app.measurement import NetworkRuntime
from bm_core.bus import ChannelInfo
from bm_core.types import LinVersion, Role
from bm_gui.scheduler_dock import SchedulerDock

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def make(role: Role) -> tuple[SchedulerDock, NetworkRuntime]:
    session = open_measurement(
        ConnectionRequest(SIM, role, 19200, LinVersion.V2_2, SAMPLE)
    ).runtime(1)
    dock = SchedulerDock()
    dock.set_runtime(session)
    return dock, session


def test_lists_ldf_tables_and_slots(qapp: QApplication) -> None:
    dock, _ = make(Role.MASTER)
    table = dock.selected_table()
    assert table is not None
    assert dock._slots.rowCount() == len(table.slots)
    item = dock._slots.item(0, 2)
    assert item is not None
    assert item.text().startswith("0x")


def test_controls_need_a_running_master(qapp: QApplication) -> None:
    dock, session = make(Role.MASTER)
    assert not dock._run.isEnabled()  # not started yet
    session.start()
    dock.refresh()
    assert dock._run.isEnabled()
    session.close()


def test_slave_role_cannot_run_schedule(qapp: QApplication) -> None:
    dock, session = make(Role.SLAVE)
    session.start()
    dock.refresh()
    assert not dock._run.isEnabled()
    assert "Master" in dock._hint.text()
    session.close()


def test_run_sends_headers_and_shows_jitter(qapp: QApplication) -> None:
    dock, session = make(Role.MASTER)
    session.start()
    dock.run_selected()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and session.scheduler.stats.summary() is None:
        time.sleep(0.02)
    dock.refresh()
    assert "headers" in dock._jitter.text()
    assert dock._stop.isEnabled()
    assert dock._run.text() == "Switch"
    dock.stop_schedule()
    assert not session.scheduler.running
    session.close()


def test_add_periodic_table_and_select_it(qapp: QApplication) -> None:
    dock, _ = make(Role.MASTER)
    dock._frame_id.setValue(0x10)
    dock._period.setValue(20)
    dock.add_periodic()
    table = dock.selected_table()
    assert table is not None
    assert table.slots[0].frame_id == 0x10
    assert table.slots[0].delay_ms == 20
    assert dock._slots.rowCount() == 1


def test_not_connected_message(qapp: QApplication) -> None:
    dock = SchedulerDock()
    assert dock.selected_table() is None
    assert "Not connected" in dock._hint.text()
