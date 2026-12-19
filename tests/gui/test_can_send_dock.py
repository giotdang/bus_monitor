"""Phase 5, task 5.3: the CAN Send dock (offscreen)."""

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from bm_app.measurement import Measurement
from bm_core.config import CanSendRow
from bm_gui.can_send_dock import CanSendDock

from .support import DBC, can_measurement, can_network, sim_network

ROW = CanSendRow(can_id=0x1A0, data=bytes(8))


def make(measurement: Measurement, rows: tuple[CanSendRow, ...] = ()) -> CanSendDock:
    dock = CanSendDock()
    net_id = next(iter(measurement.networks))
    dock.set_config({net_id: rows} if rows else {})
    dock.set_measurement(measurement)
    return dock


def cell(dock: CanSendDock, row: int, column: int) -> str:
    item = dock.table.item(row, column)
    assert item is not None
    return item.text()


def set_cell(dock: CanSendDock, row: int, column: int, text: str) -> None:
    item = dock.table.item(row, column)
    assert item is not None
    item.setText(text)


def test_picker_lists_only_can_networks(qapp: QApplication) -> None:
    measurement = can_measurement(sim_network(1), can_network(2))
    dock = make(measurement)
    assert dock.picker.combo.count() == 1
    assert dock.picker.combo.currentText() == "CAN2"
    measurement.disconnect()


def test_add_row_and_edit_data(qapp: QApplication) -> None:
    measurement = can_measurement()
    dock = make(measurement)
    dock.add_row()
    set_cell(dock, 0, dock.COL_DATA, "01 02 03")
    rows = dock.config_rows()[next(iter(measurement.networks))]
    measurement.disconnect()
    assert rows[0].data == bytes((1, 2, 3))


def test_invalid_data_shows_hint_and_keeps_old_value(qapp: QApplication) -> None:
    measurement = can_measurement()
    dock = make(measurement, (ROW,))
    set_cell(dock, 0, dock.COL_DATA, "zz")
    hint = dock.hint.text()
    rows = dock.config_rows()[next(iter(measurement.networks))]
    measurement.disconnect()
    assert hint
    assert rows[0].data == bytes(8)
    assert cell(dock, 0, dock.COL_DATA) == "00 00 00 00 00 00 00 00"


def test_send_disabled_while_stopped(qapp: QApplication) -> None:
    measurement = can_measurement()
    dock = make(measurement, (ROW,))
    button = dock.table.cellWidget(0, dock.COL_SEND)
    hint = dock.hint.text()
    measurement.disconnect()
    assert button is not None
    assert button.isEnabled() is False
    assert "Start the measurement" in hint


def test_send_works_while_running(qapp: QApplication) -> None:
    measurement = can_measurement(start=True)
    dock = make(measurement, (ROW,))
    button = dock.table.cellWidget(0, dock.COL_SEND)
    assert button is not None
    assert button.isEnabled()
    dock.send_row(0)
    got = []
    deadline = time.monotonic() + 3
    while not got and time.monotonic() < deadline:
        got = [e for e in measurement.drain() if getattr(e, "can_id", None) == 0x1A0]
        time.sleep(0.005)
    measurement.disconnect()
    assert got


def test_listen_only_disables_the_dock(qapp: QApplication) -> None:
    measurement = can_measurement(can_network(2, listen_only=True), start=True)
    dock = make(measurement, (ROW,))
    enabled, hint = dock.table.isEnabled(), dock.hint.text()
    measurement.disconnect()
    assert enabled is False
    assert "Listen only" in hint


def test_fd_columns_need_an_fd_network(qapp: QApplication) -> None:
    plain = can_measurement()
    dock = make(plain, (ROW,))
    item = dock.table.item(0, dock.COL_FD)
    assert item is not None
    assert not item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    plain.disconnect()

    fd = can_measurement(can_network(3, fd=True, data_bitrate=2_000_000), start=False)
    dock = CanSendDock()
    dock.set_config({3: (CanSendRow(can_id=0x300, fd=True, data=bytes(64)),)})
    dock.set_measurement(fd)
    item = dock.table.item(0, dock.COL_FD)
    assert item is not None
    assert item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert cell(dock, 0, dock.COL_LEN) == "64"
    fd.disconnect()


def test_signals_table_shows_and_edits(qapp: QApplication) -> None:
    measurement = can_measurement(can_network(2, databases=(str(DBC),)))
    dock = make(measurement, (CanSendRow(name="BodyStatus", can_id=0x1A0, data=bytes(8)),))
    dock.table.selectRow(0)
    names = [dock.signals_table.item(r, 0).text() for r in range(dock.signals_table.rowCount())]  # type: ignore[union-attr]
    assert "Speed" in names
    value = dock.signals_table.item(names.index("Speed"), 1)
    assert value is not None
    value.setText("100")
    rows = dock.config_rows()[2]
    shown = [
        dock.signals_table.item(r, 1).text()  # type: ignore[union-attr]
        for r in range(dock.signals_table.rowCount())
    ]
    measurement.disconnect()
    assert rows[0].data[:2] == bytes([0x10, 0x27])
    assert any("100" in text for text in shown)


def test_cyclic_row_rejected_by_the_bus_is_shown(qapp: QApplication) -> None:
    """A row the bus refuses loses its tick and says why (Review Focus 5)."""
    measurement = can_measurement(can_network(2, listen_only=True), start=True)
    dock = CanSendDock()
    dock.set_config({2: (CanSendRow(can_id=0x1A0, data=bytes(8), cycle_ms=10, enabled=True),)})
    dock.set_measurement(measurement)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and "listen-only" not in dock.hint.text():
        dock._poll()
        time.sleep(0.01)
    item = dock.table.item(0, dock.COL_ON)
    hint = dock.hint.text()
    measurement.disconnect()
    assert item is not None
    assert item.checkState() is Qt.CheckState.Unchecked
    assert "listen-only" in hint


def test_rows_are_kept_per_network(qapp: QApplication) -> None:
    measurement = can_measurement(can_network(2), can_network(3))
    dock = CanSendDock()
    dock.set_config({2: (CanSendRow(can_id=0x111, data=bytes(8)),), 3: (CanSendRow(can_id=0x222),)})
    dock.set_measurement(measurement)
    first = cell(dock, 0, dock.COL_ID)
    dock.picker.combo.setCurrentIndex(1)
    second = cell(dock, 0, dock.COL_ID)
    dock.picker.combo.setCurrentIndex(0)
    back = cell(dock, 0, dock.COL_ID)
    rows = dock.config_rows()
    measurement.disconnect()
    assert (first, second, back) == ("0x111", "0x222", "0x111")
    assert set(rows) == {2, 3}


def test_enable_needs_a_cycle(qapp: QApplication) -> None:
    measurement = can_measurement()
    dock = make(measurement, (ROW,))
    item = dock.table.item(0, dock.COL_ON)
    assert item is not None
    item.setCheckState(Qt.CheckState.Checked)
    hint = dock.hint.text()
    rows = dock.config_rows()[next(iter(measurement.networks))]
    measurement.disconnect()
    assert rows[0].enabled is False
    assert "cycle" in hint


def test_fd_data_accepts_64_bytes(qapp: QApplication) -> None:
    measurement = can_measurement(can_network(2, fd=True, data_bitrate=2_000_000))
    dock = make(measurement, (CanSendRow(can_id=0x300, fd=True, data=bytes(8)),))
    set_cell(dock, 0, dock.COL_DATA, " ".join(["AA"] * 64))
    rows = dock.config_rows()[2]
    length = cell(dock, 0, dock.COL_LEN)
    measurement.disconnect()
    assert len(rows[0].data) == 64
    assert length == "64"


def test_data_cell_refuses_an_invalid_fd_length(qapp: QApplication) -> None:
    measurement = can_measurement(can_network(2, fd=True, data_bitrate=2_000_000))
    dock = make(measurement, (CanSendRow(can_id=0x300, fd=True, data=bytes(8)),))
    set_cell(dock, 0, dock.COL_DATA, " ".join(["AA"] * 9))
    hint = dock.hint.text()
    rows = dock.config_rows()[2]
    measurement.disconnect()
    assert len(rows[0].data) == 8
    assert "length" in hint.lower()


def test_id_cell_reads_hex_without_a_prefix(qapp: QApplication) -> None:
    measurement = can_measurement()
    dock = make(measurement, (ROW,))
    set_cell(dock, 0, dock.COL_ID, "500")
    rows = dock.config_rows()[next(iter(measurement.networks))]
    measurement.disconnect()
    assert rows[0].can_id == 0x500


def test_fd_can_be_unticked_on_a_classic_network(qapp: QApplication) -> None:
    measurement = can_measurement()
    dock = make(measurement, (CanSendRow(can_id=0x300, fd=True, data=bytes(8)),))
    item = dock.table.item(0, dock.COL_FD)
    assert item is not None
    assert item.flags() & Qt.ItemFlag.ItemIsUserCheckable  # an FD row can always go classic
    item.setCheckState(Qt.CheckState.Unchecked)
    rows = dock.config_rows()[next(iter(measurement.networks))]
    measurement.disconnect()
    assert rows[0].fd is False
