"""Main window (phase 4): open/save configurations, Network setup, CANoe-style Start/Stop."""

import time
from pathlib import Path

import pytest
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QMessageBox

from bm_app.measurement import MeasurementState, NetworkState
from bm_app.settings import remember_config
from bm_app.workspace import Workspace
from bm_core.network import ChannelRef, NetworkDef
from bm_gui.main_window import MainWindow

from .conftest import Dialogs
from .support import sim_config, sim_network, sim_workspace


def vector_factory(api: object) -> object:
    from bm_hw.vector import VectorXlBus

    return lambda net, ldf: VectorXlBus(api, ldf=ldf)  # type: ignore[arg-type]


def test_window_has_four_docks_and_canoe_toolbar(qapp: QApplication) -> None:
    window = MainWindow(sim_workspace())
    assert set(window.docks) == {"Trace", "Scheduler", "Responder", "Signals & statistics"}
    texts = [a.text() for a in window.findChildren(type(window.start_action))]
    assert "Network setup…" in texts
    assert not any("Connect" in t for t in texts)
    assert window.start_action.isEnabled()
    assert not window.stop_action.isEnabled()
    window.close()


def test_f9_starts_and_f10_stops(qapp: QApplication) -> None:
    window = MainWindow(sim_workspace())
    assert window.start_action.shortcut() == QKeySequence("F9")
    assert {s.toString() for s in window.stop_action.shortcuts()} == {"F10", "Esc"}
    window.start_action.trigger()
    assert window.measurement is not None
    assert window.measurement.state is MeasurementState.RUNNING
    assert window._timer.isActive()
    assert not window.open_action.isEnabled()
    window.stop_action.trigger()
    assert window.measurement.state is MeasurementState.STOPPED
    assert window.start_action.isEnabled()
    window.close()


def test_start_uses_workspace_config_and_reports_failures(
    qapp: QApplication, dialogs: Dialogs
) -> None:
    broken = sim_network(2, "virtual-1", name="Broken", channel=ChannelRef("nope", "x"))
    window = MainWindow(sim_workspace(sim_network(1), broken))
    window.start_measurement()
    m = window.measurement
    assert m is not None
    assert m.state is MeasurementState.RUNNING
    assert m.runtime(1).state is NetworkState.RUNNING
    assert "Broken:" in dialogs.text()
    assert "LIN1" in window._status.text()
    window.stop_measurement()
    window.close()


def test_channel_in_use_is_reported_clearly(qapp: QApplication, dialogs: Dialogs) -> None:
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    api.grant = 0  # another application holds the channel
    window = MainWindow(sim_workspace(), bus_factory=vector_factory(api))  # type: ignore[arg-type]
    window.start_measurement()
    assert "in use by another application" in dialogs.text()
    assert window.measurement is not None
    assert window.measurement.state is not MeasurementState.RUNNING
    assert api.port is None
    window.close()


def test_stop_releases_channels_and_docks_stay_editable(qapp: QApplication) -> None:
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    window = MainWindow(sim_workspace(), bus_factory=vector_factory(api))  # type: ignore[arg-type]
    assert api.port is None  # opening the configuration claims nothing
    for _ in range(3):
        window.start_measurement()
        assert api.port is not None
        assert api.activated
        window.stop_measurement()
        assert api.port is None  # Stop releases the channel (CANoe-style)
        assert api.driver_refs == 0
    runtime = window.measurement.runtime(1)  # type: ignore[union-attr]
    assert window.responder_dock._runtime is runtime
    assert runtime.responder is not None
    runtime.responder.set_raw(0x21, b"\x07")  # edited while stopped
    window.start_measurement()
    assert runtime.responder.state(0x21).data == b"\x07"  # type: ignore[union-attr]
    window.stop_measurement()
    window.close()
    assert api.port is None


def test_database_change_while_running_keeps_measurement(
    qapp: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(sim_workspace())
    window.start_measurement()
    m = window.measurement
    assert m is not None
    renamed = tmp_path / "renamed.ldf"
    renamed.write_text(
        (Path(m.runtime(1).definition.databases[0]))
        .read_text(encoding="utf-8")
        .replace("Light_Lux", "Lux_B"),
        encoding="utf-8",
    )
    net = window.workspace.config.network(1)
    new = sim_config(NetworkDef(**{**_fields(net), "databases": (str(renamed),)}))
    window.apply_config(new)
    assert window.measurement is m
    assert m.state is MeasurementState.RUNNING
    assert m.runtime(1).state is NetworkState.RUNNING
    names = {s for f in m.runtime(1).database.frames() for s in f.signals}
    assert "Lux_B" in names
    assert window.workspace.dirty
    window.stop_measurement()
    window.close()


def _fields(net: NetworkDef) -> dict[str, object]:
    return {f: getattr(net, f) for f in net.__dataclass_fields__}


def test_bus_change_when_stopped_prepares_again(qapp: QApplication) -> None:
    window = MainWindow(sim_workspace())
    old_runtime = window.measurement.runtime(1)  # type: ignore[union-attr]
    window.apply_config(sim_config(sim_network(1), sim_network(2, "virtual-1")))
    m = window.measurement
    assert m is not None
    assert set(m.networks) == {1, 2}
    assert m.runtime(1) is not old_runtime
    assert m.state is MeasurementState.STOPPED
    window.close()


def test_unsaved_changes_prompt_and_cancel_keeps_state(
    qapp: QApplication, dialogs: Dialogs, tmp_path: Path
) -> None:
    other = tmp_path / "other.bmcfg"
    Workspace(sim_config(sim_network(5, name="Other"))).save_as(other)
    window = MainWindow(sim_workspace())
    window.show()
    window.apply_config(sim_config(sim_network(1), sim_network(2, "virtual-1")))
    assert window.windowTitle().endswith("*")
    dialogs.answer = QMessageBox.StandardButton.Cancel
    assert not window.open_path(other)
    assert window.workspace.path is None
    assert set(window.measurement.networks) == {1, 2}  # type: ignore[union-attr]
    window.close()
    assert window.isVisible()  # Cancel keeps the window open
    assert any(kind == "question" for kind, _, _ in dialogs.shown)
    dialogs.answer = QMessageBox.StandardButton.Discard
    assert window.open_path(other)
    assert window.workspace.path == other
    assert [n.name for n in window.workspace.config.networks] == ["Other"]
    window.close()
    assert not window.isVisible()


def test_save_writes_window_state_and_clears_dirty(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog

    target = tmp_path / "bench"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    window = MainWindow(sim_workspace())
    window.apply_config(sim_config(sim_network(1), sim_network(2, "virtual-1")))
    assert window.save()
    saved = tmp_path / "bench.bmcfg"
    assert window.workspace.path == saved
    assert not window.workspace.dirty
    assert Workspace.open(saved).config.window_state
    assert not window.windowTitle().endswith("*")
    window.close()


def test_startup_loads_last_config_without_starting(qapp: QApplication, tmp_path: Path) -> None:
    target = tmp_path / "last.bmcfg"
    Workspace(sim_config(sim_network(1), sim_network(2, "virtual-1"))).save_as(target)
    remember_config(target)
    window = MainWindow()
    assert window.workspace.path == target
    assert window.measurement is not None
    assert set(window.measurement.networks) == {1, 2}
    assert window.measurement.state is MeasurementState.STOPPED
    assert not window._timer.isActive()
    assert "last.bmcfg" in window.windowTitle()
    window.close()


def test_bus_failure_stops_the_run(qapp: QApplication, dialogs: Dialogs) -> None:
    from bm_hw.vector.fake import FakeXlApi

    api = FakeXlApi()
    window = MainWindow(sim_workspace(), bus_factory=vector_factory(api))  # type: ignore[arg-type]
    window.start_measurement()
    window.measurement.runtime(1)._on_failure(RuntimeError("cable pulled"))  # type: ignore[union-attr]
    window.drain()
    assert not api.activated  # the broken run is stopped
    assert api.port is None
    assert "Error" in window._status.text()
    assert window.start_action.isEnabled()
    window.close()


def test_one_network_failing_keeps_timer_running(qapp: QApplication) -> None:
    window = MainWindow(sim_workspace(sim_network(1), sim_network(2, "virtual-1")))
    window.start_measurement()
    m = window.measurement
    assert m is not None
    assert window._timer.isActive()
    m.runtime(1)._on_failure(RuntimeError("cable pulled"))
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline and m.runtime(1).state is not NetworkState.ERROR:
        time.sleep(0.01)
    window.drain()
    assert window._timer.isActive()
    assert "Error" in window._status.text()
    assert m.runtime(1).state is NetworkState.ERROR
    assert m.runtime(2).state is NetworkState.RUNNING
    window.stop_measurement()
    window.close()
