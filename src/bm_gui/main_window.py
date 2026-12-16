"""Main window: toolbar, status bar and the dock layout (docks are filled in later tasks)."""

from __future__ import annotations

import contextlib

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDockWidget, QLabel, QMainWindow, QMessageBox, QWidget

from bm_app.connection import ConnectionSetupError, open_measurement, settings_from_request
from bm_app.measurement import Measurement, MeasurementState, NetworkRuntime, NetworkState
from bm_app.settings import load_connect_settings, save_connect_settings
from bm_core.bus import ChannelInfo
from bm_core.types import BusEvent, Role
from bm_gui.connect_dialog import ConnectDialog
from bm_gui.responder_dock import ResponderDock
from bm_gui.scheduler_dock import SchedulerDock
from bm_gui.stats_dock import StatsDock
from bm_gui.trace_dock import TraceDock

DRAIN_INTERVAL_MS = 50
DOCK_TITLES = ("Trace", "Scheduler", "Responder", "Signals && statistics")


class MainWindow(QMainWindow):
    #: new events were taken from the session (GUI thread); docks connect to this
    events_drained = Signal(list)
    measurement_changed = Signal(object)  # Measurement | None
    runtime_changed = Signal(object)  # NetworkRuntime | None: the LIN network the docks show

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Bus Monitor")
        self.resize(1280, 800)
        self._measurement: Measurement | None = None
        self._channel: ChannelInfo | None = None

        self.connect_action = QAction("Connect…", self)
        self.disconnect_action = QAction("Disconnect", self)
        self.start_action = QAction("Start", self)
        self.stop_action = QAction("Stop", self)
        toolbar = self.addToolBar("Main")
        toolbar.setMovable(False)
        for action in (
            self.connect_action,
            self.disconnect_action,
            self.start_action,
            self.stop_action,
        ):
            toolbar.addAction(action)
        self.connect_action.triggered.connect(self.show_connect_dialog)
        self.disconnect_action.triggered.connect(self.disconnect)
        self.start_action.triggered.connect(self.start_measurement)
        self.stop_action.triggered.connect(self.stop_measurement)

        self._status = QLabel("Not connected")
        self.statusBar().addWidget(self._status, 1)

        self.docks: dict[str, QDockWidget] = {}
        for title in DOCK_TITLES:
            clean = title.replace("&&", "&")
            dock = QDockWidget(title, self)
            dock.setObjectName(clean)
            dock.setWidget(QWidget())
            self.docks[clean] = dock
        self.trace_dock = TraceDock(self)
        self.docks["Trace"].setWidget(self.trace_dock)
        self.events_drained.connect(self.trace_dock.on_events)
        self.measurement_changed.connect(self.trace_dock.set_measurement)
        self.scheduler_dock = SchedulerDock(self)
        self.docks["Scheduler"].setWidget(self.scheduler_dock)
        self.runtime_changed.connect(self.scheduler_dock.set_runtime)
        self.responder_dock = ResponderDock(self)
        self.docks["Responder"].setWidget(self.responder_dock)
        self.runtime_changed.connect(self.responder_dock.set_runtime)
        self.stats_dock = StatsDock(self)
        self.docks["Signals & statistics"].setWidget(self.stats_dock)
        self.events_drained.connect(self.stats_dock.on_events)
        self.runtime_changed.connect(self.stats_dock.set_runtime)
        self.trace_dock.clear_button.clicked.connect(self.stats_dock.clear)
        self.setCentralWidget(None)  # type: ignore[arg-type]
        self._layout_docks()

        self._timer = QTimer(self)
        self._timer.setInterval(DRAIN_INTERVAL_MS)
        self._timer.timeout.connect(self.drain)
        self._update_state()

    def _layout_docks(self) -> None:
        """Trace and Scheduler on top, Responder and Signals & statistics below."""
        trace, sched, resp, stats = (self.docks[t.replace("&&", "&")] for t in DOCK_TITLES)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, trace)
        self.splitDockWidget(trace, resp, Qt.Orientation.Vertical)
        self.splitDockWidget(trace, sched, Qt.Orientation.Horizontal)
        self.splitDockWidget(resp, stats, Qt.Orientation.Horizontal)
        self.resizeDocks([trace, sched], [840, 440], Qt.Orientation.Horizontal)
        self.resizeDocks([resp, stats], [840, 440], Qt.Orientation.Horizontal)
        self.resizeDocks([trace, resp], [440, 300], Qt.Orientation.Vertical)

    # ------------------------------------------------------------ measurement

    @property
    def measurement(self) -> Measurement | None:
        return self._measurement

    def set_measurement(
        self, measurement: Measurement | None, channel: ChannelInfo | None = None
    ) -> None:
        """Replace the current measurement; the old one is disconnected (channels released).

        The switch happens even if releasing fails (the error is shown), so the
        window never keeps a half-closed measurement.
        """
        old, self._measurement = self._measurement, None
        self._channel = None
        if old is not None:
            self._timer.stop()
            try:
                old.disconnect()
            except Exception as exc:  # the hardware is released anyway, tell the user
                if measurement is not None or self.isVisible():
                    QMessageBox.warning(self, "Disconnect", f"Error while releasing: {exc}")
        self._measurement = measurement
        self._channel = channel if measurement is not None else None
        self.measurement_changed.emit(measurement)
        self.runtime_changed.emit(self._docked_runtime())
        self._update_state()

    def _docked_runtime(self) -> NetworkRuntime | None:
        """The LIN network the Scheduler, Responder and Signals docks show (phase 1: the first)."""
        if self._measurement is None:
            return None
        lin = self._measurement.lin_runtimes()
        return lin[0] if lin else None

    def disconnect(self) -> None:  # type: ignore[override]
        """Stop and release every channel; Connect can be used again right away."""
        if self._measurement is not None:
            self.drain()
        self.set_measurement(None)

    def show_connect_dialog(self) -> None:
        dialog = ConnectDialog(self, settings=load_connect_settings(), connected=self._channel)
        if dialog.exec() != ConnectDialog.DialogCode.Accepted:
            return
        request = dialog.request()
        if request is None:
            return
        save_connect_settings(settings_from_request(request))
        self.set_measurement(None)  # release the current channels before claiming new ones
        try:
            self.set_measurement(open_measurement(request), request.channel)
        except ConnectionSetupError as exc:
            QMessageBox.warning(self, "Connect", str(exc))

    def start_measurement(self) -> None:
        if self._measurement is None:
            return
        try:
            report = self._measurement.start()
        except Exception as exc:  # backend errors are shown, not raised into the event loop
            QMessageBox.critical(self, "Start", str(exc))
        else:
            self._timer.start()
            if report.failed:
                QMessageBox.warning(self, "Start", "\n".join(report.failed.values()))
        self._update_state()

    def stop_measurement(self) -> None:
        if self._measurement is None:
            return
        self._timer.stop()
        self.drain()  # pick up what is left
        try:
            self._measurement.stop()  # the channels stay claimed until Disconnect
        except Exception as exc:
            QMessageBox.warning(self, "Stop", str(exc))
        self.drain()
        self._update_state()

    def drain(self) -> list[BusEvent]:
        measurement = self._measurement
        if measurement is None:
            return []
        events = measurement.drain()
        if events:
            self.events_drained.emit(events)
        # A failed network stops on its own (Measurement.drain); only when every network
        # failed is there nothing left to run.
        failed = bool(measurement.networks) and all(
            r.state is NetworkState.ERROR for r in measurement.networks.values()
        )
        if events or failed:
            self._update_state()
        if failed and self._timer.isActive():
            self._timer.stop()
            with contextlib.suppress(Exception):
                measurement.stop()
            self._update_state()
        return events

    # ------------------------------------------------------------ state

    def _update_state(self) -> None:
        measurement = self._measurement
        running = measurement is not None and measurement.state is MeasurementState.RUNNING
        self.start_action.setEnabled(measurement is not None and not running)
        self.stop_action.setEnabled(running)
        self.connect_action.setEnabled(not running)
        self.disconnect_action.setEnabled(measurement is not None)
        if measurement is None or not measurement.networks:
            self._status.setText("Not connected")
            return
        self._status.setText(
            " | ".join(self._network_status(r) for r in measurement.networks.values())
        )

    def _network_status(self, runtime: NetworkRuntime) -> str:
        state = {
            NetworkState.DISCONNECTED: "Not connected",
            NetworkState.CONNECTED: "Stopped",
            NetworkState.RUNNING: "Running",
            NetworkState.ERROR: f"Error: {runtime.last_error}",
        }[runtime.state]
        parts = [state]
        lin = runtime.lin_config
        if lin is not None:
            parts.append("Master" if lin.role is Role.MASTER else "Slave")
            parts.append(f"{lin.baudrate} bit/s")
        if (
            self._channel is not None
            and len(self._measurement.networks if self._measurement else ()) == 1
        ):
            parts.append(self._channel.device)
        elif runtime.definition.channel is not None:
            parts.append(runtime.name)
        return " · ".join(parts)

    def closeEvent(self, event: object) -> None:
        self.set_measurement(None)
        super().closeEvent(event)  # type: ignore[arg-type]
