"""Phase 5, task 5.4: the CAN Send dock inside the main window."""

from pathlib import Path

from PySide6.QtWidgets import QApplication

from bm_app.workspace import Workspace
from bm_core.config import CanSendRow, MeasurementConfig
from bm_gui.main_window import MainWindow

from .support import can_network, sim_network


def workspace(
    *nets: object, can_send: dict[int, tuple[CanSendRow, ...]] | None = None
) -> Workspace:
    return Workspace(
        MeasurementConfig(networks=tuple(nets), can_send=can_send or {})  # type: ignore[arg-type]
    )


def test_can_send_dock_exists(qapp: QApplication) -> None:
    window = MainWindow(workspace(sim_network(1), can_network(2)))
    assert "CAN Send" in window.docks
    assert window.can_send_dock is window.docks["CAN Send"].widget()
    window.close()


def test_save_writes_can_send_rows(qapp: QApplication, tmp_path: Path) -> None:
    window = MainWindow(workspace(can_network(2)))
    dock = window.can_send_dock
    dock.add_row()
    item = dock.table.item(0, dock.COL_ID)
    assert item is not None
    item.setText("0x1A0")
    target = tmp_path / "rows.bmcfg"
    assert window._save_to(target)
    window.close()
    saved = Workspace.open(target).config
    assert saved.can_send[2][0].can_id == 0x1A0


def test_open_fills_the_dock(qapp: QApplication, tmp_path: Path) -> None:
    net = can_network(2)
    target = tmp_path / "rows.bmcfg"
    Workspace(
        MeasurementConfig(networks=(net,), can_send={2: (CanSendRow(can_id=0x111, data=bytes(8)),)})
    ).save_as(target)
    window = MainWindow(workspace(can_network(3)))
    assert window.open_path(target)
    assert window.can_send_dock.table.rowCount() == 1
    item = window.can_send_dock.table.item(0, window.can_send_dock.COL_ID)
    assert item is not None
    assert item.text() == "0x111"
    window.close()


def test_open_can_send_selects_the_network(qapp: QApplication) -> None:
    window = MainWindow(workspace(can_network(2), can_network(3)))
    window.show_can_send(3)
    assert window.can_send_dock.picker.combo.currentData() == 3
    assert window.docks["CAN Send"].isVisibleTo(window)
    window.close()


def test_stop_then_start_keeps_the_rows_sending(qapp: QApplication) -> None:
    import time

    from PySide6.QtCore import Qt

    window = MainWindow(workspace(can_network(2)))
    dock = window.can_send_dock
    dock.add_row()
    item = dock.table.item(0, dock.COL_ID)
    assert item is not None
    item.setText("0x1A0")
    cycle = dock.table.item(0, dock.COL_CYCLE)
    assert cycle is not None
    cycle.setText("10")
    window.start_measurement()
    on = dock.table.item(0, dock.COL_ON)
    assert on is not None
    on.setCheckState(Qt.CheckState.Checked)
    window.stop_measurement()
    dock._poll()
    assert dock.config_rows()[2][0].enabled is True  # Stop must not clear the tick
    window.start_measurement()
    got = []
    deadline = time.monotonic() + 3
    assert window.measurement is not None
    while not got and time.monotonic() < deadline:
        got = [e for e in window.measurement.drain() if getattr(e, "can_id", None) == 0x1A0]
        time.sleep(0.01)
    window.stop_measurement()
    window.close()
    assert got, "no frame after Stop then Start"
