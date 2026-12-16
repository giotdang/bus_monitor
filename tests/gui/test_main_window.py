"""Task 2.3: main window and Connect dialog (offscreen)."""

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QApplication

from bm_app.connection import ConnectionRequest, open_measurement
from bm_app.measurement import Measurement, NetworkState
from bm_app.registry import ScanResult
from bm_core.bus import Bus, ChannelInfo
from bm_core.config import MeasurementConfig
from bm_core.network import BusKind, ChannelRef, LinParams, NetworkDef
from bm_core.types import LinVersion, Role
from bm_gui.connect_dialog import ConnectDialog
from bm_gui.main_window import MainWindow

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def lin_network(net_id: int, channel: str) -> NetworkDef:
    return NetworkDef(
        net_id, f"LIN{net_id}", BusKind.LIN, ChannelRef("simulated", channel), LinParams()
    )


def vector_measurement(bus: Bus[Any, Any]) -> Measurement:
    measurement = Measurement(
        MeasurementConfig(networks=(lin_network(1, "virtual-0"),)),
        bus_factory=lambda net, ldf: bus,
    )
    measurement.connect()
    return measurement


def test_window_has_four_docks_and_disabled_actions(qapp: QApplication) -> None:
    window = MainWindow()
    assert set(window.docks) == {"Trace", "Scheduler", "Responder", "Signals & statistics"}
    assert not window.start_action.isEnabled()
    assert not window.stop_action.isEnabled()
    assert window._status.text() == "Not connected"


def test_connect_start_stop(qapp: QApplication) -> None:
    window = MainWindow()
    window.set_measurement(
        open_measurement(ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2))
    )
    assert window.start_action.isEnabled()
    window.start_measurement()
    assert window.measurement is not None
    assert window.measurement.state.name == "RUNNING"
    assert window.stop_action.isEnabled()
    assert not window.connect_action.isEnabled()
    assert "Running" in window._status.text()
    window.stop_measurement()
    assert window.measurement.state.name == "CONNECTED"
    assert window.start_action.isEnabled()
    window.close()


def test_dialog_lists_scanned_channels_and_builds_request(qapp: QApplication) -> None:
    dialog = ConnectDialog(scan_on_open=False)
    dialog.show_scan_result(
        ScanResult(
            [ChannelInfo("vector", "1", "VN1611 Ch1", in_use=True), SIM],
            {"peak": "driver not installed"},
        )
    )
    # the first free channel is preselected
    selected = dialog.selected_channel()
    assert selected is not None
    assert selected.backend == "simulated"
    assert "driver not installed" in dialog._scan_label.text()
    request = dialog.request()
    assert request is not None
    assert request.role is Role.MASTER
    assert request.baudrate == 19200
    assert request.version is LinVersion.V2_2
    assert request.ldf_path is None


def test_in_use_channel_cannot_be_connected(qapp: QApplication) -> None:
    dialog = ConnectDialog(scan_on_open=False)
    dialog.show_scan_result(ScanResult([ChannelInfo("vector", "1", "VN1611 Ch1", in_use=True)]))
    dialog._table.selectRow(0)
    assert not dialog._connect_button.isEnabled()


def test_dialog_restores_saved_settings(qapp: QApplication) -> None:
    from bm_app.settings import ConnectSettings

    vector = ChannelInfo("vector", "1", "VN1611 Ch1")
    saved = ConnectSettings("vector", "1", Role.SLAVE, 10400, LinVersion.V2_0, str(SAMPLE))
    dialog = ConnectDialog(scan_on_open=False, settings=saved)
    dialog.show_scan_result(ScanResult([SIM, vector]))
    request = dialog.request()
    assert request is not None
    assert request.channel == vector  # the channel used last time, not the first one
    assert request.role is Role.SLAVE
    assert request.baudrate == 10400
    assert request.version is LinVersion.V2_0
    assert request.ldf_path == SAMPLE


def test_saved_role_is_kept_when_switching_channels(qapp: QApplication) -> None:
    from bm_app.settings import ConnectSettings

    other = ChannelInfo("vector", "2", "VN1611 Ch2")
    dialog = ConnectDialog(scan_on_open=False, settings=ConnectSettings(role=Role.SLAVE))
    dialog.show_scan_result(ScanResult([SIM, other]))
    dialog._table.selectRow(1)
    request = dialog.request()
    assert request is not None
    assert request.role is Role.SLAVE


def test_active_on_bus_channel_can_still_be_connected(qapp: QApplication) -> None:
    dialog = ConnectDialog(scan_on_open=False)
    dialog.show_scan_result(ScanResult([ChannelInfo("vector", "1", "VN1611 Ch1", active=True)]))
    assert dialog._table.item(0, 3).text() == "Active on bus"
    assert dialog._connect_button.isEnabled()


def test_connected_channel_is_marked_and_selectable(qapp: QApplication) -> None:
    dialog = ConnectDialog(scan_on_open=False, connected=SIM)
    dialog.show_scan_result(ScanResult([SIM]))
    assert dialog._table.item(0, 3).text() == "Connected (this app)"
    assert dialog._connect_button.isEnabled()


def test_disconnect_releases_the_vector_channel_and_reconnect_works(qapp: QApplication) -> None:
    from bm_hw.vector import VectorXlBus
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    window = MainWindow()
    channel = ChannelInfo("vector", "1", "VN1611 Ch1")
    for _ in range(3):
        window.set_measurement(vector_measurement(VectorXlBus(api)), channel)
        assert window.disconnect_action.isEnabled()
        window.start_measurement()
        assert api.port is not None
        window.stop_measurement()
        assert api.port is not None  # Stop keeps the channel; Start again right away
        assert not api.activated
        window.start_measurement()
        window.stop_measurement()
        window.disconnect()
        assert window.measurement is None
        assert api.port is None
        assert api.driver_refs == 0
        assert not window.disconnect_action.isEnabled()
    window.close()


def test_bus_failure_stops_the_run_and_disconnect_releases(qapp: QApplication) -> None:
    from bm_hw.vector import VectorXlBus
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    window = MainWindow()
    window.set_measurement(vector_measurement(VectorXlBus(api)))
    window.start_measurement()
    window.measurement.runtime(1)._on_failure(RuntimeError("cable pulled"))  # type: ignore[union-attr]
    window.drain()
    assert not api.activated  # the broken run is stopped
    assert "Error" in window._status.text()
    assert window.connect_action.isEnabled()
    window.disconnect()
    assert api.port is None
    window.close()


def test_one_network_failing_keeps_timer_running(qapp: QApplication) -> None:
    measurement = Measurement(
        MeasurementConfig(networks=(lin_network(1, "virtual-0"), lin_network(2, "virtual-1")))
    )
    measurement.connect()
    window = MainWindow()
    window.set_measurement(measurement)
    window.start_measurement()
    assert window._timer.isActive()
    measurement.runtime(1)._on_failure(RuntimeError("cable pulled"))
    window.drain()
    assert window._timer.isActive()
    assert "Error" in window._status.text()
    assert measurement.runtime(1).state is NetworkState.ERROR
    assert measurement.runtime(2).state is NetworkState.RUNNING
    window.stop_measurement()
    window.close()


def test_connect_dialog_lists_only_lin_channels(qapp: QApplication) -> None:
    vcan = ChannelInfo(
        "simulated", "vcan-0", "Virtual CAN 1", roles=(), bus_kinds=frozenset({BusKind.CAN})
    )
    dialog = ConnectDialog(scan_on_open=False)
    dialog.show_scan_result(ScanResult([vcan, SIM]))
    assert dialog._table.rowCount() == 1
    selected = dialog.selected_channel()
    assert selected is not None
    assert selected.channel_id == "virtual-0"
    assert "1 channel(s) found" in dialog._scan_label.text()
