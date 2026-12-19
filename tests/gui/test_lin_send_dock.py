"""LIN Send dock (was Responder): the frames the app puts on the LIN bus."""

import contextlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox

from bm_app.measurement import NetworkRuntime
from bm_core.bus import ChannelInfo
from bm_core.types import Fault, Role
from bm_gui.lin_send_dock import LinSendDock, parse_hex_bytes, parse_value

from .support import sim_measurement

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


_OPEN: list[tuple[LinSendDock, object]] = []


@pytest.fixture(autouse=True)
def _close_docks() -> Iterator[None]:
    """Close the docks and release the buses: leftovers upset later offscreen tests."""
    yield
    while _OPEN:
        dock, measurement = _OPEN.pop()
        dock.set_runtime(None)
        dock.deleteLater()
        with contextlib.suppress(Exception):
            measurement.disconnect()  # type: ignore[attr-defined]


def make(role: Role = Role.MASTER) -> tuple[LinSendDock, NetworkRuntime]:
    measurement = sim_measurement(role)
    runtime = measurement.runtime(1)
    dock = LinSendDock()
    dock.set_runtime(runtime)
    _OPEN.append((dock, measurement))
    return dock, runtime


def check_node(dock: LinSendDock, name: str) -> None:
    for i in range(dock._nodes.count()):
        item = dock._nodes.item(i)
        if item is not None and item.text() == name:
            item.setCheckState(Qt.CheckState.Checked)
            return
    raise AssertionError(f"node {name} not listed")


def first_slave(runtime: NetworkRuntime) -> str:
    assert runtime.ldf is not None
    return runtime.ldf.slaves[0].name


def test_parsers() -> None:
    assert parse_hex_bytes("4A 55 93") == bytes([0x4A, 0x55, 0x93])
    assert parse_hex_bytes("0x4a,0x55") == bytes([0x4A, 0x55])
    for bad in ("", "ZZ", "00 " * 9):
        try:
            parse_hex_bytes(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should be refused")
    assert parse_value("12") == 12
    assert parse_value("0x10") == 16
    assert parse_value("3.5") == 3.5
    assert parse_value("Eco") == "Eco"


def test_simulating_a_node_fills_the_table(qapp: QApplication) -> None:
    dock, runtime = make()
    assert dock._table.rowCount() == 0
    node = first_slave(runtime)
    check_node(dock, node)
    assert node in runtime.responder.simulated_nodes
    assert dock._table.rowCount() >= 1
    node_item = dock._table.item(0, 3)
    assert node_item is not None
    assert node_item.text() == node


def test_editing_data_and_enable_reach_the_responder(qapp: QApplication) -> None:
    dock, runtime = make()
    check_node(dock, first_slave(runtime))
    frame_id = runtime.responder.states()[0].frame_id
    length = len(runtime.responder.states()[0].data)
    data_item = dock._table.item(0, 4)
    assert data_item is not None
    data_item.setText(" ".join(["AB"] * length))
    state = runtime.responder.state(frame_id)
    assert state is not None
    assert state.data == bytes([0xAB] * length)
    on_item = dock._table.item(0, 0)
    assert on_item is not None
    on_item.setCheckState(Qt.CheckState.Unchecked)
    state = runtime.responder.state(frame_id)
    assert state is not None
    assert not state.enabled


def test_bad_data_is_refused_and_table_restored(qapp: QApplication) -> None:
    dock, runtime = make()
    check_node(dock, first_slave(runtime))
    before = runtime.responder.states()[0].data
    data_item = dock._table.item(0, 4)
    assert data_item is not None
    data_item.setText("not hex")
    assert runtime.responder.states()[0].data == before
    assert dock._hint.text() != ""
    restored = dock._table.item(0, 4)
    assert restored is not None
    assert restored.text() == before.hex(" ").upper()


def test_fault_combo(qapp: QApplication) -> None:
    dock, runtime = make()
    check_node(dock, first_slave(runtime))
    frame_id = runtime.responder.states()[0].frame_id
    combo = dock._table.cellWidget(0, 5)
    assert isinstance(combo, QComboBox)
    combo.setCurrentIndex(2)
    state = runtime.responder.state(frame_id)
    assert state is not None
    assert state.fault is Fault.WRONG_CHECKSUM
    combo.setCurrentIndex(0)
    state = runtime.responder.state(frame_id)
    assert state is not None
    assert state.fault is None


def test_signal_edit_changes_the_response(qapp: QApplication) -> None:
    dock, runtime = make()
    check_node(dock, "LightSensor")  # LightValue (0x30) starts with Light_Lux, a physical signal
    row = next(r for r in range(dock._table.rowCount()) if dock._frame_id_of_row(r) == 0x30)
    dock._table.selectRow(row)
    name_item = dock._signals.item(0, 0)
    value_item = dock._signals.item(0, 1)
    assert name_item is not None
    assert value_item is not None
    assert name_item.text() == "Light_Lux"
    before = runtime.responder.state(0x30)
    assert before is not None
    value_item.setText("1000")
    after = runtime.responder.state(0x30)
    assert after is not None
    assert after.data != before.data
    lux = next(s for s in runtime.responder.decoded(0x30) if s.name == "Light_Lux")
    assert lux.physical == 1000
    # a value the signal cannot hold is refused and the response stays as it was
    value_item = dock._signals.item(0, 1)
    assert value_item is not None
    value_item.setText("not a number")
    still = runtime.responder.state(0x30)
    assert still is not None
    assert still.data == after.data


def test_add_and_remove_response(qapp: QApplication) -> None:
    dock, runtime = make()
    dock._add_id.setValue(0x2A)
    dock.add_response()
    assert runtime.responder.state(0x2A) is not None
    assert dock.selected_frame_id() == 0x2A
    dock.remove_selected()
    assert runtime.responder.state(0x2A) is None


def test_slave_cannot_simulate_master(qapp: QApplication) -> None:
    dock, runtime = make(Role.SLAVE)
    assert runtime.ldf is not None
    check_node(dock, runtime.ldf.master.name)
    assert "master" in dock._hint.text().lower()
    assert not runtime.responder.simulated_nodes


def test_lin_send_dock_follows_selected_network(qapp: QApplication) -> None:
    from bm_app.measurement import Measurement

    from .support import sim_config, sim_network

    m = Measurement(sim_config(sim_network(1), sim_network(2, "virtual-1", role=Role.SLAVE)))
    m.prepare()
    dock = LinSendDock()
    dock.set_measurement(m)
    assert dock._runtime is m.runtime(1)
    dock.network_picker.combo.setCurrentIndex(1)
    assert dock._runtime is m.runtime(2)
    assert dock._nodes.count() > 0  # the LDF nodes of LIN2


def test_item_changed_on_a_half_built_row_is_ignored(qapp: QApplication) -> None:
    """A row still being filled has no ID cell yet; that must not raise (it printed a
    traceback to the console while the table was rebuilt)."""
    from PySide6.QtWidgets import QTableWidgetItem

    dock, _runtime = make()
    dock._table.setRowCount(1)
    item = QTableWidgetItem("")
    dock._table.setItem(0, 0, item)  # no ID cell on this row
    dock._busy = False
    dock._on_table_item_changed(item)  # must not raise
    assert dock._frame_id_of_row(0) is None
