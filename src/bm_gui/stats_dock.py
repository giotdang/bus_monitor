"""Signals & statistics dock: bus load, frame rate, error counters and latest signal values."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from bm_app.measurement import Measurement, NetworkRuntime
from bm_app.signal_monitor import SignalMonitor, SignalValue
from bm_core.network import BusKind
from bm_core.types import BusEvent, CanEventKind, EventKind
from bm_gui.network_picker import NetworkPicker

_ERROR_LABELS: dict[EventKind | CanEventKind, str] = {
    EventKind.CHECKSUM_ERROR: "Checksum errors",
    EventKind.NO_RESPONSE: "No response",
    EventKind.SYNC_ERROR: "Sync errors",
    EventKind.BIT_ERROR: "Bit errors",
    EventKind.BUS_ERROR: "Bus errors",
    CanEventKind.ERROR_FRAME: "Error frames",
    CanEventKind.ERROR_PASSIVE: "Error passive",
    CanEventKind.BUS_OFF: "Bus off",
    CanEventKind.BUS_ERROR: "Bus errors",
}
_COLUMNS = ("Frame", "Signal", "Value", "Raw", "Changes")


class StatsDock(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runtime: NetworkRuntime | None = None
        self._monitor = SignalMonitor()

        self._load = QLabel("-")
        self._rate = QLabel("-")
        self._total = QLabel("0")
        self._errors = QLabel("0")
        self._error_detail = QLabel("")
        self._error_detail.setWordWrap(True)
        form = QFormLayout()
        form.addRow("Bus load", self._load)
        form.addRow("Frames/s", self._rate)
        form.addRow("Events", self._total)
        form.addRow("Errors", self._errors)
        form.addRow("", self._error_detail)

        self._filter = QLineEdit()
        self._filter.setPlaceholderText("Filter signals")
        self._filter.setClearButtonEnabled(True)
        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((120, 150, 130, 90)):
            self._table.setColumnWidth(column, width)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.network_picker = NetworkPicker(
            frozenset({BusKind.LIN, BusKind.CAN}), "No active network: open Network setup."
        )
        self.network_picker.runtime_selected.connect(self.set_runtime)
        layout.addWidget(self.network_picker)
        layout.addLayout(form)
        layout.addWidget(self._filter)
        layout.addWidget(self._table, 1)
        self._filter.textChanged.connect(self.refresh)

    # ------------------------------------------------------------ runtime

    def set_measurement(self, measurement: Measurement | None) -> None:
        """List the networks of ``measurement`` and show the one picked (the first by default)."""
        self.network_picker.set_measurement(measurement)

    def set_runtime(self, runtime: NetworkRuntime | None) -> None:
        self._runtime = runtime
        self._monitor.set_database(runtime.database if runtime is not None else None)
        self.refresh()

    def on_events(self, events: list[BusEvent]) -> None:
        """Connected to ``MainWindow.events_drained``; keeps the events of its network."""
        runtime = self._runtime
        if runtime is None:
            return
        if self._monitor.database is not runtime.database:  # the files were reloaded
            self._monitor.set_database(runtime.database)
        self._monitor.update([e for e in events if e.network == runtime.id])
        self.refresh()

    def clear(self) -> None:
        """Forget signal values and statistics (the Trace Clear button also calls this)."""
        if self._runtime is not None:
            self._runtime.stats.reset()
        self._monitor.clear()
        self.refresh()

    # ------------------------------------------------------------ display

    def refresh(self) -> None:
        self._show_stats()
        self._show_signals()

    def _show_stats(self) -> None:
        if self._runtime is None:
            for label in (self._load, self._rate):
                label.setText("-")
            self._total.setText("0")
            self._errors.setText("0")
            self._error_detail.setText("")
            return
        snap = self._runtime.stats.snapshot()
        self._load.setText(f"{snap.bus_load * 100:.0f} %")
        self._rate.setText(f"{snap.frames_per_s:.0f}")
        self._total.setText(f"{snap.total_events:,}")
        self._errors.setText(f"{snap.errors:,}")
        self._error_detail.setText(
            ", ".join(
                f"{_ERROR_LABELS.get(kind, kind.name)}: {count:,}"
                for kind, count in sorted(snap.errors_by_kind.items(), key=lambda kv: kv[0].value)
            )
        )

    def _show_signals(self) -> None:
        words = self._filter.text().lower().split()
        values: list[SignalValue] = [
            v
            for v in self._monitor.values()
            if all(w in f"{v.frame} {v.name}".lower() for w in words)
        ]
        self._table.setRowCount(len(values))
        for row, v in enumerate(values):
            for col, text in enumerate((v.frame, v.name, v.value, v.raw, str(v.changes))):
                item = self._table.item(row, col)
                if item is None:
                    self._table.setItem(row, col, QTableWidgetItem(text))
                elif item.text() != text:
                    item.setText(text)
