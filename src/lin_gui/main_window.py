"""Main window: toolbar, status bar and the dock layout (docks are filled in later tasks)."""

from __future__ import annotations

import contextlib

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDockWidget, QLabel, QMainWindow, QMessageBox, QWidget

from lin_app.connection import ConnectionSetupError, open_session, settings_from_request
from lin_app.session import Session, SessionState
from lin_app.settings import load_connect_settings, save_connect_settings
from lin_core.bus import ChannelInfo
from lin_core.types import LinEvent, Role
from lin_gui.connect_dialog import ConnectDialog
from lin_gui.responder_dock import ResponderDock
from lin_gui.scheduler_dock import SchedulerDock
from lin_gui.stats_dock import StatsDock
from lin_gui.trace_dock import TraceDock

DRAIN_INTERVAL_MS = 50
DOCK_TITLES = ("Trace", "Scheduler", "Responder", "Signals && statistics")


class MainWindow(QMainWindow):
    #: new events were taken from the session (GUI thread); docks connect to this
    events_drained = Signal(list)
    session_changed = Signal(object)  # Session | None

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("LIN Monitor")
        self.resize(1280, 800)
        self._session: Session | None = None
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
        self.session_changed.connect(self.trace_dock.set_session)
        self.scheduler_dock = SchedulerDock(self)
        self.docks["Scheduler"].setWidget(self.scheduler_dock)
        self.session_changed.connect(self.scheduler_dock.set_session)
        self.responder_dock = ResponderDock(self)
        self.docks["Responder"].setWidget(self.responder_dock)
        self.session_changed.connect(self.responder_dock.set_session)
        self.stats_dock = StatsDock(self)
        self.docks["Signals & statistics"].setWidget(self.stats_dock)
        self.events_drained.connect(self.stats_dock.on_events)
        self.session_changed.connect(self.stats_dock.set_session)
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

    # ------------------------------------------------------------ session

    @property
    def session(self) -> Session | None:
        return self._session

    def set_session(self, session: Session | None, channel: ChannelInfo | None = None) -> None:
        """Replace the current session; the old one is closed and its channel released.

        The switch happens even if closing the old session fails (the error is shown),
        so the window never keeps a half-closed session.
        """
        old, self._session = self._session, None
        self._channel = None
        if old is not None:
            self._timer.stop()
            try:
                old.close()
            except Exception as exc:  # the hardware is released anyway, tell the user
                if session is not None or self.isVisible():
                    QMessageBox.warning(self, "Disconnect", f"Error while releasing: {exc}")
        self._session = session
        self._channel = channel if session is not None else None
        self.session_changed.emit(session)
        self._update_state()

    def disconnect(self) -> None:  # type: ignore[override]
        """Stop and release the channel completely; Connect can be used again right away."""
        if self._session is not None:
            self.drain()
        self.set_session(None)

    def show_connect_dialog(self) -> None:
        dialog = ConnectDialog(self, settings=load_connect_settings(), connected=self._channel)
        if dialog.exec() != ConnectDialog.DialogCode.Accepted:
            return
        request = dialog.request()
        if request is None:
            return
        save_connect_settings(settings_from_request(request))
        self.set_session(None)  # release the current channel before claiming one
        try:
            self.set_session(open_session(request), request.channel)
        except ConnectionSetupError as exc:
            QMessageBox.warning(self, "Connect", str(exc))

    def start_measurement(self) -> None:
        if self._session is None:
            return
        try:
            self._session.start()
        except Exception as exc:  # backend errors are shown, not raised into the event loop
            QMessageBox.critical(self, "Start", str(exc))
        else:
            self._timer.start()
        self._update_state()

    def stop_measurement(self) -> None:
        if self._session is None:
            return
        self._timer.stop()
        self.drain()  # pick up what is left
        try:
            self._session.stop()  # also releases the channel until the next Start
        except Exception as exc:
            QMessageBox.warning(self, "Stop", str(exc))
        self.drain()
        self._update_state()

    def drain(self) -> list[LinEvent]:
        if self._session is None:
            return []
        failed = self._session.state is SessionState.ERROR and self._timer.isActive()
        if failed:
            self._timer.stop()
            # release the channel, a broken run must not keep it (error is in last_error)
            with contextlib.suppress(Exception):
                self._session.stop()
        events = self._session.drain()
        if events:
            self.events_drained.emit(events)
        if failed:
            self._update_state()
        return events

    # ------------------------------------------------------------ state

    def _update_state(self) -> None:
        session = self._session
        running = session is not None and session.state is SessionState.RUNNING
        self.start_action.setEnabled(session is not None and not running)
        self.stop_action.setEnabled(running)
        self.connect_action.setEnabled(not running)
        self.disconnect_action.setEnabled(session is not None)
        if session is None:
            self._status.setText("Not connected")
            return
        role = "Master" if session.config.role is Role.MASTER else "Slave"
        state = {
            SessionState.IDLE: "Stopped",
            SessionState.RUNNING: "Running",
            SessionState.ERROR: f"Error: {session.last_error}",
        }[session.state]
        self._status.setText(
            f"{state} · {role} · {session.config.baudrate} bit/s · {session.config.channel}"
        )

    def closeEvent(self, event: object) -> None:
        self.set_session(None)
        super().closeEvent(event)  # type: ignore[arg-type]
