"""Task 2.3: main window and Connect dialog (offscreen)."""

from pathlib import Path

from PySide6.QtWidgets import QApplication

from lin_app.connection import ConnectionRequest, open_session
from lin_app.registry import ScanResult
from lin_core.bus import ChannelInfo
from lin_core.types import LinVersion, Role
from lin_gui.connect_dialog import ConnectDialog
from lin_gui.main_window import MainWindow

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "demo_lin22.ldf"
SIM = ChannelInfo("simulated", "virtual-0", "Virtual bus")


def test_window_has_four_docks_and_disabled_actions(qapp: QApplication) -> None:
    window = MainWindow()
    assert set(window.docks) == {"Trace", "Scheduler", "Responder", "Signals & statistics"}
    assert not window.start_action.isEnabled()
    assert not window.stop_action.isEnabled()
    assert window._status.text() == "Not connected"


def test_connect_start_stop(qapp: QApplication) -> None:
    window = MainWindow()
    window.set_session(open_session(ConnectionRequest(SIM, Role.MASTER, 19200, LinVersion.V2_2)))
    assert window.start_action.isEnabled()
    window.start_measurement()
    assert window.session is not None
    assert window.session.state.name == "RUNNING"
    assert window.stop_action.isEnabled()
    assert not window.connect_action.isEnabled()
    assert "Running" in window._status.text()
    window.stop_measurement()
    assert window.session.state.name == "IDLE"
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
    from lin_app.settings import ConnectSettings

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
    from lin_app.settings import ConnectSettings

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
    from lin_app.session import Session
    from lin_core.types import BusConfig
    from lin_hw.vector import VectorXlBus
    from lin_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    window = MainWindow()
    channel = ChannelInfo("vector", "1", "VN1611 Ch1")
    for _ in range(3):
        bus = VectorXlBus(api)
        window.set_session(Session(bus, BusConfig("VN1611", Role.MASTER)), channel)
        assert window.disconnect_action.isEnabled()
        window.start_measurement()
        assert api.port is not None
        window.stop_measurement()
        assert api.port is not None  # Stop keeps the channel; Start again right away
        assert not api.activated
        window.start_measurement()
        window.stop_measurement()
        window.disconnect()
        assert window.session is None
        assert api.port is None
        assert api.driver_refs == 0
        assert not window.disconnect_action.isEnabled()
    window.close()


def test_bus_failure_stops_the_run_and_disconnect_releases(qapp: QApplication) -> None:
    from lin_app.session import Session
    from lin_core.types import BusConfig
    from lin_hw.vector import VectorXlBus
    from lin_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    window = MainWindow()
    window.set_session(Session(VectorXlBus(api), BusConfig("VN1611", Role.MASTER)))
    window.start_measurement()
    window.session._on_failure(RuntimeError("cable pulled"))  # type: ignore[union-attr]
    window.drain()
    assert not api.activated  # the broken run is stopped
    assert "Error" in window._status.text()
    assert window.connect_action.isEnabled()
    window.disconnect()
    assert api.port is None
    window.close()
