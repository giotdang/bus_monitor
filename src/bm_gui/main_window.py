"""Main window: toolbar, menus, status bar and the dock layout.

Works like a CANoe measurement: the open configuration (a :class:`Workspace`)
is prepared without claiming any channel, so the docks can be edited; Start
claims and activates the channels of the Active networks, Stop releases them.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import functools
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from bm_app.measurement import (
    BusFactory,
    ConnectReport,
    Measurement,
    MeasurementState,
    NetworkState,
)
from bm_app.registry import NetworkSetupError, ScanResult, create_bus_for_network, scan_channels
from bm_app.settings import load_recent
from bm_app.workspace import CONFIG_SUFFIX, Workspace
from bm_core.config import ConfigError, MeasurementConfig, TraceWindowConfig
from bm_core.types import BusEvent
from bm_gui.can_send_dock import CanSendDock
from bm_gui.lin_send_dock import LinSendDock
from bm_gui.network_setup import NetworkSetupDialog
from bm_gui.scheduler_dock import SchedulerDock
from bm_gui.stats_dock import StatsDock
from bm_gui.status_bar import NetworkStatusBar
from bm_gui.trace_dock import TraceDock

DRAIN_INTERVAL_MS = 50
DOCK_TITLES = ("Trace", "Scheduler", "LIN Send", "CAN Send", "Signals && statistics")
FILE_FILTER = f"Bus Monitor configuration (*{CONFIG_SUFFIX})"
OPEN_FILTER = f"{FILE_FILTER};;LIN Monitor project, version 1 (*.json *.lmproj);;All files (*)"


class MainWindow(QMainWindow):
    #: new events were taken from the measurement (GUI thread); docks connect to this
    events_drained = Signal(list)
    measurement_changed = Signal(object)  # Measurement | None

    def __init__(
        self,
        workspace: Workspace | None = None,
        *,
        bus_factory: BusFactory = create_bus_for_network,
        scan: Callable[[], ScanResult] = scan_channels,
    ) -> None:
        super().__init__()
        self.resize(1280, 800)
        self._bus_factory = bus_factory
        self._scan = scan
        self.startup_warning: str | None = None
        if workspace is None:
            workspace, self.startup_warning = Workspace.startup()
        self.workspace = workspace
        self._measurement: Measurement | None = None

        self._build_actions()
        self._status = NetworkStatusBar(self)
        self.statusBar().addWidget(self._status, 1)
        self._failed: dict[int, str] = {}  # reasons from the last prepare / Start

        self.docks: dict[str, QDockWidget] = {}
        for title in DOCK_TITLES:
            clean = title.replace("&&", "&")
            dock = QDockWidget(title, self)
            dock.setObjectName(clean)
            dock.setWidget(QWidget())
            self.docks[clean] = dock
        self.trace_dock = TraceDock(self)
        self.docks["Trace"].setWidget(self.trace_dock)
        self.docks["Trace"].setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )  # the main Trace cannot be closed
        self.trace_docks: list[TraceDock] = []
        self._extra_docks: list[QDockWidget] = []
        self._wire_trace(self.trace_dock)
        self.scheduler_dock = SchedulerDock(self)
        self.docks["Scheduler"].setWidget(self.scheduler_dock)
        self.measurement_changed.connect(self.scheduler_dock.set_measurement)
        self.lin_send_dock = LinSendDock(self)
        self.docks["LIN Send"].setWidget(self.lin_send_dock)
        self.measurement_changed.connect(self.lin_send_dock.set_measurement)
        self.can_send_dock = CanSendDock(self)
        self.docks["CAN Send"].setWidget(self.can_send_dock)
        self.measurement_changed.connect(self.can_send_dock.set_measurement)
        self.stats_dock = StatsDock(self)
        self.docks["Signals & statistics"].setWidget(self.stats_dock)
        self.events_drained.connect(self.stats_dock.on_events)
        self.measurement_changed.connect(self.stats_dock.set_measurement)
        self.setCentralWidget(None)  # type: ignore[arg-type]
        self._layout_docks()

        self._timer = QTimer(self)
        self._timer.setInterval(DRAIN_INTERVAL_MS)
        self._timer.timeout.connect(self.drain)
        self._load_workspace()

    def _build_actions(self) -> None:
        self.network_setup_action = QAction("Network setup…", self)
        self.start_action = QAction("Start", self)
        self.stop_action = QAction("Stop", self)
        self.open_action = QAction("Open…", self)
        self.save_action = QAction("Save", self)
        self.save_as_action = QAction("Save as…", self)
        self.start_action.setShortcut(QKeySequence(Qt.Key.Key_F9))
        self.stop_action.setShortcut(QKeySequence(Qt.Key.Key_F10))
        # Esc also stops, but not while the user is typing (there Esc cancels the edit)
        self._esc_stop = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_stop.activated.connect(self._escape_pressed)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.start_action.setToolTip("Start the measurement on every Active network (F9)")
        self.stop_action.setToolTip("Stop the measurement and release the channels (F10, Esc)")
        self.network_setup_action.triggered.connect(self.open_network_setup)
        self.start_action.triggered.connect(self.start_measurement)
        self.stop_action.triggered.connect(self.stop_measurement)
        self.open_action.triggered.connect(self.open_file)
        self.save_action.triggered.connect(self.save)
        self.save_as_action.triggered.connect(self.save_as)

        toolbar = self.addToolBar("Main")
        toolbar.setObjectName("Main toolbar")
        toolbar.setMovable(False)
        for action in (
            self.network_setup_action,
            self.start_action,
            self.stop_action,
            self.open_action,
            self.save_action,
        ):
            toolbar.addAction(action)

        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.open_action)
        self.recent_menu = QMenu("Recent", self)
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        file_menu.addMenu(self.recent_menu)
        file_menu.addSeparator()
        file_menu.addAction(self.save_action)
        file_menu.addAction(self.save_as_action)
        file_menu.addSeparator()
        file_menu.addAction("Exit", self.close)
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction("New Trace window…", self.ask_new_trace_window)
        measurement_menu = self.menuBar().addMenu("&Measurement")
        measurement_menu.addAction(self.network_setup_action)
        measurement_menu.addAction(self.start_action)
        measurement_menu.addAction(self.stop_action)

    def _layout_docks(self) -> None:
        """Trace and Scheduler on top, LIN Send (with CAN Send) and statistics below."""
        trace, sched, lin_send, can_send, stats = (
            self.docks[t.replace("&&", "&")] for t in DOCK_TITLES
        )
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, trace)
        self.splitDockWidget(trace, lin_send, Qt.Orientation.Vertical)
        self.splitDockWidget(trace, sched, Qt.Orientation.Horizontal)
        self.splitDockWidget(lin_send, stats, Qt.Orientation.Horizontal)
        self.tabifyDockWidget(lin_send, can_send)  # the two send docks share one place
        lin_send.raise_()
        self.resizeDocks([trace, sched], [840, 440], Qt.Orientation.Horizontal)
        self.resizeDocks([lin_send, stats], [840, 440], Qt.Orientation.Horizontal)
        self.resizeDocks([trace, lin_send], [440, 300], Qt.Orientation.Vertical)

    # ------------------------------------------------------------ Trace windows

    def _wire_trace(self, dock: TraceDock) -> None:
        self.trace_docks.append(dock)
        self.events_drained.connect(dock.on_events)
        self.measurement_changed.connect(dock.set_measurement)
        dock.clear_button.clicked.connect(self.clear_traces)

    def clear_traces(self) -> None:
        """Clear in any Trace empties the shared memory, every Trace and the counters."""
        if self._measurement is not None:
            self._measurement.clear()
        for dock in self.trace_docks:
            dock.reset_view()
        self.stats_dock.clear()

    def ask_new_trace_window(self) -> None:
        nets = self.workspace.config.networks
        dialog = QDialog(self)
        dialog.setWindowTitle("New Trace window")
        title = QLineEdit(f"Trace {len(self.trace_docks) + 1}")
        form = QFormLayout()
        form.addRow("Title", title)
        boxes = []
        for net in nets:
            box = QCheckBox(net.name)
            box.setChecked(True)
            boxes.append((net.id, box))
            form.addRow("" if boxes[1:] else "Networks", box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addLayout(form)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = {nid for nid, box in boxes if box.isChecked()}
        every = len(chosen) == len(boxes)
        self.new_trace_window(title.text().strip() or "Trace", None if every else chosen)

    def new_trace_window(
        self,
        title: str,
        networks: set[int] | None,
        text: str = "",
        errors_only: bool = False,
    ) -> TraceDock:
        """Another Trace on the same trace memory with its own filter (TR-17, TR-18)."""
        dock = _ClosableDock(title, self)
        dock.setObjectName(self._next_trace_object_name())
        trace = TraceDock(dock)
        dock.setWidget(trace)
        self._wire_trace(trace)
        self._extra_docks.append(dock)
        trace.set_measurement(self._measurement)
        trace.apply_filter_config(networks, text, errors_only)
        dock.closed.connect(lambda: self._remove_trace(dock, trace))
        self.tabifyDockWidget(self.docks["Trace"], dock)
        dock.show()
        dock.raise_()
        return trace

    def _next_trace_object_name(self) -> str:
        """A name no other dock uses, so a saved layout never mixes two Trace windows up."""
        taken = {d.objectName() for d in self.findChildren(QDockWidget)}
        number = 2
        while f"Trace {number}" in taken:
            number += 1
        return f"Trace {number}"

    def _remove_trace(self, dock: QDockWidget, trace: TraceDock) -> None:
        if trace in self.trace_docks:
            self.trace_docks.remove(trace)
            self.events_drained.disconnect(trace.on_events)
            self.measurement_changed.disconnect(trace.set_measurement)
        if dock in self._extra_docks:
            self._extra_docks.remove(dock)
        dock.deleteLater()

    def _close_extra_traces(self) -> None:
        for dock in list(self._extra_docks):
            dock.close()

    def _trace_configs(self) -> tuple[TraceWindowConfig, ...]:
        out = []
        for dock in self._extra_docks:
            trace = dock.widget()
            assert isinstance(trace, TraceDock)
            networks, text, errors_only = trace.filter_config()
            out.append(TraceWindowConfig(dock.windowTitle(), networks, text, errors_only))
        return tuple(out)

    # ------------------------------------------------------------ measurement

    @property
    def measurement(self) -> Measurement | None:
        return self._measurement

    def _load_workspace(self) -> None:
        """Build a measurement for the workspace's configuration (no channel is claimed)."""
        old, self._measurement = self._measurement, None
        if old is not None:
            self._timer.stop()
            with contextlib.suppress(Exception):  # Stop already released; never block a switch
                old.disconnect()
        measurement = Measurement(self.workspace.config, bus_factory=self._bus_factory)
        try:
            self._failed = dict(measurement.prepare().failed)
        except NetworkSetupError as exc:  # e.g. two networks on one channel
            self._warn("Network setup", str(exc))
        self._measurement = measurement
        self.can_send_dock.set_config(self.workspace.config.can_send)
        self._close_extra_traces()
        for cfg in self.workspace.config.traces:
            self.new_trace_window(cfg.title, set(cfg.networks), cfg.text, cfg.errors_only)
        self._restore_window_state(self.workspace.config.window_state)
        self._announce_measurement()

    def _announce_measurement(self) -> None:
        self.measurement_changed.emit(self._measurement)
        self._update_state()

    def _running(self) -> bool:
        m = self._measurement
        return m is not None and m.state is MeasurementState.RUNNING

    def start_measurement(self) -> None:
        m = self._measurement
        if m is None or self._running():
            return
        try:
            report = m.start()
            self._failed = dict(report.failed)
        except Exception as exc:  # backend errors are shown, not raised into the event loop
            self._update_state()
            self._critical("Start", str(exc))
            return
        self._timer.start()
        self.can_send_dock.rebind()  # Start built new runtimes: cyclic rows follow them
        for dock in self.trace_docks:  # Start cleared the trace: Fixed rows start over too
            dock.reset_view()
        self.stats_dock.clear()
        self._update_state()
        if report.failed or report.warnings:
            self._warn("Start", self._report_text(report))

    def _escape_pressed(self) -> None:
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QAbstractSpinBox, QTextEdit, QComboBox)):
            if isinstance(focus, QLineEdit):
                focus.clearFocus()
            return
        self.stop_measurement()

    def stop_measurement(self) -> None:
        m = self._measurement
        if m is None:
            return
        self._timer.stop()
        self.drain()  # pick up what is left
        try:
            m.stop()  # releases every channel
        except Exception as exc:
            self._warn("Stop", str(exc))
        self.drain()
        self.can_send_dock.refresh()  # Send buttons off, ticks kept for the next Start
        self._update_state()

    def _report_text(self, report: ConnectReport) -> str:
        names = {n.id: n.name for n in self.workspace.config.networks}
        lines = [f"{names.get(nid, nid)}: {msg}" for nid, msg in report.failed.items()]
        lines += [msg for msg in report.warnings.values()]
        return "\n".join(lines)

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

    # ------------------------------------------------------------ configuration

    def open_network_setup(self) -> None:
        self._capture()
        dialog = NetworkSetupDialog(
            self.workspace.config, running=self._running(), scan=self._scan, parent=self
        )
        dialog.open_can_send.connect(self.show_can_send)
        if dialog.exec() == NetworkSetupDialog.DialogCode.Accepted:
            self.apply_config(dialog.result_config(), reload=dialog.reloaded)

    def apply_config(self, config: MeasurementConfig, *, reload: set[int] | None = None) -> None:
        """Use an edited configuration. While running only database files (and names) can
        have changed: they are reloaded on the running networks (NET-11). When stopped,
        the networks are prepared again."""
        reload = reload or set()  # networks the user reloaded in Network setup
        old = self.workspace.config
        if config == old and not reload:
            return
        self.workspace.replace_config(config)
        self.can_send_dock.set_config(config.can_send)
        m = self._measurement
        if m is None:
            return
        if self._running():
            m.config = dataclasses.replace(m.config, networks=config.networks)
            for net in config.networks:
                runtime = m.networks.get(net.id)
                if runtime is None:
                    continue
                if runtime.definition.databases != net.databases:
                    m.set_network_databases(net.id, net.databases)
                elif net.id in reload:
                    m.reload_databases(net.id)
                runtime.definition = dataclasses.replace(runtime.definition, name=net.name)
        else:
            try:
                self._failed = dict(m.prepare(config).failed)
            except NetworkSetupError as exc:
                self._warn("Network setup", str(exc))
            self.measurement_changed.emit(m)
            self._update_state()

    def show_can_send(self, network_id: int) -> None:
        """Bring the CAN Send dock forward with ``network_id`` picked (from Network setup)."""
        dock = self.docks["CAN Send"]
        dock.show()
        dock.raise_()
        index = self.can_send_dock.picker.combo.findData(network_id)
        if index >= 0:
            self.can_send_dock.picker.combo.setCurrentIndex(index)

    def _capture(self) -> None:
        if self._measurement is not None:
            self.workspace.capture(self._measurement, self.can_send_dock.config_rows())
        traces = self._trace_configs()
        if traces != self.workspace.config.traces:
            self.workspace.replace_config(dataclasses.replace(self.workspace.config, traces=traces))
        self._update_title()

    def confirm_discard(self) -> bool:
        """Ask Save / Discard / Cancel when there are unsaved changes (CFG-07)."""
        self._capture()
        if not self.workspace.dirty:
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            "The configuration has unsaved changes. Save them?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    def open_file(self) -> None:
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open configuration", "", OPEN_FILTER)
        if path:
            self.open_path(path, confirmed=True)

    def open_path(self, path: str | Path, *, confirmed: bool = False) -> bool:
        if not confirmed and not self.confirm_discard():
            return False
        try:
            workspace = Workspace.open(path)
        except ConfigError as exc:
            self._warn("Open", str(exc))
            return False
        self.stop_measurement()
        self.workspace = workspace
        if self._measurement is not None:
            self._measurement.clear()
        self._load_workspace()
        return True

    def save(self) -> bool:
        if self.workspace.path is None:
            return self.save_as()
        return self._save_to(self.workspace.path)

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "Save configuration", "", FILE_FILTER)
        if not path:
            return False
        target = Path(path)
        if target.suffix.lower() != CONFIG_SUFFIX:
            target = target.with_suffix(CONFIG_SUFFIX)
        return self._save_to(target)

    def _save_to(self, path: Path) -> bool:
        self._capture()
        state = base64.b64encode(bytes(self.saveState().data())).decode("ascii")
        self.workspace.replace_config(
            dataclasses.replace(self.workspace.config, window_state=state)
        )
        try:
            self.workspace.save_as(path)
        except OSError as exc:
            self._warn("Save", f"Cannot save {path}: {exc}")
            return False
        self._update_title()
        return True

    def _restore_window_state(self, state: str | None) -> None:
        if not state:
            return
        with contextlib.suppress(ValueError):
            self.restoreState(QByteArray(base64.b64decode(state.encode("ascii"))))

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        recent = load_recent()
        if not recent:
            self.recent_menu.addAction("(empty)").setEnabled(False)
        for path in recent:
            self.recent_menu.addAction(path, functools.partial(self.open_path, path))

    # ------------------------------------------------------------ messages

    def _warn(self, title: str, text: str) -> None:
        QMessageBox.warning(self, title, text)

    def _critical(self, title: str, text: str) -> None:
        QMessageBox.critical(self, title, text)

    def show_startup_warning(self) -> None:
        if self.startup_warning:
            self._warn("Open", self.startup_warning)
            self.startup_warning = None

    # ------------------------------------------------------------ state

    def _update_title(self) -> None:
        self.setWindowTitle(self.workspace.title())

    def _update_state(self) -> None:
        running = self._running()
        has_networks = bool(self._measurement is not None and self._measurement.networks)
        self.start_action.setEnabled(has_networks and not running)
        self.stop_action.setEnabled(running)
        self.open_action.setEnabled(not running)
        self.recent_menu.setEnabled(not running)
        self._update_title()
        self._status.update_from(self._measurement, self._failed)

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.confirm_discard():
            event.ignore()
            return
        self._timer.stop()
        m, self._measurement = self._measurement, None
        if m is not None:
            with contextlib.suppress(Exception):  # releasing must never keep the app open
                m.disconnect()
        super().closeEvent(event)


class _ClosableDock(QDockWidget):
    """An extra Trace dock: tells the window when the user closes it."""

    closed = Signal()

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.closed.emit()
